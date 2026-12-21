"""Sustained ten-channel qualification of the direct Windows Core Audio bridge."""
import argparse
import json
from pathlib import Path
from multiprocessing import get_context
from time import perf_counter, sleep

import numpy as np

from monitor import Headphones,RATE,ARRIVAL,WINDOWS_91,STREAM_BLOCK
from native_transport import NativeStream
from scipy.fft import rfft
import sounddevice as sd


def scheduled_spectral_workload(start_load,stop_load,ready):
    data=np.random.default_rng(91).standard_normal((16384,8))
    ready.set()
    start_load.wait()
    while not stop_load.is_set():
        rfft(data,axis=0)


def verify(seconds,workers_count,loopback,anchor_period=0):
    dsp=Headphones('native',.85,0,1.5)
    dsp.prepare(STREAM_BLOCK,10)
    timings=[]
    frames=0
    power=np.zeros(10)
    native_samples=0
    peak=0.
    switches=0
    last_mode='native'
    native_frames=stereo_frames=0

    def callback(indata,outdata,n,_time,_status):
        nonlocal frames,native_samples,peak,switches,last_mode,native_frames,stereo_frames
        started=perf_counter()
        elapsed=frames/RATE
        if elapsed>=seconds*.5:
            step=int(elapsed*2)%4
            mode=('native','rear-high','surround','bypass')[step]
            dsp.configure(mode,(.85,.7,.9,.85)[step],(1.,0.,2.,0.)[step],(1.5,2.,2.5,0.)[step])
            if mode!=last_mode:
                switches+=1
                last_mode=mode
        outdata[:]=dsp.process(indata)
        peak=max(peak,float(np.max(abs(outdata))))
        if np.max(abs(indata))>1e-5:
            if dsp.native_detected:
                native_frames+=n
            else:
                stereo_frames+=n
        if seconds*.3<elapsed<seconds*.45:
            power[:]+=np.sum(indata.astype('float64')**2,axis=0)
            native_samples+=n
        frames+=n
        timings.append((perf_counter()-started)*1000)

    t=np.arange(RATE//2)/RATE
    native=(.028*np.sin(2*np.pi*t[:,None]*np.array([220,278,336,54,394,452,510,568,626,684]))).astype('float32')
    stereo=native.copy()
    stereo[:,2:]=0
    cable=next(i for i,d in enumerate(sd.query_devices()) if 'cable in 16ch' in d['name'].lower()
               and sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI')
    context=get_context('spawn')
    start_load=context.Event()
    stop_load=context.Event()
    workers=[]
    producer_underflows=0
    stream=NativeStream(callback,loopback=loopback,block=STREAM_BLOCK,mute=True,anchor_period=anchor_period)
    try:
        # Prepare the competing processes before streaming. Starting Python
        # interpreters during a blocking source write can starve the test producer.
        for _ in range(workers_count):
            ready=context.Event()
            worker=context.Process(target=scheduled_spectral_workload,args=(start_load,stop_load,ready),daemon=True)
            workers.append(worker)
            worker.start()
            if not ready.wait(timeout=15):
                raise RuntimeError('Spectral workload could not initialize')
        with stream:
            with sd.OutputStream(device=cable,samplerate=RATE,channels=10,dtype='float32',latency='high') as output:
                for index in range(round(seconds*2)):
                    if not stream.active:
                        raise stream.error or RuntimeError('Native bridge stopped')
                    if index==round(seconds):
                        start_load.set()
                    producer_underflows+=bool(output.write(stereo if index<seconds*.5 or (index>=seconds and index%8<4) else native))
    finally:
        stop_load.set()
        start_load.set()
        for worker in workers:
            worker.join(timeout=5)
            if worker.is_alive():
                worker.terminate()
                worker.join()
    report=stream.stats.report()
    report.update({'source':'render_loopback' if loopback else 'virtual_capture','elapsed_source_seconds':seconds,
                   'anchor_period':anchor_period,
                   'callback_budget_ms':STREAM_BLOCK/RATE*1000,
                   'callback_p99_ms':float(np.percentile(timings,99)),
                   'callback_p999_ms':float(np.percentile(timings,99.9)),
                   'processing_budget_overruns':sum(t>STREAM_BLOCK/RATE*1000 for t in timings),
                   'dsp_delay_ms':(dsp.split.delay+ARRIVAL+dsp.guard.lookahead)/RATE*1000,
                   'native_frames':native_frames,'stereo_frames':stereo_frames,'mode_switches':switches,
                   'peak_before_transport':peak,'channel_rms':dict(zip(WINDOWS_91,np.sqrt(power/max(native_samples,1)).tolist())),
                   'worker_exit_codes':[worker.exitcode for worker in workers],
                   'producer_underflows':producer_underflows})
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds',type=int,default=120)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--loopback',action='store_true')
    parser.add_argument('--anchor-period',type=int,default=0)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    report=verify(args.seconds,args.workers,args.loopback,args.anchor_period)
    print(json.dumps(report,indent=2),flush=True)
    with args.report.open('x',encoding='utf-8') as file:
        json.dump(report,file,indent=2)
    assert report['result']==0
    # Capture, DSP and render are independent. Processing time above one block
    # is a diagnostic; delivery failures are the actual native audio deadlines.
    for key in ('discontinuities','timestamp_errors','active_underruns','overruns','input_overruns','render_starvations'):
        assert report[key]==0,(key,report[key])
    assert min(report['channel_rms'].values())>.005
    assert report['captured_frames']>=RATE*(args.seconds-1)
    assert report['worker_exit_codes']==[0]*args.workers
    assert report['producer_underflows']==0,'Test producer underruns invalidate the uninterrupted-source test'
