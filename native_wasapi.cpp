// Event-driven shared-mode WASAPI transport. The Basscally renderer is supplied
// as a callback so the accepted DSP can be qualified independently of transport.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <avrt.h>
#include <ksmedia.h>
#include <wrl/client.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <cstring>
#include <vector>
#include <thread>

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "avrt.lib")
#pragma comment(lib, "uuid.lib")

using Microsoft::WRL::ComPtr;
constexpr UINT32 rate = 48000;
constexpr UINT32 channels = 10;
constexpr UINT32 capacity = 16384;
using ProcessAudio = int(__cdecl*)(const float*, float*, UINT32);

struct BridgeStats {
    LONG result;
    UINT32 capture_period, render_period, capture_buffer, render_buffer;
    UINT64 capture_latency_100ns, render_latency_100ns;
    UINT64 captured_frames, rendered_frames, discontinuities, timestamp_errors;
    UINT64 active_underruns, overruns, callbacks, initial_primes, render_starvations, input_overruns;
    double max_callback_ms, max_queue_ms, mean_transport_ms, max_transport_ms;
    UINT64 timing_samples;
};

namespace {
struct Handle {
    HANDLE value = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    ~Handle() { if (value) CloseHandle(value); }
};
struct Format {
    WAVEFORMATEX* value = nullptr;
    ~Format() { CoTaskMemFree(value); }
};
struct Endpoint {
    ComPtr<IAudioClient3> client;
    Format format;
    Handle event;
    UINT32 period = 0, buffer = 0;
    REFERENCE_TIME latency = 0;
};

bool float_format(const WAVEFORMATEX* f, UINT32 channel_count) {
    if (f->nSamplesPerSec != rate || f->nChannels != channel_count ||
        f->wBitsPerSample != 32 || f->nBlockAlign != channel_count * sizeof(float)) return false;
    if (f->wFormatTag == WAVE_FORMAT_IEEE_FLOAT) return true;
    if (f->wFormatTag != WAVE_FORMAT_EXTENSIBLE || f->cbSize < 22) return false;
    const auto* extended=reinterpret_cast<const WAVEFORMATEXTENSIBLE*>(f);
    return IsEqualGUID(extended->SubFormat,KSDATAFORMAT_SUBTYPE_IEEE_FLOAT) &&
           extended->dwChannelMask==(channel_count==10 ? 0x6ffu : 0x3u);
}

HRESULT open_endpoint(IMMDeviceEnumerator* enumerator, const wchar_t* id,
                      bool loopback, UINT32 channels_wanted, UINT32 requested_period,
                      Endpoint& endpoint) {
    ComPtr<IMMDevice> device;
    HRESULT hr = enumerator->GetDevice(id, &device);
    if (FAILED(hr)) return hr;
    hr = device->Activate(__uuidof(IAudioClient3), CLSCTX_ALL, nullptr,
                          reinterpret_cast<void**>(endpoint.client.GetAddressOf()));
    if (FAILED(hr)) return hr;
    hr = endpoint.client->GetMixFormat(&endpoint.format.value);
    if (FAILED(hr)) return hr;
    if (!float_format(endpoint.format.value, channels_wanted)) return AUDCLNT_E_UNSUPPORTED_FORMAT;
    UINT32 normal, fundamental, minimum, maximum;
    hr = endpoint.client->GetSharedModeEnginePeriod(endpoint.format.value, &normal,
                                                     &fundamental, &minimum, &maximum);
    if (FAILED(hr)) return hr;
    endpoint.period = requested_period ? requested_period : minimum;
    if (endpoint.period < minimum || endpoint.period > maximum || endpoint.period % fundamental)
        return AUDCLNT_E_INVALID_DEVICE_PERIOD;
    // IAudioClient3's explicit-period initializer accepts the event flag only.
    // Loopback uses the shared engine's current period through IAudioClient::Initialize.
    if (loopback) {
        hr = endpoint.client->Initialize(AUDCLNT_SHAREMODE_SHARED,
                AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_LOOPBACK,
                0, 0, endpoint.format.value, nullptr);
        if (SUCCEEDED(hr)) {
            Format current;
            hr = endpoint.client->GetCurrentSharedModeEnginePeriod(&current.value,&endpoint.period);
        }
    } else {
        hr = endpoint.client->InitializeSharedAudioStream(AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                    endpoint.period, endpoint.format.value, nullptr);
    }
    if (FAILED(hr)) return hr;
    if (!endpoint.event.value) return HRESULT_FROM_WIN32(GetLastError());
    hr = endpoint.client->SetEventHandle(endpoint.event.value);
    if (FAILED(hr)) return hr;
    hr = endpoint.client->GetBufferSize(&endpoint.buffer);
    if (FAILED(hr)) return hr;
    return endpoint.client->GetStreamLatency(&endpoint.latency);
}

double now_100ns() {
    LARGE_INTEGER frequency, counter;
    QueryPerformanceFrequency(&frequency);
    QueryPerformanceCounter(&counter);
    return static_cast<double>(counter.QuadPart) * 10000000.0 / frequency.QuadPart;
}

// The queue is sampled with one common fractional phase for both ears. A
// bandlimited, eight-tap interpolator compensates small independent clock drift.
struct StereoQueue {
    std::array<float, capacity * 2> data{};
    std::array<double, capacity> timestamps{};
    static constexpr int taps=16;
    std::array<std::array<float, taps>, 257> kernel{};
    std::atomic<UINT64> write{0}, read{0};
    std::atomic<bool> ever_audible{false};
    double fraction = 0, ratio = 1, smoothed_error = 0;
    bool primed = false;

