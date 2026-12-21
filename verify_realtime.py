"""Exercise the ten-channel WASAPI route, DSP controls and sustained callback load."""
import argparse
import json
import time
from pathlib import Path
from multiprocessing import get_context

import numpy as np
from scipy.fft import rfft

from monitor import Headphones, RATE, ARRIVAL, STREAM_BLOCK, STREAM_LATENCY, WINDOWS_91
from windows_route import physical_name
import sounddevice as sd


def spectral_workload(stop_load):
    data=np.random.default_rng(91).standard_normal((16384,8))
    while not stop_load.is_set():
        rfft(data,axis=0)


def run(seconds, block, latency_profile, worker_count):
    devices=sd.query_devices()

    def find(name,direction,channels):
        return next(i for i,d in enumerate(devices) if name.lower() in d['name'].lower()
                    and sd.query_hostapis(d['hostapi'])['name']=='Windows WASAPI'
                    and d['max_'+direction+'_channels']>=channels)

    source=find('Cable Output','input',10)
    destination=find(physical_name(),'output',2)
    cable=find('Cable In 16ch','output',10)
    dsp=Headphones('surround',.85,0.,1.5)
    dsp.prepare(block or RATE//100,10)
    timings=[]
    callback_sizes=[]
    flags=[]
    frames=0
    native_frames=0
    stereo_frames=0
    switches=0
    last_mode='surround'
    peak=0.
    native_power=np.zeros(10)
    native_samples=0
    context=get_context('spawn')
    stop_load=context.Event()

    def callback(indata,outdata,n,callback_time,status):
        nonlocal frames,native_frames,stereo_frames,peak,switches,last_mode,native_samples
        started=time.perf_counter()
        if status:
            flags.append(str(status))
        elapsed=frames/RATE
        if elapsed<seconds*.5:
            mode='surround'
            amount=.85
            gain=0.
            bass=1.5
        else:
            step=int(elapsed*2)
            mode=('native','rear-high','surround','bypass')[step%4]
            amount=(.6,.85,1.,.85)[step%4]
            gain=(1.5,0.,2.5,0.)[step%4]
            bass=(2.,1.5,3.,0.)[step%4]
        if mode!=last_mode:
            switches+=1
            last_mode=mode
        dsp.configure(mode,amount,gain,bass)
        result=dsp.process(indata)
        peak=max(peak,float(np.max(abs(result))))
        if np.max(abs(indata))>1e-5:
            if dsp.native_detected:
                native_frames+=n
            else:
                stereo_frames+=n
        if seconds*.29<elapsed<seconds*.48:
            native_power[:] += np.sum(indata.astype('float64')**2,axis=0)
            native_samples+=n
        # Exercise the physical output callback without emitting the test tones.
        outdata.fill(0.)
        frames+=n
        timings.append((time.perf_counter()-started)*1000)
        callback_sizes.append(n)

    t=np.arange(RATE//2)/RATE
    frequencies=np.array((220,278,336,54,394,452,510,568,626,684))
    native=(.035*np.sin(2*np.pi*t[:,None]*frequencies)).astype('float32')
    stereo=native.copy()
    stereo[:,2:]=0.
    workers=[]
    try:
        with sd.Stream(device=(source,destination),samplerate=RATE,channels=(10,2),
                       blocksize=block,dtype='float32',latency=latency_profile,callback=callback) as stream:
            latency=stream.latency
            started=time.monotonic()
            with sd.OutputStream(device=cable,samplerate=RATE,channels=10,
                                 dtype='float32',latency='high') as output:
                for index in range(round(seconds*2)):
                    if index==round(seconds):
                        # Separate processes simulate other production applications rather than
                        # adding artificial Python interpreter contention to the audio callback.
                        workers=[context.Process(target=spectral_workload,args=(stop_load,),daemon=True)
                                 for _ in range(worker_count)]
                        for worker in workers:
                            worker.start()
                    output.write(stereo if index<seconds*.5 or (index>=seconds and index%8<4)
                                 else native)
            time.sleep(.3)
            elapsed=time.monotonic()-started
    finally:
        stop_load.set()
        for worker in workers:
            worker.join(timeout=5)
            if worker.is_alive():
                worker.terminate()
                worker.join()
    budgets=np.array(callback_sizes)/RATE*1000
    channel_rms=np.sqrt(native_power/max(native_samples,1))
    report={'elapsed_seconds':elapsed,'frames':frames,'block_frames':block,
            'callback_frame_sizes':sorted(set(callback_sizes)),
            'callback_budget_ms':float(np.min(budgets)),'callback_p99_ms':float(np.percentile(timings,99)),
            'callback_p999_ms':float(np.percentile(timings,99.9)),
            'callback_max_ms':max(timings),'deadline_misses':int(np.count_nonzero(np.array(timings)>budgets)),
            'stream_latency_ms':[v*1000 for v in latency],
            'latency_profile':latency_profile,
            'dsp_latency_ms':(dsp.split.delay+ARRIVAL+dsp.guard.lookahead)/RATE*1000,
            'native_signal_frames':native_frames,'stereo_signal_frames':stereo_frames,
            'mode_switches':switches,'stream_flags':flags,'output_peak_before_muting':peak,
            'channel_rms':dict(zip(WINDOWS_91,channel_rms.tolist())),
            'concurrent_spectral_processes':len(workers),
            'spectral_process_exit_codes':[worker.exitcode for worker in workers]}
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds',type=int,default=120)
    parser.add_argument('--block',type=int,default=STREAM_BLOCK)
    parser.add_argument('--latency',choices=('low','high'),default=STREAM_LATENCY)
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    report=run(args.seconds,args.block,args.latency,args.workers)
    print(json.dumps(report,indent=2),flush=True)
    with args.report.open('x',encoding='utf-8') as file:
        json.dump(report,file,indent=2)
    assert not report['stream_flags'],'WASAPI reported stream interruptions'
    assert report['deadline_misses']==0,'DSP callback exceeded the block budget'
    assert report['spectral_process_exit_codes']==[0]*args.workers,'A spectral worker failed'
    assert report['frames']>=RATE*(args.seconds-1)
    assert min(report['channel_rms'].values())>.005,'A native channel is missing'
    assert report['native_signal_frames']>RATE*args.seconds*.2
    assert report['stereo_signal_frames']>RATE*args.seconds*.1
    assert report['output_peak_before_muting']<=10**(-2/20)+1e-9
