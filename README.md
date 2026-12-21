# Basscally 9.1

Open-source binaural headphone monitoring for Windows, with discrete 9.1 PCM, stereo virtualization and a native event-driven WASAPI transport.

Basscally renders nine individually located full-range speakers and one LFE channel into a two-ear headphone signal. It combines measured HRIRs, calibrated short reflections, phase-coherent bass management and smooth playback controls. The rear-center +30° preset is available for ordinary stereo music.

## Features

- Native ten-channel 9.1 input at 48 kHz and binaural stereo output.
- Auto Surround, Native 9.1, Rear +30° and Stereo Bypass modes.
- Individual speaker auditions, adjustable bass/LFE and peak protection.
- C++ shared-mode WASAPI capture and playback with separate native capture, DSP and rendering threads.
- Automatic compatibility fallback to the established PortAudio WASAPI path and Windows playback restoration on failure.

## Download

The current release is distributed as source code. Download and extract the [ZIP archive](https://github.com/ogundipemichael81-rgb/basscally-9-1/archive/refs/heads/main.zip), or clone the repository with Git:

```powershell
git clone https://github.com/ogundipemichael81-rgb/basscally-9-1.git
cd basscally-9-1
```

## Install and run

**Requirements:** Windows 10 or 11 x64, Python 3.12 or newer (the development machine uses Python 3.14), headphones, and [VB-CABLE Pack46](https://vb-audio.com/Cable/) or newer with its multichannel endpoint. VB-CABLE is independently distributed by VB-Audio under its donationware license; please support its developers and see their [professional-use licensing terms](https://vb-audio.com/Services/licensing.htm).

1. Install VB-CABLE from its official site and restart Windows as its installer requires.
2. In PowerShell, from the repository directory, create and activate a Python virtual environment.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

3. Run `python launch.py` or open `Start_Basscally.cmd`. The launcher discovers the Windows cable endpoints and configures their ten-channel 48 kHz PCM format, saving the original formats locally. Pick your physical headphone endpoint and use **Start** or **Stop** to control system-wide routing.
4. Play stereo content in Auto Surround or Rear +30°. Use Native 9.1 for discrete ten-channel sources, or select a speaker in **Test 9.1 channels** to audition its position.

If PowerShell prevents virtual-environment activation, the environment's Python executable also works directly:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe launch.py
```

The initial setup uses the PortAudio compatibility transport until the native transport is built and qualified on the current machine. Closing the monitor restores the previous Windows playback routes. `Restore_Windows_Audio.cmd` provides emergency restoration after the monitor is closed. To restore original cable endpoint formats, close the monitor and run `python native_format.py --restore`.

## Build and qualify the native transport

Install Visual Studio C++ Build Tools and the Windows SDK. With the monitor closed and Windows playback on a physical device, run:

```powershell
powershell -ExecutionPolicy Bypass -File .\build_native.ps1
python qualify_native.py
```

Qualification generates a ten-channel test stream, checks the native capture/render path under four concurrent analysis workloads, and compares the native and compatibility paths with short audible test signals using timestamped WASAPI loopback captures. Keep headphones at a comfortable volume and pause other audio during the measurement. A locally generated profile enables the native DLL when the delivery test is clean and measured latency improves. The profile is bound to the compiled DLL's hash.

The next time `launch.py` starts, the qualified native bridge is automatically selected for compatible 48 kHz stereo playback endpoints. Other devices preserve the compatibility transport. Native timing and delivery counters appear in the app's health status.

## Benchmarks

The development machine uses Windows, VB-CABLE and a Realtek headphone output. Tests used 48 kHz PCM and matched signals between the virtual and physical Windows render endpoints.

| Metric | Result |
| --- | ---: |
| PortAudio measured playback latency | 82.28 ms |
| Native WASAPI measured playback latency | **73.01 ms** |
| Measured latency reduction | 9.27 ms (11.3%) |
| DSP algorithmic delay | 11.67 ms |
| Sustained transport stress test | 90 seconds |
| Competing spectral workloads | 4 |
| Playback mode changes | 92 |
| Capture discontinuities | 0 |
| Input/output overruns and playback underruns | 0 |
| Processing-budget overruns | 1, absorbed by the queues |
| Standalone DSP regression tests | 6 passed |

[Latency data](docs/Native_WASAPI_Latency_Comparison_v07.json) · [Stress data](docs/Native_WASAPI_Stress_v07.json) · [Engineering findings](docs/Windows_Latency_Findings.md)

## Current limitations

- The 73.01 ms result is a software render-to-render measurement on one laptop. Application buffering, the physical output path, headphones and other hardware affect actual end-to-end latency.
- Real-time instrument monitoring is still latency-sensitive. The tested Realtek render and VB-CABLE capture endpoints have 10 ms minimum shared-mode periods; a smaller queue tested at 65.87 ms produced playback interruptions and was rejected.
- The 90-second stress run provides evidence under a controlled workload. Extended production sessions, diverse sound cards and personal headphone auditions remain part of future qualification.
- Native 9.1 requires a ten-channel PCM source and compatible Windows endpoints. Stereo sources can use virtual surround; their spatial channels are derived from the stereo signal.
- The renderer uses measured MIT KEMAR HRTFs. Individual listeners may perceive elevation, depth and front/back localization differently.
- Windows system-wide monitoring currently relies on VB-CABLE. Direct DAW integration and Android support are development milestones. The native transport is a C++ user-mode WASAPI bridge; the current spatial DSP runs in Python.
- Installation currently requires Python dependencies. The native bridge additionally requires a local C++ build and qualification; ready-to-install binaries and installer packages are future release deliverables.

## Direct DAW monitoring and Android

A future DAW plug-in would accept the multichannel mix directly from a track or monitoring bus and provide the two-ear Basscally output to the DAW's audio interface. This removes the system-wide virtual-cable hop and gives the DAW control over its monitoring latency. The current Windows application provides system-wide playback; the DAW plug-in is a development milestone.

The [Android plan](docs/ANDROID_PLAN.md) covers a portable C++ renderer and the Oboe/AAudio playback path, including the limitations of cross-application playback capture.

## Developer notes

```powershell
python -m unittest discover -s . -p test_realtime_dsp.py -v
```

The Python renderer and SOFA helper functions can be tested without the Windows transport. `native_wasapi.cpp` implements the user-mode native audio bridge. `native_transport.py` binds it to the existing renderer. `verify_native_bridge.py` and `measure_native_latency.py` provide hardware-dependent verification. `verify_spatial_quality.py` optionally measures a stereo reference using an installed FFmpeg executable.

## License and credits

Basscally source code is available under the [MIT License](LICENSE). The included MIT KEMAR SOFA dataset retains its [original attribution and license](assets/NOTICE.md). Credit to William G. Gardner and Keith D. Martin for their KEMAR measurements.