    StereoQueue() {
        const double pi = std::acos(-1.0);
        auto sinc = [pi](double x) { return std::abs(x) < 1e-10 ? 1.0 : std::sin(pi*x)/(pi*x); };
        for (size_t phase = 0; phase < kernel.size(); ++phase) {
            double sum = 0;
            for (int k = 0; k < taps; ++k) {
                const double x = (k-7) - static_cast<double>(phase)/256;
                kernel[phase][k] = static_cast<float>(std::abs(x)<8 ? sinc(x)*sinc(x/8) : 0);
                sum += kernel[phase][k];
            }
            for (auto& value : kernel[phase]) value = static_cast<float>(value/sum);
        }
    }
    UINT64 count() const { return write.load(std::memory_order_acquire) - read.load(std::memory_order_acquire); }
    void clear() { read.store(write.load(std::memory_order_acquire),std::memory_order_release); fraction = 0; ratio = 1; smoothed_error = 0; primed = false; }
    bool push(const float* frames, UINT32 count_frames, double timestamp) {
        if (count() + count_frames + taps >= capacity) return false;
        auto position=write.load(std::memory_order_relaxed);
        bool silent=true;
        for (UINT32 i = 0; i < count_frames; ++i, ++position) {
            const auto index = position % capacity;
            data[2*index] = frames[2*i];
            data[2*index+1] = frames[2*i+1];
            silent=silent && std::abs(frames[2*i])<1e-10f && std::abs(frames[2*i+1])<1e-10f;
            timestamps[index] = timestamp > 0 ? timestamp + i*10000000.0/rate : 0;
        }
        if (!silent) ever_audible.store(true,std::memory_order_release);
        write.store(position,std::memory_order_release);
        return true;
    }
    // Trim only initialization silence, before any audible program has arrived.
    // This avoids retaining an extra period caused by the initial clock phase.
    // Once actual playback begins the stream's musical timing is preserved.
    void trim_silent_prefix(UINT64 excess,UINT64 reserve) {
        if (ever_audible.load(std::memory_order_acquire)) return;
        const UINT64 position=read.load(std::memory_order_relaxed);
        const UINT64 queued=count();
        if (ever_audible.load(std::memory_order_acquire) || queued<=reserve) return;
        const UINT64 skip=std::min(excess,queued-reserve);
        if (skip) {
            read.store(position+skip,std::memory_order_release);
            fraction=0;
        }
    }
    void sample(float* output) {
        const int phase = static_cast<int>(std::round(fraction*256));
        output[0] = output[1] = 0;
        const auto position=read.load(std::memory_order_relaxed);
        for (int k = 0; k < taps; ++k) {
            const auto absolute = position+static_cast<UINT64>(k) >= 7 ? position+k-7 : 0;
            const auto index = absolute % capacity;
            output[0] += kernel[phase][k]*data[2*index];
            output[1] += kernel[phase][k]*data[2*index+1];
        }
        fraction += ratio;
        const auto advance = static_cast<UINT64>(fraction);
        read.store(position+advance,std::memory_order_release);
        fraction -= advance;
    }
};

// Copy each device packet and release the WASAPI buffer before running DSP.
// This prevents a Python callback or CPU scheduling stall from holding a capture packet.
struct InputQueue {
    std::vector<float> data=std::vector<float>(capacity*channels);
    std::vector<double> timestamps=std::vector<double>(capacity);
    std::atomic<UINT64> write{0},read{0};
    bool push(const float* samples,UINT32 frames,double timestamp) {
        const auto first=write.load(std::memory_order_relaxed);
        if (first-read.load(std::memory_order_acquire)+frames>=capacity) return false;
        for (UINT32 i=0;i<frames;++i) {
            const auto index=(first+i)%capacity;
            float* target=data.data()+index*channels;
            if (samples) std::memcpy(target,samples+i*channels,channels*sizeof(float));
            else std::fill_n(target,channels,0.0f);
            timestamps[index]=timestamp>0 ? timestamp+i*10000000.0/rate : 0;
        }
        write.store(first+frames,std::memory_order_release);
        return true;
    }
    bool pop(float* samples,UINT32 frames,double& timestamp) {
        const auto first=read.load(std::memory_order_relaxed);
        if (write.load(std::memory_order_acquire)-first<frames) return false;
        timestamp=timestamps[first%capacity];
        for (UINT32 i=0;i<frames;++i) {
            const auto index=(first+i)%capacity;
            std::memcpy(samples+i*channels,data.data()+index*channels,channels*sizeof(float));
        }
        read.store(first+frames,std::memory_order_release);
        return true;
    }
};

HRESULT bridge(const wchar_t* source, const wchar_t* destination, BOOL loopback,
               UINT32 source_period, UINT32 output_period, UINT32 block,
               ProcessAudio process, HANDLE stop, HANDLE ready, BridgeStats& stats,
               BOOL mute) {
    ComPtr<IMMDeviceEnumerator> enumerator;
    HRESULT hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL,
                                  IID_PPV_ARGS(&enumerator));
    if (FAILED(hr)) return hr;
    Endpoint capture, render;
    hr = open_endpoint(enumerator.Get(), source, loopback, channels, source_period, capture);
    if (FAILED(hr)) return hr;
    hr = open_endpoint(enumerator.Get(), destination, false, 2, output_period, render);
    if (FAILED(hr)) return hr;
    stats.capture_period = capture.period; stats.render_period = render.period;
    stats.capture_buffer = capture.buffer; stats.render_buffer = render.buffer;
    stats.capture_latency_100ns = capture.latency; stats.render_latency_100ns = render.latency;
    ComPtr<IAudioCaptureClient> input;
    ComPtr<IAudioRenderClient> output;
    hr = capture.client->GetService(IID_PPV_ARGS(&input)); if (FAILED(hr)) return hr;
    hr = render.client->GetService(IID_PPV_ARGS(&output)); if (FAILED(hr)) return hr;

