"""Compare the two playback transports using timestamped render-loopback audio."""
import argparse
import ctypes as c
import json
from pathlib import Path
from threading import Thread
from time import sleep

import numpy as np
from scipy.signal import butter,correlate,sosfilt

from monitor import Headphones,RATE,ARRIVAL,STREAM_BLOCK,STREAM_LATENCY
from native_transport import NativeStream
from windows_route import CABLE_91_ID,PHYSICAL_ID,physical_name
import sounddevice as sd

P=c.c_void_p
U32=c.c_uint32
PACKET=c.CFUNCTYPE(c.c_int,c.POINTER(c.c_float),U32,U32,c.c_uint64,U32)


class LoopbackProbe:
    def __init__(self,endpoint,width):
        self.endpoint,self.width=endpoint,width
        self.packets=[]
        self.times=[]
        self.flags=[]
        self.result=None
        self.dll=c.CDLL(str(Path(__file__).with_name('native_wasapi.dll')))
        self.dll.BasscallyProbe.argtypes=(c.c_wchar_p,U32,PACKET,P,P)
        self.dll.BasscallyProbe.restype=c.c_long
        self.kernel=c.WinDLL('kernel32',use_last_error=True)
        self.kernel.CreateEventW.argtypes=(P,c.c_int,c.c_int,c.c_wchar_p)
        self.kernel.CreateEventW.restype=P
        self.kernel.SetEvent.argtypes=(P,)
        self.kernel.CloseHandle.argtypes=(P,)
        self.kernel.WaitForSingleObject.argtypes=(P,U32)
        self.kernel.WaitForSingleObject.restype=U32
        self.stop=self.kernel.CreateEventW(None,True,False,None)
        self.ready=self.kernel.CreateEventW(None,True,False,None)
        self.callback=PACKET(self._packet)
        self.thread=Thread(target=self._run,daemon=True)

    def _packet(self,data,n,width,timestamp,flags):
        try:
            if data:
                packet=np.ctypeslib.as_array(data,shape=(n*width,)).reshape(n,width).copy()
            else:
                packet=np.zeros((n,width),dtype='float32')
            self.packets.append(packet)
            self.times.append(timestamp+np.arange(n,dtype='float64')*1e7/RATE if not flags&4 else np.full(n,np.nan))
            self.flags.append(flags)
            return 0
        except Exception:
            return 1

    def _run(self):
        self.result=self.dll.BasscallyProbe(self.endpoint,self.width,self.callback,self.stop,self.ready)

    def __enter__(self):
        self.thread.start()
        if self.kernel.WaitForSingleObject(self.ready,6000)!=0 or not self.thread.is_alive():
            self.__exit__(None,None,None)
            raise RuntimeError(f'Loopback probe could not start: 0x{(self.result or 0)&0xffffffff:08X}')
        return self

    def __exit__(self,*_):
        self.kernel.SetEvent(self.stop)
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            raise RuntimeError('Loopback probe did not stop')
        self.kernel.CloseHandle(self.stop)
        self.kernel.CloseHandle(self.ready)
        if self.result:
            raise OSError(f'Loopback probe failed: 0x{self.result&0xffffffff:08X}')

    def samples(self):
        return np.concatenate(self.packets),np.concatenate(self.times)


def match(data,times,template):
    # A normalized matched filter remains reliable if endpoint playback volume differs.
    n=len(template)
    correlation=correlate(data,template,mode='valid',method='fft')
    power=np.concatenate(([0.],np.cumsum(data**2)))
    norm=np.sqrt(np.maximum((power[n:]-power[:-n])*np.sum(template**2),1e-18))
    similarity=correlation/norm
    similarity[norm<np.sqrt(np.sum(template**2))*1e-4]=0
    index=int(np.argmax(similarity))
    return float(times[index]),float(similarity[index])


def run(backend,warmup_seconds=0.):
    rng=np.random.default_rng(91)
    source=np.zeros((round((3+warmup_seconds)*RATE),10),dtype='float32')
    pulse_length=round(.085*RATE)
    pulse_starts=[round((v+warmup_seconds)*RATE) for v in (.5,1.35,2.2)]
    for start in pulse_starts:
        pulse=sosfilt(butter(2,[600,4200],btype='bandpass',fs=RATE,output='sos'),rng.standard_normal(pulse_length))
        pulse=(pulse/np.max(abs(pulse))*.055*np.hanning(pulse_length)).astype('float32')
        source[start:start+pulse_length,0]=pulse
        source[start:start+pulse_length,1]=pulse
    expected_dsp=Headphones('native',.85,0,1.5)
    expected=np.concatenate([expected_dsp.process(source[i:i+STREAM_BLOCK]) for i in range(0,len(source),STREAM_BLOCK)])
    delay=expected_dsp.split.delay+ARRIVAL+expected_dsp.guard.lookahead
    dsp=Headphones('native',.85,0,1.5)
    dsp.prepare(STREAM_BLOCK,10)
    def callback(a,b,n,t,s):
        b[:]=dsp.process(a)
    devices=sd.query_devices()
    def device(text,direction,n):
        return next(i for i,d in enumerate(devices) if text in d['name'].lower()
                    and d['max_'+direction+'_channels']>=n
                    and sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI')
    cable=device('cable in 16ch','output',10)
    if backend=='portaudio':
        stream=sd.Stream(device=(device('cable output','input',10),device(physical_name().lower(),'output',2)),
                         channels=(10,2),samplerate=RATE,blocksize=STREAM_BLOCK,dtype='float32',
                         latency=STREAM_LATENCY,callback=callback)
    else:
        stream=NativeStream(callback,loopback=backend=='native-loopback',
                            anchor_period=128 if backend=='native-anchor' else 0)
    with stream,LoopbackProbe(CABLE_91_ID,10) as original,LoopbackProbe(PHYSICAL_ID,2) as rendered:
        with sd.OutputStream(device=cable,channels=10,samplerate=RATE,dtype='float32',latency='high') as output:
            output.write(source)
        sleep(.35)
    input_audio,input_times=original.samples()
    output_audio,output_times=rendered.samples()
    results=[]
    for start in pulse_starts:
        a,quality_a=match(input_audio[:,0],input_times,source[start:start+pulse_length,0])
        b,quality_b=match(output_audio[:,0],output_times,expected[start+delay:start+delay+pulse_length,0])
        results.append({'latency_ms':(b-a)/10000,'source_match':quality_a,'render_match':quality_b})
    report={'backend':backend,'warmup_seconds':warmup_seconds,'measurements':results,
            'median_ms':float(np.median([v['latency_ms'] for v in results]))}
    if isinstance(stream,NativeStream):
        report['bridge_stats']=stream.stats.report()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report',type=Path,required=True)
    parser.add_argument('--warmup-seconds',type=float,default=0.)
    parser.add_argument('--backends',nargs='+',default=['portaudio','native-capture','native-loopback'])
    args=parser.parse_args()
    results=[]
    for backend in args.backends:
        result=run(backend,args.warmup_seconds)
        results.append(result)
        print(json.dumps(result,indent=2),flush=True)
    with args.report.open('x',encoding='utf-8') as file:
        json.dump(results,file,indent=2)
    for result in results:
        assert all(.7<v['source_match'] and .65<v['render_match'] and 0<v['latency_ms']<250 for v in result['measurements']),result
