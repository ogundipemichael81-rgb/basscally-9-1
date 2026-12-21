# Windows production latency

The installed Realtek playback endpoint and VB-CABLE capture endpoint both report a 480-frame minimum shared-mode engine period at 48 kHz (10 ms). The VB-CABLE render endpoint reports a 128-frame minimum. These were queried through IAudioClient3 on the current machine.

The measured PortAudio configurations reported:

| Configuration | Input latency | Output latency |
| --- | ---: | ---: |
| Shared, 480 frames | 22 ms | 32 ms |
| Shared, 240 frames | 22 ms | 27 ms |
| Shared, 360 frames | 22 ms | 29.5 ms |
| Exclusive capture and render, 480 frames | 21.33 ms | 31.33 ms |
| Exclusive capture and render, 240 frames | 21.33 ms | 26.33 ms |

These are API estimates and omit the renderer's delay and any additional source/driver buffering. The 240-frame callback has a 5 ms processing budget even though the hardware endpoints still report a 10 ms engine period. The 240- and 360-frame profiles exceeded their callback deadlines 761 and 48 times respectively in 90-second stress tests. The 480-frame profile aligns with the hardware's shared engine period.

The deployed profile uses 480 frames and a 3 ms peak-protection lookahead, yielding 11.67 ms of DSP delay and an aggregate reported latency estimate of 65.67 ms. It passed the 90-second four-workload stress test with zero deadline misses or stream flags. A zero suggested-latency request reported the same transport latency as the low-latency setting. Callback timestamps reported a 10 ms input-to-output span, which differs from the separate PortAudio latency estimates; physical loopback measurement is needed to determine actual end-to-end latency.

## Transport design and remaining work

Build an event-driven native C++ WASAPI bridge using [IAudioClient3](https://learn.microsoft.com/en-us/windows/win32/api/audioclient/nn-audioclient-iaudioclient3), querying legal endpoint periods and controlling capture/render queues independently. Evaluate shared-mode loopback capture on the ten-channel render endpoint with its 128-frame minimum period to determine whether the virtual capture hop can be bypassed. Measure physical loopback latency and clock drift, and qualify device recovery under sustained load. The current endpoint minimum periods constrain achievable latency on this hardware. A direct DAW plug-in or hardware/ASIO monitoring route can also avoid the system-wide virtual-cable hop for live instrument monitoring while sharing the same binaural DSP reference.

Keep the existing bass and LFE FIR response, directional HRTFs, and matched loudness as regression targets for either transport. A portable native renderer will also be the foundation for the Android implementation described in [ANDROID_PLAN.md](ANDROID_PLAN.md).

## Native bridge implementation and measurement

`native_wasapi.cpp` implements an event-driven C++ WASAPI transport using the installed Windows SDK. Capture reading, DSP processing and render scheduling run on separate threads, with bounded single-producer single-consumer queues. Capture packets are copied and released before DSP runs. Capture and playback clock differences are handled with a common-phase, 16-tap fractional interpolator; the Basscally HRTF renderer and bass/LFE crossover remain the same Python DSP. The render thread can refill hardware from either a device event or a newly processed DSP block. The queue can trim initialization silence before the first audible program sample, preserving actual musical timing. The Python binding is `native_transport.py`; `build_native.ps1` rebuilds the DLL with Visual Studio C++ Build Tools.

The measurement tool `measure_native_latency.py` sends three distinct short test signals to the ten-channel VB-CABLE render endpoint, records timestamped WASAPI loopback at that endpoint and the Realtek render endpoint, and matches the signals against the expected binaural response. This measures the Windows render-to-render path including the DSP and virtual-cable hop, up to the hardware audio engine. It does not measure acoustic output or external application buffering.

The second measurement run recorded a median of 86.81 ms for the existing PortAudio route, 72.75 ms for the native direct-capture bridge, and 107.43 ms for native render-loopback capture. Direct capture is the lower-latency candidate. The completed stress qualification determines whether it is suitable for default system playback. See `Native_WASAPI_Latency_Comparison_v02.json`.

### Deployed native profile

The development machine's final `Native_Transport_Profile.json` selected the native direct-capture bridge (480-frame capture/render periods, 720-frame Realtek target padding). Each installation generates its own profile with `qualify_native.py`, binding it to the locally qualified DLL. The matched-signal test in `Native_WASAPI_Latency_Comparison_v07.json` measured 82.28 ms median for PortAudio and 73.01 ms for the native path, a 9.27 ms improvement. These loopback measurements are distinct from the earlier approximate 65.67 ms reported-latency sum. They exclude additional application buffering and physical headphone/acoustic delay.

In the 90-second `Native_WASAPI_Stress_v07.json` test with four concurrent spectral processes and 92 mode changes, all ten channels passed, and capture discontinuities, producer underruns, input/output overruns, playback underruns and hardware starvation were zero. One computation exceeded the nominal 10 ms block period; the independent queues absorbed it without a playback interruption. A smaller queue setting measured 65.87 ms but suffered interruptions and was rejected. A 128-frame virtual-render timing anchor and the loopback capture route failed to yield a stable lower-latency measurement. The live ten-channel probe verified native WASAPI, nonzero input/output and zero stream errors after deployment.

The remaining latency is constrained by the shared endpoint periods and the virtual-cable route. A direct DAW plug-in or custom signed audio endpoint is the next architecture milestone for genuinely low-latency instrument monitoring.

### How the data travels

1. A Windows application sends PCM audio to the ten-channel VB-CABLE render endpoint. Each 48 kHz frame carries one sample for each speaker, including LFE.
2. Windows delivers capture packets to a dedicated C++ reader as soon as WASAPI signals its device event. The reader releases the device-owned packet immediately after copying it to the input queue.
3. The DSP worker consumes 480-frame blocks (10 ms), using the established nine-direction HRTF scene, coherent bass crossover, LFE level and peak protection. Its algorithmic delay is 11.67 ms.
4. The resulting two-ear samples enter a bounded stereo queue. A common-phase fractional interpolator corrects small differences in the virtual and Realtek device clocks. Its calculated magnitude response across fractional phases differs by less than 0.083 dB at sampled frequencies from 60 Hz through 20 kHz; LFE and main-channel bass processing are unchanged.
5. A native playback thread responds to both hardware events and DSP completion, maintaining a controlled Realtek buffer. Audio remains shared-mode for system-wide compatibility. The application monitors discontinuities, queue starvation, overruns and processing time, with the established Windows route recovery available on failure.

Reducing a buffer reduces time available for the next block to arrive. Production qualification therefore considers measured render-to-render latency and uninterrupted playback together. The current VB-CABLE and Realtek capture/render engine periods still constrain latency; the C++ transport gives us direct control over the scheduling and queues within those limits.