    std::vector<float> source_block(block*channels), stereo(block*2);
    StereoQueue queue;
    InputQueue input_queue;
    std::atomic<double> last_packet{0};
    std::atomic<HRESULT> capture_result{S_OK},dsp_result{S_OK};
    Handle capture_ready, queue_ready, input_ready;
    if (!capture_ready.value || !queue_ready.value || !input_ready.value) return HRESULT_FROM_WIN32(GetLastError());
    const UINT32 render_target = std::min(render.buffer,render.period+240);
    BYTE* render_data = nullptr;
    hr = output->GetBuffer(render_target, &render_data); if (FAILED(hr)) return hr;
    hr = output->ReleaseBuffer(render_target, AUDCLNT_BUFFERFLAGS_SILENT); if (FAILED(hr)) return hr;

    // Capture/DSP and the physical playback scheduler run independently. The
    // render thread never waits on the Python interpreter or a DSP callback.
    auto capture_worker = [&]() -> HRESULT {
        HRESULT hr=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
        if (FAILED(hr)) { capture_result.store(hr); SetEvent(capture_ready.value); return hr; }
        DWORD task_index=0;
        HANDLE mmcss=AvSetMmThreadCharacteristicsW(L"Pro Audio",&task_index);
        hr=capture.client->Start();
        capture_result.store(hr);
        SetEvent(capture_ready.value);
        const HANDLE events[]={stop,capture.event.value};
        while (SUCCEEDED(hr)) {
        const DWORD wake=WaitForMultipleObjects(2,events,FALSE,100);
        if (wake==WAIT_OBJECT_0) break;
        if (wake==WAIT_FAILED) { hr=HRESULT_FROM_WIN32(GetLastError()); break; }
        UINT32 packets = 0;
        hr = input->GetNextPacketSize(&packets); if (FAILED(hr)) break;
        while (packets && SUCCEEDED(hr)) {
            BYTE* data = nullptr; UINT32 frames = 0; DWORD flags = 0;
            UINT64 position = 0, timestamp = 0;
            hr = input->GetBuffer(&data, &frames, &flags, &position, &timestamp);
            if (FAILED(hr)) break;
            if (flags & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) {
                // The first packet is allowed to mark initial discontinuity.
                if (stats.captured_frames) ++stats.discontinuities;
            }
            if (flags & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR) ++stats.timestamp_errors;
            last_packet.store(now_100ns(),std::memory_order_relaxed);
            stats.captured_frames += frames;
            const bool pushed=input_queue.push((flags&AUDCLNT_BUFFERFLAGS_SILENT)?nullptr:reinterpret_cast<float*>(data),
                                frames,(flags&AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR)?0:static_cast<double>(timestamp));
            const HRESULT released = input->ReleaseBuffer(frames);
            if (FAILED(released) && SUCCEEDED(hr)) hr = released;
            if (pushed) SetEvent(input_ready.value);
            else ++stats.input_overruns;
            if (SUCCEEDED(hr)) hr = input->GetNextPacketSize(&packets);
        }
        }
        capture.client->Stop();
        if (mmcss) AvRevertMmThreadCharacteristics(mmcss);
        CoUninitialize();
        return hr;
    };
    std::thread capture_thread([&]() {
        const HRESULT result=capture_worker();
        capture_result.store(result);
        if (FAILED(result)) SetEvent(stop);
    });
    std::thread dsp_thread([&]() {
        DWORD task_index=0;
        HANDLE mmcss=AvSetMmThreadCharacteristicsW(L"Audio",&task_index);
        const HANDLE events[]={stop,input_ready.value};
        HRESULT result=S_OK;
        while (SUCCEEDED(result)) {
            const DWORD wake=WaitForMultipleObjects(2,events,FALSE,100);
            if (wake==WAIT_OBJECT_0) break;
            if (wake==WAIT_FAILED) { result=HRESULT_FROM_WIN32(GetLastError()); break; }
            double block_time=0;
            while (input_queue.pop(source_block.data(),block,block_time)) {
                if (WaitForSingleObject(stop,0)==WAIT_OBJECT_0) break;
                const double started=now_100ns();
                if (process(source_block.data(),stereo.data(),block)) { result=E_ABORT; break; }
                stats.max_callback_ms=std::max(stats.max_callback_ms,(now_100ns()-started)/10000);
                ++stats.callbacks;
                if (!queue.push(stereo.data(),block,block_time)) ++stats.overruns;
                else SetEvent(queue_ready.value);
                stats.max_queue_ms=std::max(stats.max_queue_ms,queue.count()*1000.0/rate);
            }
        }
        if (mmcss) AvRevertMmThreadCharacteristics(mmcss);
        dsp_result.store(result);
        if (FAILED(result)) SetEvent(stop);
    });
    DWORD task_index=0;
    HANDLE mmcss=AvSetMmThreadCharacteristicsW(L"Pro Audio",&task_index);
    if (WaitForSingleObject(capture_ready.value,3000)!=WAIT_OBJECT_0) hr=E_FAIL;
    else hr=capture_result.load();
    if (SUCCEEDED(hr)) hr=render.client->Start();
    if (SUCCEEDED(hr)) SetEvent(ready);
    const HANDLE render_events[]={stop,render.event.value,queue_ready.value};
    while (SUCCEEDED(hr)) {
        const DWORD wake=WaitForMultipleObjects(3,render_events,FALSE,100);
        if (wake==WAIT_OBJECT_0) break;
        if (wake==WAIT_FAILED) { hr=HRESULT_FROM_WIN32(GetLastError()); break; }
        UINT32 padding = 0;
        hr = render.client->GetCurrentPadding(&padding); if (FAILED(hr)) break;
        UINT32 available = padding<render_target ? render_target-padding : 0;
        if (!available) continue;
        const bool recently_captured = now_100ns()-last_packet.load(std::memory_order_relaxed) < 1000000.0;
        if (!padding && queue.primed && recently_captured) ++stats.render_starvations;
        if (!queue.primed && queue.count() >= block) {
            queue.primed = true; ++stats.initial_primes;
        }
        // Refill on either hardware event or completion of a DSP block. A small
        // remaining queue is not an underrun while hardware still has samples.
        bool play_audio=false;
        if (queue.primed) {
            const double desired=render_target+block*.25;
            const auto occupancy=queue.count()+padding;
            const auto reserve=static_cast<UINT64>(block+StereoQueue::taps);
            if (occupancy>render_target+reserve)
                queue.trim_silent_prefix(occupancy-render_target-reserve,reserve);
            queue.smoothed_error=.995*queue.smoothed_error+.005*(static_cast<double>(queue.count()+padding)-desired);
            queue.ratio = 1 + std::clamp(queue.smoothed_error/500000.0, -.0005, .0005);
            const UINT64 queued=queue.count();
            const UINT32 usable=queued>StereoQueue::taps ?
                static_cast<UINT32>((queued-StereoQueue::taps)/queue.ratio) : 0;
            if (usable) {
                available=std::min(available,usable);
                play_audio=true;
            } else if (padding && recently_captured) {
                continue;
            } else {
                if (recently_captured) ++stats.active_underruns;
                queue.clear();
            }
        }
        hr = output->GetBuffer(available, &render_data); if (FAILED(hr)) break;
        float* samples = reinterpret_cast<float*>(render_data);
        if (play_audio) {
            const double source_time = queue.timestamps[queue.read.load(std::memory_order_relaxed) % capacity];
            if (source_time>0) {
                const double latency_ms = (now_100ns()-source_time)/10000 + padding*1000.0/rate;
                if (latency_ms>=0 && latency_ms<1000) {
                    ++stats.timing_samples;
                    stats.mean_transport_ms += (latency_ms-stats.mean_transport_ms)/stats.timing_samples;
                    stats.max_transport_ms = std::max(stats.max_transport_ms, latency_ms);
                }
            }
            for (UINT32 i=0; i<available; ++i) queue.sample(samples+2*i);
        } else {
            std::fill_n(samples, available*2, 0.0f);
        }
        if (mute) std::fill_n(samples, available*2, 0.0f);
        hr = output->ReleaseBuffer(available, 0);
        stats.rendered_frames += available;
    }
    SetEvent(stop);
    capture_thread.join();
    dsp_thread.join();
    render.client->Stop();
    if (SUCCEEDED(hr)) hr=capture_result.load();
    if (SUCCEEDED(hr)) hr=dsp_result.load();
    if (mmcss) AvRevertMmThreadCharacteristics(mmcss);
    return hr;
}
} // namespace

