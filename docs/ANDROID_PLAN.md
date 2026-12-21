# Basscally Android development plan

## Phase 1 — portable audio engine

Port the validated 48 kHz headphone renderer to C++ with preallocated buffers and FFT convolution. Preserve the nine speaker directions, HRTF ear-to-ear cues, coherent main/LFE crossover, rear +30° preset, gain calibration and peak protection. Compare the native implementation against the Windows reference using impulses, 60 Hz tones, stereo music, and discrete ten-channel material.

## Phase 2 — Android playback and production monitoring

Build a Kotlin control interface with the C++ DSP connected through JNI and Oboe. Request low-latency audio with AAudio where supported, test actual device buffer sizes and handle route changes. Begin with wired/USB headphones and in-app stereo and multichannel file playback. Show the actual source format and measured latency. Provide Native 9.1, Auto Surround, Rear +30°, Bypass, gain, bass and individual channel auditions.

Use [Android's high-performance audio guidance](https://developer.android.com/ndk/guides/audio/index.html) and [Oboe](https://developer.android.com/games/sdk/oboe) for the audio transport. Bluetooth latency must be measured separately on each supported device.

## Phase 3 — cross-application playback

Evaluate Android 10+ AudioPlaybackCapture with MediaProjection consent for eligible game/media streams. Capture delivers a permitted playback mix and does not provide universal ten-channel device routing. Protected streams and applications that disallow capture must remain outside this path. Investigate an OEM-integrated audio effect or licensed system integration for broader transparent processing; ordinary app permissions alone cannot establish universal replacement of Android audio output.

See [Android playback capture](https://developer.android.com/media/platform/av-capture) and [capture eligibility](https://developer.android.com/reference/android/media/AudioPlaybackCaptureConfiguration).

## Phase 4 — device qualification

Test wired headphones, USB audio and Bluetooth separately across representative Android hardware. Measure end-to-end latency, underruns, CPU and sustained thermal load, battery impact, audio focus, interruptions, route recovery and playback capture permissions. Verify bass/LFE coherence, channel distinction, matched loudness, mono translation and subjective localization against the accepted Windows settings. Release the in-app player first after these checks, then qualify cross-application compatibility independently.
