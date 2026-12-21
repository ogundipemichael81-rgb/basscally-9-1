"""Restore the physical route when the headphone app exits unexpectedly."""
import ctypes as c
import sys
from windows_route import CABLE_IDS, defaults, set_defaults

def run(pid,restore):
    kernel=c.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.restype=c.c_void_p
    kernel.WaitForSingleObject.argtypes=(c.c_void_p,c.c_uint)
    kernel.CloseHandle.argtypes=(c.c_void_p,)
    handle=kernel.OpenProcess(0x00100000,False,pid)
    if handle:
        kernel.WaitForSingleObject(handle,0xffffffff)
        kernel.CloseHandle(handle)
    current=defaults()
    target=[old if actual.lower() in CABLE_IDS else actual
            for actual,old in zip(current,restore)]
    if target!=current:
        set_defaults(target)


if __name__=='__main__':
    run(int(sys.argv[1]),sys.argv[2:5])