extern "C" __declspec(dllexport) LONG __cdecl BasscallyRun(
    const wchar_t* source, const wchar_t* destination, BOOL loopback,
    UINT32 source_period, UINT32 output_period, UINT32 block, ProcessAudio process,
    HANDLE stop, HANDLE ready, BridgeStats* stats, BOOL mute) {
    if (!source || !destination || !process || !stop || !ready || !stats || !block || block>4096) return E_INVALIDARG;
    *stats = {};
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (SUCCEEDED(hr)) {
        try { hr = bridge(source,destination,loopback,source_period,output_period,block,process,stop,ready,*stats,mute); }
        catch (...) { hr = E_FAIL; }
        CoUninitialize();
    }
    stats->result = hr;
    SetEvent(ready);
    return hr;
}

// Read-only render-loopback probe used by the latency qualification tool. The
// timestamp is the packet's first-frame QPC position in 100 ns units.
using CapturePacket = int(__cdecl*)(const float*,UINT32,UINT32,UINT64,DWORD);
extern "C" __declspec(dllexport) LONG __cdecl BasscallyProbe(
    const wchar_t* endpoint_id, UINT32 width, CapturePacket callback, HANDLE stop, HANDLE ready) {
    HRESULT hr=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
    if (FAILED(hr)) { SetEvent(ready); return hr; }
    ComPtr<IMMDeviceEnumerator> enumerator;
    hr=CoCreateInstance(__uuidof(MMDeviceEnumerator),nullptr,CLSCTX_ALL,IID_PPV_ARGS(&enumerator));
    Endpoint endpoint;
    if (SUCCEEDED(hr)) hr=open_endpoint(enumerator.Get(),endpoint_id,true,width,0,endpoint);
    ComPtr<IAudioCaptureClient> capture;
    if (SUCCEEDED(hr)) hr=endpoint.client->GetService(IID_PPV_ARGS(&capture));
    if (SUCCEEDED(hr)) hr=endpoint.client->Start();
    SetEvent(ready);
    const HANDLE events[]={stop,endpoint.event.value};
    while (SUCCEEDED(hr)) {
        const DWORD wake=WaitForMultipleObjects(2,events,FALSE,100);
        if (wake==WAIT_OBJECT_0) break;
        if (wake==WAIT_FAILED) { hr=HRESULT_FROM_WIN32(GetLastError()); break; }
        UINT32 packets=0;
        hr=capture->GetNextPacketSize(&packets);
        while (SUCCEEDED(hr) && packets) {
            BYTE* data=nullptr; UINT32 frames=0; DWORD flags=0; UINT64 position=0,timestamp=0;
            hr=capture->GetBuffer(&data,&frames,&flags,&position,&timestamp);
            if (FAILED(hr)) break;
            const int abort=callback((flags&AUDCLNT_BUFFERFLAGS_SILENT)?nullptr:reinterpret_cast<float*>(data),
                                     frames,width,timestamp,flags);
            hr=capture->ReleaseBuffer(frames);
            if (abort && SUCCEEDED(hr)) hr=E_ABORT;
            if (SUCCEEDED(hr)) hr=capture->GetNextPacketSize(&packets);
        }
    }
    if (endpoint.client) endpoint.client->Stop();
    capture.Reset(); endpoint.client.Reset(); enumerator.Reset();
    CoUninitialize();
    return hr;
}

