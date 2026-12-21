"""Python binding for the direct event-driven Windows Core Audio transport."""
import ctypes as c
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import numpy as np

from windows_route import CABLE_91_ID, PHYSICAL_ID
from native_format import CAPTURE_ID

U32=c.c_uint32
U64=c.c_uint64
P=c.c_void_p


class BridgeStats(c.Structure):
    _fields_=[('result',c.c_long),
              *[(name,U32) for name in ('capture_period','render_period','capture_buffer','render_buffer')],
              *[(name,U64) for name in ('capture_latency_100ns','render_latency_100ns','captured_frames',
                                       'rendered_frames','discontinuities','timestamp_errors','active_underruns',
                                       'overruns','callbacks','initial_primes','render_starvations','input_overruns')],
              *[(name,c.c_double) for name in ('max_callback_ms','max_queue_ms','mean_transport_ms','max_transport_ms')],
              ('timing_samples',U64)]

    def report(self):
        return {name:getattr(self,name) for name,_ in self._fields_}


CALLBACK=c.CFUNCTYPE(c.c_int,c.POINTER(c.c_float),c.POINTER(c.c_float),U32)


class TimingAnchor:
    """A silent shared stream requesting the virtual render endpoint's legal period."""
    def __init__(self,period,dll,kernel):
        self.period=period
        self.dll=dll
        self.kernel=kernel
        self.actual_period=U32()
        self.result=None
        self.stop=kernel.CreateEventW(None,True,False,None)
        self.ready=kernel.CreateEventW(None,True,False,None)
        self.dll.BasscallyAnchor.argtypes=(c.c_wchar_p,U32,P,P,c.POINTER(U32))
        self.dll.BasscallyAnchor.restype=c.c_long
        self.thread=Thread(target=self._run,daemon=True)

    def _run(self):
        self.result=self.dll.BasscallyAnchor(CABLE_91_ID,self.period,self.stop,self.ready,c.byref(self.actual_period))

    def start(self):
        self.thread.start()
        if self.kernel.WaitForSingleObject(self.ready,6000)!=0 or not self.actual_period.value:
            self.close()
            raise OSError(f'Virtual render period unavailable: 0x{(self.result or 0)&0xffffffff:08X}')

    def close(self):
        if self.stop:
            self.kernel.SetEvent(self.stop)
        if self.thread.ident:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                raise RuntimeError('The native timing anchor did not stop')
        for key in ('stop','ready'):
            handle=getattr(self,key)
            if handle:
                self.kernel.CloseHandle(handle)
                setattr(self,key,None)


class NativeStream:
    """A native WASAPI render/capture stream with the existing DSP callback contract."""
    def __init__(self,callback,*,loopback=True,capture_period=0,render_period=0,block=480,mute=False,anchor_period=0,destination_id=None):
        self.callback=callback
        self.loopback=loopback
        self.capture_period=capture_period
        self.render_period=render_period
        self.block=block
        self.mute=mute
        self.anchor_period=anchor_period
        self.destination_id=destination_id or PHYSICAL_ID
        if not (self.destination_id and (CABLE_91_ID if loopback else CAPTURE_ID)):
            raise RuntimeError('The requested Windows capture and playback endpoints are unavailable')
        self.anchor=None
        self.stats=BridgeStats()
        self.error=None
        self.thread=None
        self.kernel=c.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateEventW.argtypes=(P,c.c_int,c.c_int,c.c_wchar_p)
        self.kernel.CreateEventW.restype=P
        self.kernel.SetEvent.argtypes=(P,)
        self.kernel.WaitForSingleObject.argtypes=(P,U32)
        self.kernel.WaitForSingleObject.restype=U32
        self.kernel.CloseHandle.argtypes=(P,)
        self.stop_event=self.ready_event=None
        self.dll=c.CDLL(str(Path(__file__).with_name('native_wasapi.dll')))
        self.dll.BasscallyRun.argtypes=(c.c_wchar_p,c.c_wchar_p,c.c_int,U32,U32,U32,
                                      CALLBACK,P,P,c.POINTER(BridgeStats),c.c_int)
        self.dll.BasscallyRun.restype=c.c_long
        self._callback=CALLBACK(self._process)
        self.timestamps=SimpleNamespace(inputBufferAdcTime=0.,outputBufferDacTime=0.)

    def _process(self,source,destination,frames):
        try:
            incoming=np.ctypeslib.as_array(source,shape=(frames*10,)).reshape(frames,10)
            outgoing=np.ctypeslib.as_array(destination,shape=(frames*2,)).reshape(frames,2)
            self.callback(incoming,outgoing,frames,self.timestamps,False)
            return 0
        except BaseException as error:
            self.error=error
            return 1

    def _run(self):
        try:
            result=self.dll.BasscallyRun(CABLE_91_ID if self.loopback else CAPTURE_ID,self.destination_id,
                                        self.loopback,self.capture_period,self.render_period,self.block,
                                        self._callback,self.stop_event,self.ready_event,c.byref(self.stats),self.mute)
            if result<0 and self.error is None:
                self.error=OSError(f'Native WASAPI error 0x{result&0xffffffff:08X}')
        finally:
            self.kernel.SetEvent(self.ready_event)

    def start(self):
        if self.thread:
            raise RuntimeError('A native stream can only be started once')
        self.stop_event=self.kernel.CreateEventW(None,True,False,None)
        self.ready_event=self.kernel.CreateEventW(None,True,False,None)
        if not self.stop_event or not self.ready_event:
            self.close()
            raise c.WinError(c.get_last_error())
        if self.anchor_period:
            self.anchor=TimingAnchor(self.anchor_period,self.dll,self.kernel)
            try:
                self.anchor.start()
            except Exception:
                self.close()
                raise
        self.thread=Thread(target=self._run,daemon=True)
        self.thread.start()
        if self.kernel.WaitForSingleObject(self.ready_event,6000)!=0 or not self.active or self.stats.result<0:
            self.close()
            raise self.error or OSError(f'Native stream failed to initialize (0x{self.stats.result&0xffffffff:08X})')

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive() and not self.error
                    and (not self.anchor or self.anchor.thread.is_alive()))

    @property
    def latency(self):
        return self.stats.capture_latency_100ns/1e7,self.stats.render_latency_100ns/1e7

    def close(self):
        if self.stop_event:
            self.kernel.SetEvent(self.stop_event)
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                raise RuntimeError('The native audio thread did not stop')
        if self.anchor:
            self.anchor.close()
            self.anchor=None
        for key in ('stop_event','ready_event'):
            handle=getattr(self,key)
            if handle:
                self.kernel.CloseHandle(handle)
                setattr(self,key,None)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self,*_):
        self.close()
