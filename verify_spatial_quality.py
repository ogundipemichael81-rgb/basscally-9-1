"""Measure the headphone monitor without modifying or mastering the reference audio."""
import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter,sosfilt

from monitor import Headphones, NATIVE_DIRECTIONS, RATE, STREAM_BLOCK, WINDOWS_91, resample_audio
from quality_meter import measure


def db(value):
    return float(20*np.log10(max(value,1e-12)))


def render(dsp,x):
    return np.concatenate([dsp.process(x[i:i+STREAM_BLOCK]) for i in range(0,len(x),STREAM_BLOCK)])


def music_metrics(x,mode,intensity,gain,bass):
    dsp=Headphones(mode,intensity,gain,bass)
    if mode=='native':
        x=np.pad(x,((0,0),(0,8)))
    y=render(dsp,x)
    # Simulate the Windows 24-bit endpoint quantization for the playback audit.
    quantized=np.rint(y.astype('float32').astype('float64')*2**23)/2**23
    low=sosfilt(butter(2,[35,100],fs=RATE,btype='bandpass',output='sos'),quantized,axis=0)
    return {**measure(quantized),'peak_dbfs':db(np.max(abs(quantized))),
            'clipped_samples':int(np.count_nonzero(abs(quantized)>=1)),
            'mono_low_band_loss_db':db(np.sqrt(np.mean(low.mean(axis=1)**2))
                                       /max(np.sqrt(np.mean(low**2)),1e-12)),
            'maximum_peak_guard_reduction_db':dsp.guard.maximum_reduction}


def spatial_metrics():
    dsp=Headphones('native',.85,0,1.5)
    t=np.arange(RATE//4)/RATE
    tone=.025*np.sin(2*np.pi*60*t)
    speakers={}
    for index,name in enumerate(WINDOWS_91):
        x=np.zeros((len(t),10))
        x[:,index]=tone
        y=render(dsp,x)
        record={'60hz_gain_db':db(np.sqrt(np.mean(y[-2400:]**2))/(.025/np.sqrt(2)))}
        if name!='LFE':
            h=dsp.filters['Native_'+name]
            early=h[:round(.01*RATE)]
            late=h[round(.01*RATE):]
            record.update({'azimuth_elevation_deg':NATIVE_DIRECTIONS[name],
                           'early_left_right_db':float(10*np.log10(np.sum(early[:,0]**2)/np.sum(early[:,1]**2))),
                           'room_to_direct_db':float(10*np.log10(np.sum(late**2)/np.sum(early**2)))})
        speakers[name]=record
    x=np.zeros((len(t),10))
    x[:,WINDOWS_91.index('LFE')]=.025*np.sin(2*np.pi*500*t)
    y=render(dsp,x)
    speakers['LFE']['500hz_gain_db']=db(np.sqrt(np.mean(y[-2400:]**2))/(.025/np.sqrt(2)))
    # Coherent front-pair response in the measured problem bands of the HRTF.
    left,right=(dsp.filters['Native_'+name] for name in ('L','R'))
    n=max(len(left),len(right))
    pair=(np.pad(left,((0,n-len(left)),(0,0)))+np.pad(right,((0,n-len(right)),(0,0))))
    f=np.fft.rfftfreq(8192,1/RATE)
    power=np.mean(abs(np.fft.rfft(pair*.78*10**(-.45/20),n=8192,axis=0))**2,axis=1)
    bands={}
    for center in (1400,2000,4000):
        band=(f>=center/2**(1/6))&(f<center*2**(1/6))
        bands[str(center)]=float(10*np.log10(np.mean(power[band])))
    return speakers,bands


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference',type=Path)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    x,sr=sf.read(args.reference,always_2d=True)
    x=resample_audio(x,sr,RATE)
    if x.shape[1]!=2:
        raise ValueError('A stereo reference is required')
    settings_path=Path(__file__).with_name('Playback_Settings.json')
    settings=({'mode':'native','intensity':.85,'gain_db':0.,'bass_db':1.5} if not settings_path.exists()
              else json.loads(settings_path.read_text()))
    nominal={}
    for mode in ('bypass','surround','rear-high','native'):
        nominal[mode]=music_metrics(x,mode,.85,0,1.5)
        print(mode,nominal[mode],flush=True)
    selected={}
    for mode in ('rear-high','native'):
        selected[mode]=music_metrics(x,mode,settings['intensity'],settings['gain_db'],settings['bass_db'])
        print('Saved settings',mode,selected[mode],flush=True)
    channels,front_bands=spatial_metrics()
    report={'reference':str(args.reference),'block_frames':STREAM_BLOCK,'nominal_settings':nominal,
            'saved_settings':settings,'saved_settings_metrics':selected,'channel_metrics':channels,
            'front_pair_one_third_octave_gain_db':front_bands}
    with args.report.open('x',encoding='utf-8') as file:
        json.dump(report,file,indent=2)
    assert all(v['clipped_samples']==0 for v in (*nominal.values(),*selected.values()))
    assert abs(nominal['rear-high']['input_i']-nominal['native']['input_i'])<.6
    assert abs(nominal['bypass']['input_i']-nominal['surround']['input_i'])<.6