// Keep the virtual render engine at an explicitly supported smaller shared
// period using a silent stream. Other system playback remains mixed by Windows.
extern "C" __declspec(dllexport) LONG __cdecl BasscallyAnchor(
    const wchar_t* endpoint_id, UINT32 period, HANDLE stop, HANDLE ready, UINT32* actual_period) {
    HRESULT hr=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
    if (FAILED(hr)) { SetEvent(ready); return hr; }
    ComPtr<IMMDeviceEnumerator> enumerator;
    Endpoint endpoint;
    ComPtr<IAudioRenderClient> output;
    hr=CoCreateInstance(__uuidof(MMDeviceEnumerator),nullptr,CLSCTX_ALL,IID_PPV_ARGS(&enumerator));
    if (SUCCEEDED(hr)) hr=open_endpoint(enumerator.Get(),endpoint_id,false,10,period,endpoint);
    if (SUCCEEDED(hr)) hr=endpoint.client->GetService(IID_PPV_ARGS(&output));
    BYTE* data=nullptr;
    if (SUCCEEDED(hr)) hr=output->GetBuffer(endpoint.buffer,&data);
    if (SUCCEEDED(hr)) hr=output->ReleaseBuffer(endpoint.buffer,AUDCLNT_BUFFERFLAGS_SILENT);
    if (SUCCEEDED(hr)) hr=endpoint.client->Start();
    if (SUCCEEDED(hr)) *actual_period=endpoint.period;
    SetEvent(ready);
    DWORD task_index=0;
    HANDLE mmcss=AvSetMmThreadCharacteristicsW(L"Pro Audio",&task_index);
    const HANDLE events[]={stop,endpoint.event.value};
    while (SUCCEEDED(hr)) {
        const DWORD wake=WaitForMultipleObjects(2,events,FALSE,100);
        if (wake==WAIT_OBJECT_0) break;
        if (wake==WAIT_FAILED) { hr=HRESULT_FROM_WIN32(GetLastError()); break; }
        UINT32 padding=0;
        hr=endpoint.client->GetCurrentPadding(&padding);
        if (FAILED(hr)) break;
        const UINT32 available=endpoint.buffer-padding;
        if (!available) continue;
        hr=output->GetBuffer(available,&data);
        if (SUCCEEDED(hr)) hr=output->ReleaseBuffer(available,AUDCLNT_BUFFERFLAGS_SILENT);
    }
    if (endpoint.client) endpoint.client->Stop();
    if (mmcss) AvRevertMmThreadCharacteristics(mmcss);
    output.Reset(); endpoint.client.Reset(); enumerator.Reset();
    CoUninitialize();
    return hr;
}
