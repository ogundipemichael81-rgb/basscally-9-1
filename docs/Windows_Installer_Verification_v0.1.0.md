# Windows installer verification, v0.1.0

The Windows x64 release was built using Python 3.14, PyInstaller 6.22.3 and Inno Setup 7.1.1. The setup executable is 74,810,792 bytes. Its SHA-256 is `ba501bc072c004d71c2cf18dbc2300543557f679287698e72cf19070d40a8a24`.

| Check | Result |
| --- | --- |
| Native C++ bridge build | Passed |
| Source DSP regression suite | 6 / 6 passed |
| Frozen runtime self-test | 6 / 6 passed; native DLL integrity, Tcl and WASAPI available |
| Installer deployment to a separate test directory | Passed |
| Installed runtime self-test | 6 / 6 passed |
| Existing VB-CABLE driver detection | Passed |
| First launch and automatic native WASAPI selection | Passed, ten input channels, 480-frame periods |
| Ten-channel signal and binaural output | Passed, native signal and rendering detected |
| Stream errors, discontinuities, underruns, overruns and render starvation at signal checkpoint | 0 |
| Graceful monitor closure | Passed; Windows playback restored |
| Uninstall test copy | Passed |

At the signal checkpoint the monitor had processed 2,735 callbacks. There were 26 DSP processing-budget misses, absorbed by the delivery queues, with no reported delivery interruption. The original development monitor was restarted successfully after testing.

The included VB-Audio driver setup signature was verified. Basscally's installer is unsigned. This test used Windows 11 on a machine with VB-CABLE already installed; the clean-machine driver installation and restart path, Windows 10, additional hardware and extended production sessions require further qualification. The signal test validates routing and rendering, while the previous latency and stress benchmarks remain specific to the development machine.
