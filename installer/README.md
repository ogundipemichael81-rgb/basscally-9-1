# Build the Windows installer

The installer contains a PyInstaller onedir application with the Python runtime, native WASAPI DLL, measured HRTF data and reference native profile. Inno Setup packages the application alongside the original VB-CABLE driver package and third-party license notices.

## Reproduce the build

On Windows x64, install Python 3.14, Visual Studio C++ Build Tools with the Windows SDK, and the official [Inno Setup compiler](https://jrsoftware.org/inno-setup/downloads). Obtain the original VB-CABLE Pack46 ZIP from [VB-Audio](https://vb-audio.com/Cable/). Please support VB-Audio and check its [licensing terms](https://vb-audio.com/Services/licensing.htm) if using or distributing it professionally.

From the repository root:

```powershell
python -m venv .venv-installer
.\.venv-installer\Scripts\python.exe -m pip install --only-binary=:all: -r installer\requirements-build.txt
powershell -ExecutionPolicy Bypass -File installer\build_installer.ps1 `
  -DriverArchive 'C:\path\to\VBCABLE_Driver_Pack46.zip' `
  -InnoCompiler 'C:\path\to\ISCC.exe'
```

The build verifies the vendor installer signature, compiles the native bridge, generates a hash-bound reference profile, executes the DSP regression tests, packages the app, runs the frozen executable's self-test and builds the setup executable. It writes the installer and SHA-256 checksum to `installer/output/`.

## Installation and recovery behavior

The installer uses a per-user installation directory. The VB-CABLE setup is invoked interactively, with Windows elevation, when a compatible driver is absent. Existing installations skip that driver step. The application configures the ten-channel format at launch, retains a per-user format backup, and restores Windows playback routes on exit or unexpected termination. The uninstaller leaves the independently licensed virtual cable installed. Users can restore the original cable formats using the associated Start menu shortcut while the monitor is closed.

The frozen app's `--self-test <json-path>` checks its DSP tests, native library load and integrity, Tcl runtime and WASAPI availability without changing playback routes. `--check-driver` returns success when the expected multichannel virtual endpoint and capture endpoint are present.

The release profile uses 480-frame capture/render periods and a 720-frame target playback buffer. The source qualification scripts remain available for more detailed per-machine performance validation. The reference Windows measurements and stress audit are in `docs/`.
