"""Launch Basscally and support the packaged application helper commands."""
import sys
from pathlib import Path
import json
import multiprocessing
from runtime_paths import ROOT,state_path


def self_test(report_path):
    """Check the packaged runtime without starting playback or changing Windows routing."""
    import ctypes
    import hashlib
    import io
    import tkinter
    import unittest
    import sounddevice as sd
    import test_realtime_dsp

    log=io.StringIO()
    suite=unittest.defaultTestLoader.loadTestsFromModule(test_realtime_dsp)
    tests=unittest.TextTestRunner(stream=log,verbosity=2).run(suite)
    tkinter.Tcl()
    dll=ROOT/'native_wasapi.dll'
    ctypes.CDLL(str(dll))
    profile=json.loads((ROOT/'Release_Native_Profile.json').read_text(encoding='utf-8'))
    integrity=profile['dll_sha256']==hashlib.sha256(dll.read_bytes()).hexdigest()
    wasapi=any('WASAPI' in host['name'] for host in sd.query_hostapis())
    passed=tests.wasSuccessful() and integrity and wasapi
    report={'passed':passed,'tests':tests.testsRun,'native_library_integrity':integrity,
            'wasapi_available':wasapi,'tcl_available':True,'frozen':bool(getattr(sys,'frozen',False)),
            'test_log':log.getvalue()}
    Path(report_path).write_text(json.dumps(report,indent=2),encoding='utf-8')
    return 0 if passed else 1


def require_monitor_closed():
    import ctypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenMutexW.argtypes=(ctypes.c_uint32,ctypes.c_int,ctypes.c_wchar_p)
    kernel.OpenMutexW.restype=ctypes.c_void_p
    kernel.CloseHandle.argtypes=(ctypes.c_void_p,)
    handle=kernel.OpenMutexW(0x00100000,False,'Local\\BasscallyHeadphoneAudio')
    if handle:
        kernel.CloseHandle(handle)
        raise RuntimeError('Close the Basscally monitor before restoring Windows audio or endpoint formats.')


def main():
    args=sys.argv[1:]
    if args and args[0]=='--watchdog':
        from route_watchdog import run
        run(int(args[1]),args[2:5])
        return 0
    if args and args[0]=='--check-driver':
        from windows_route import CABLE_91_ID,CAPTURE_ID
        return 0 if CABLE_91_ID and CAPTURE_ID else 3
    if args and args[0]=='--self-test':
        return self_test(args[1])
    if args and args[0]=='--restore-audio':
        require_monitor_closed()
        from restore_windows_audio import restore
        restore()
        if getattr(sys,'frozen',False):
            from tkinter import messagebox
            messagebox.showinfo('Basscally 9.1','Windows playback restored.')
        return 0
    if args and args[0]=='--restore-format':
        require_monitor_closed()
        from native_format import apply
        apply(restore=True)
        if getattr(sys,'frozen',False):
            from tkinter import messagebox
            messagebox.showinfo('Basscally 9.1','Original VB-CABLE endpoint formats restored.')
        return 0
    if args:
        raise ValueError(f'Unknown application option: {args[0]}')
    if getattr(sys,'frozen',False):
        from windows_route import CABLE_91_ID,CAPTURE_ID
        if not (CABLE_91_ID and CAPTURE_ID):
            from tkinter import messagebox
            messagebox.showwarning('VB-CABLE required', 'Install the included VB-CABLE driver using the Basscally Start menu shortcut, then restart Windows and open Basscally again.')
            return 3
    from app import main as run_app
    run_app(configure_endpoints=True)
    return 0


if __name__=='__main__':
    multiprocessing.freeze_support()
    try:
        sys.exit(main())
    except Exception:
        import traceback
        detail=traceback.format_exc()
        state_path('Launch_Error.txt').write_text(detail,encoding='utf-8')
        if len(sys.argv)>2 and sys.argv[1]=='--self-test':
            Path(sys.argv[2]).write_text(json.dumps({'passed':False,'error':detail},indent=2),encoding='utf-8')
        elif getattr(sys,'frozen',False) and (len(sys.argv)==1 or sys.argv[1] in ('--restore-audio','--restore-format')):
            try:
                from tkinter import messagebox
                messagebox.showerror('Basscally 9.1',f'An error occurred. See {state_path("Launch_Error.txt")} for details.')
            except Exception:
                pass
        elif sys.stderr:
            print(detail,file=sys.stderr)
        sys.exit(1)
