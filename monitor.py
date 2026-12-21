"""Real-time Basscally headphone processor. The Windows endpoint transport is WASAPI."""
from pathlib import Path
import argparse
import sys

import numpy as np
from scipy.signal import firwin, firwin2, minimum_phase, fftconvolve
from scipy.ndimage import gaussian_filter1d, maximum_filter1d
from scipy.fft import rfft, irfft, next_fast_len

from hrtf import load_hrtf_from_sofa, find_nearest_hrir, resample_audio

RATE = 48000
STREAM_BLOCK = 480
STREAM_LATENCY = 'low'
CHANNELS = ('L', 'R', 'C', 'LFE', 'Lw', 'Rw', 'Ls', 'Rs', 'Lrs', 'Rrs')
# WAVEFORMATEXTENSIBLE 0x6ff order, independent of Basscally's file order.
WINDOWS_91 = ('L','R','C','LFE','Lrs','Rrs','Lw','Rw','Ls','Rs')
SOFA = Path(__file__).with_name('assets')/'mit_kemar_normal_pinna.sofa'
ARRIVAL = 32
# Native headphone directions. Front anchors retain their ear-level image;
# the wides, sides and rears gradually rise to the preferred rear +30° field.
NATIVE_DIRECTIONS = {
    'L':(-30,0), 'R':(30,0), 'C':(0,0),
    'Lw':(-60,10), 'Rw':(60,10),
    'Ls':(-100,20), 'Rs':(100,20),
    'Lrs':(-150,30), 'Rrs':(150,30),
}
# Short, low-level lateral paths. Each source keeps its own direct HRIR and
# the reflections stay on its side of the virtual room.
NATIVE_REFLECTIONS = {
    'C':(('Lw',14,-23),('Rw',17,-23)),
    'L':(('Lw',12,-20),('Ls',22,-26)),
    'R':(('Rw',13,-20),('Rs',23,-26)),
    'Lw':(('Ls',13,-17),('Lrs',23,-23)),
    'Rw':(('Rs',14,-17),('Rrs',24,-23)),
    'Ls':(('Lrs',14,-16),('Lw',23,-23)),
    'Rs':(('Rrs',15,-16),('Rw',24,-23)),
    'Lrs':(('Ls',15,-15),('Lw',25,-22)),
    'Rrs':(('Rs',16,-15),('Rw',26,-22)),
}


def aligned_pair(h):
    peak=int(np.argmax(np.max(np.abs(h),axis=1)))
    shift=ARRIVAL-peak
    result=np.zeros_like(h)
    if shift>=0:
        result[shift:]=h[:len(h)-shift]
    else:
        result[:shift]=h[-shift:]
    return result


def common_tonal_correction(filters):
    """Smooth common HRTF magnitude correction, identical for every ear."""
    size=8192
    freq=np.fft.rfftfreq(size,1/RATE)
    response=np.stack([np.mean(abs(np.fft.rfft(h,n=size,axis=0))**2,axis=1)
                       for h in filters.values()])
    log_grid=np.geomspace(45,22000,512)
    average=10*np.log10(np.maximum(response.mean(axis=0),1e-10))
    smooth=gaussian_filter1d(np.interp(log_grid,freq,average),12)
    # Low frequencies have their own complementary, coherent path.
    correction=np.clip(-smooth,-12.5,10.)
    correction*=np.clip((log_grid-90)/160,0,1)
    gain=np.interp(freq,log_grid,correction)
    linear=firwin2(769,freq/(RATE/2),10**(gain/20),window='hann')
    return minimum_phase(linear,half=False),gain


def native_filters(hrtf,eq,scale):
    direct={}
    for name,(azimuth,elevation) in NATIVE_DIRECTIONS.items():
        raw=find_nearest_hrir(hrtf,-azimuth,elevation)
        pair=resample_audio(raw.T,int(hrtf['sr']),RATE)/scale
        direct[name]=aligned_pair(np.column_stack([fftconvolve(pair[:,ear],eq)
                                                  for ear in range(2)]))

    # A centered signal in L/R produced a broad 4 kHz emphasis and a 1.4 kHz
    # depression. A modest common front-pair correction retains the binaural
    # differences while reducing that tonal imbalance.
    frequency=np.linspace(0,RATE/2,1025)
    safe_frequency=np.maximum(frequency,20)
    correction=(1.1*np.exp(-.5*(np.log2(safe_frequency/1400)/.55)**2)
                -2.0*np.exp(-.5*(np.log2(safe_frequency/4000)/.48)**2))
    front_eq=minimum_phase(firwin2(257,frequency/(RATE/2),10**(correction/20)),half=False)
    for name in ('L','R'):
        direct[name]=np.column_stack([fftconvolve(direct[name][:,ear],front_eq) for ear in range(2)])

    frequencies=np.fft.rfftfreq(8192,1/RATE)
    audible=(frequencies>=250)&(frequencies<=6500)
    def level(pair):
        response=abs(np.fft.rfft(pair,n=8192,axis=0))**2
        return np.sqrt(np.mean(response[audible]/frequencies[audible,None]))
    reference=level(direct['C'])
    for name,pair in direct.items():
        # Limit directional calibration to 1.5 dB so binaural cues survive.
        direct[name]=pair*np.clip(reference/max(level(pair),1e-12),10**(-1.5/20),10**(1.5/20))

    # Minimum-phase band limitation keeps early room cues out of the sub and
    # avoids sending hiss and extreme treble into reflected paths.
    wet_filter=minimum_phase(firwin(257,[280,5200],fs=RATE,pass_zero=False),half=False)
    result={}
    for name,pair in direct.items():
        taps=NATIVE_REFLECTIONS[name]
        size=max(len(pair),max(round(ms*RATE/1000)+len(direct[direction])+len(wet_filter)-1
                              for direction,ms,_ in taps))
        combined=np.zeros((size,2))
        combined[:len(pair)]=pair
        for direction,ms,db in taps:
            wet=np.column_stack([fftconvolve(direct[direction][:,ear],wet_filter)
                                 for ear in range(2)])
            start=round(ms*RATE/1000)
            combined[start:start+len(wet)]+=wet*10**(db/20)
        result['Native_'+name]=combined
    return result


class BassSplit:
    def __init__(self):
        self.fir=firwin(769,175,fs=RATE,window='hann')
        # Match the LFE and main-channel group delay so their sub-bass sums coherently.
        # The 145 Hz windowed cutoff gives approximately -3 dB at 120 Hz.
        self.lfe_fir=firwin(len(self.fir),145,fs=RATE,window='hann')
        self.delay=(len(self.fir)-1)//2
        self.history=np.zeros((len(self.fir)-1,10))
        self.buffer=np.zeros((self.delay,10))
        self.spectra={}

    def process(self,x):
        count=x.shape[1]
        overlap=len(self.fir)-1
        samples=np.concatenate((self.history[:,:count],x),axis=0)
        self.history[:,:count]=samples[-overlap:]
        size=next_fast_len(len(samples),real=True)
        if size not in self.spectra:
            self.spectra[size]=np.repeat(rfft(self.fir,n=size)[:,None],10,axis=1)
            self.spectra[size][:,3]=rfft(self.lfe_fir,n=size)
        low=irfft(rfft(samples,n=size,axis=0)*self.spectra[size][:,:count],n=size,
                  axis=0)[overlap:overlap+len(x)]
        joined=np.concatenate((self.buffer[:,:count],x),axis=0)
        self.buffer[:,:count]=joined[-self.delay:]
        delayed=joined[:len(x)]
        return delayed,low,delayed-low


class PeakGuard:
    def __init__(self, ceiling_db=-2.):
        self.ceiling = 10**(ceiling_db/20)
        self.lookahead = round(.003*RATE)
        self.delay = np.zeros((self.lookahead,2))
        self.attack_history = np.zeros(self.lookahead)
        self.reduction = 0.
        self.maximum_reduction = 0.

    def process(self, audio):
        joined = np.concatenate((self.delay,audio),axis=0)
        self.delay = joined[-self.lookahead:].copy()
        peak = np.max(abs(joined),axis=1)
        future = maximum_filter1d(peak,self.lookahead+1,origin=-(self.lookahead//2),
                                  mode='constant',cval=0.)[:len(audio)]
        required = np.maximum(0.,20*np.log10(np.maximum(future,1e-12)/self.ceiling))
        # A ramp over the lookahead eliminates instantaneous gain jumps. Each
        # window in this average contains the output sample it protects.
        attack=np.concatenate((self.attack_history,required))
        self.attack_history=attack[-self.lookahead:].copy()
        integral=np.concatenate(([0.],np.cumsum(attack)))
        width=self.lookahead+1
        required=(integral[width:]-integral[:-width])/width
        release = np.exp(np.arange(1,len(audio)+1)/(.075*RATE))
        control = np.maximum.accumulate(np.maximum(required*release,self.reduction))/release
        self.reduction = float(control[-1]) if control[-1]>1e-9 else 0.
        self.maximum_reduction=max(self.maximum_reduction,float(np.max(control)))
        return joined[:len(audio)]*10**(-control[:,None]/20)


class Headphones:
    def __init__(self, mode='surround', intensity=.65, gain_db=0., bass_db=1.5):
        if not 0 <= intensity <= 1 or not -20 <= gain_db <= 6:
            raise ValueError('Intensity 0–1; gain -20 to +6 dB')
        self.mode, self.intensity = mode, intensity
        self.gain = 10**(gain_db/20)
        self.bass_gain = 10**(bass_db/20)
        self.filters = {}
        self.split=BassSplit()
        hrtf = load_hrtf_from_sofa(str(SOFA))
        positions = {name: (azimuth,0) for name,(azimuth,_) in NATIVE_DIRECTIONS.items()}
        positions['RearHigh'] = (180,30)
        for name,(az,el) in positions.items():
            h = resample_audio(find_nearest_hrir(hrtf,-az,el).T,int(hrtf['sr']),RATE)
            self.filters[name] = h
        # A single normalization preserves the relative ear and direction gains.
        scale = np.sqrt(np.sum(self.filters['C']**2)/2)
        self.filters = {name:h/scale for name,h in self.filters.items()}
        eq,self.tonal_correction_db=common_tonal_correction(self.filters)
        self.filters={name:aligned_pair(np.column_stack([fftconvolve(h[:,ear],eq)
                         for ear in range(2)])) for name,h in self.filters.items()}
        self.filters.update(native_filters(hrtf,eq,scale))
        impulse=np.zeros((ARRIVAL+1,2))
        impulse[ARRIVAL]=1.
        self.filters['BassAnchor']=impulse
        self.names=tuple(name for name in self.filters if name.startswith('Native_')
                         or name in ('RearHigh','Lrs','Rrs','BassAnchor'))
        self.filter_size=max(len(h) for h in self.filters.values())
        self.history=np.zeros((self.filter_size-1,len(self.names)),dtype=np.float32)
        self.impulses=np.stack([np.pad(self.filters[name],((0,self.filter_size-len(self.filters[name])),(0,0)))
                                for name in self.names],axis=1).astype(np.float32)
        self.spectra={}
        self.guard = PeakGuard()
        self.ceiling = self.guard.ceiling
        self.native_hold = 0
        self.native_mix = float(mode=='native')
        self.native_active = False
        self.native_detected = False
        self.control_state=np.array((mode=='rear-high',mode=='bypass',intensity,self.gain,self.bass_gain),dtype=float)
        self.bypass_delay=np.zeros((self.split.delay+ARRIVAL+self.guard.lookahead,3))
        self.fold_buffer=np.zeros((ARRIVAL,2))
        self.surround_delays=(round(.010*RATE),round(.014*RATE),
                             round(.016*RATE),round(.019*RATE))
        self.surround_history=np.zeros(max(self.surround_delays))

    def configure(self, mode, intensity, gain_db, bass_db):
        """Apply the UI's settings snapshot on the audio thread."""
        self.mode=mode
        self.intensity=intensity
        self.gain=10**(gain_db/20)
        self.bass_gain=10**(bass_db/20)

    def prepare(self, frames, channels):
        """Warm the FFTs and filter paths before starting the WASAPI callback."""
        self.process(np.zeros((frames,channels)))

    def control_curves(self, frames):
        targets=np.array((self.mode=='rear-high',self.mode=='bypass',self.intensity,
                          self.gain,self.bass_gain),dtype=float)
        alpha=np.exp(-np.arange(1,frames+1)/(.025*RATE))[:,None]
        values=targets+(self.control_state-targets)*alpha
        self.control_state=values[-1].copy()
        return values.T

    def render(self, signals):
        silence=np.zeros(len(next(iter(signals.values()))))
        block=np.column_stack([signals.get(name,silence) for name in self.names]).astype(np.float32)
        joined=np.concatenate((self.history,block),axis=0)
        self.history=joined[-(self.filter_size-1):].copy()
        # Overlap-save discards the first filter_size-1 circular samples.
        size=next_fast_len(len(joined),real=True)
        if size not in self.spectra:
            self.spectra[size]=rfft(self.impulses,n=size,axis=0)
        spectrum=rfft(joined,n=size,axis=0)
        ears=np.einsum('fc,fce->fe',spectrum,self.spectra[size],optimize=False)
        return irfft(ears,n=size,axis=0)[self.filter_size-1:self.filter_size-1+len(block)]

    def virtual_bed(self,stereo,mid,side):
        """Build a modest rear/side field from existing stereo information."""
        joined=np.concatenate((self.surround_history,mid))
        offset=len(self.surround_history)
        reflected=[joined[offset-t:offset-t+len(mid)] for t in self.surround_delays]
        self.surround_history=joined[-offset:].copy()
        return {
            'Native_L':.68*stereo[:,0], 'Native_R':.68*stereo[:,1],
            'Native_C':.22*mid,
            'Native_Lw':.19*side+.055*mid, 'Native_Rw':-.19*side+.055*mid,
            'Native_Ls':.14*side+.075*reflected[0],
            'Native_Rs':-.14*side+.075*reflected[1],
            'Native_Lrs':.10*side+.085*reflected[2],
            'Native_Rrs':-.10*side+.085*reflected[3],
        }

    def process(self, x):
        x = np.asarray(x,dtype=np.float64)
        if x.ndim != 2 or x.shape[1] not in (2,10) or not np.isfinite(x).all():
            raise ValueError('Finite stereo or Windows 9.1 input required')
        if not len(x):
            return np.empty((0,2))
        rear,bypass,intensity,gain,bass_gain=self.control_curves(len(x))
        if x.shape[1] == 10:
            # Preserve all native signals. Stereo applications usually occupy
            # only FL/FR in the shared 10-channel endpoint.
            # Ignore the 16-bit transport's quiet quantization/dither floor.
            if np.max(np.sqrt(np.mean(x[:,2:]**2,axis=0)))>1e-4:
                self.native_hold=2*RATE
            else:
                self.native_hold=max(0,self.native_hold-len(x))
            self.native_detected=self.native_hold>0
            self.native_active=self.native_detected or self.mode=='native'
            target=float(self.native_active)
            curve=target+(self.native_mix-target)*np.exp(-np.arange(1,len(x)+1)/(.035*RATE))
            self.native_mix=float(curve[-1])
        else:
            curve=np.zeros(len(x))
            self.native_active=False
            self.native_detected=False
        delayed,low,high=self.split.process(x)
        stereo=high[:,:2]
        mid = stereo.mean(axis=1)
        side = (stereo[:,0]-stereo[:,1])*.5
        coherent_low=low[:,:2].mean(axis=1)
        fold=delayed[:,:2].copy()
        # Maintain every delay and convolution history across mode changes.
        signals={name:signal*(1-rear) for name,signal in self.virtual_bed(stereo,mid,side).items()}
        signals.update({'RearHigh':mid*rear,'Lrs':.24*side*rear,'Rrs':-.24*side*rear})
        if x.shape[1]==10:
            signals={name:signal*(1-curve) for name,signal in signals.items()}
            for index,name in enumerate(WINDOWS_91):
                if name!='LFE':
                    # The 9.1 bed can carry coherent signals in multiple
                    # speakers. Leave summation headroom in the HRTF band.
                    native_name='Native_'+name
                    weight=curve if index<2 else 1.
                    signals[native_name]=signals.get(native_name,0)+.78*high[:,index]*weight
            lfe=low[:,3]
            # All nine full-range channels retain a coherent low-frequency contribution.
            coherent_low+=.707*low[:,2]+.5*np.sum(low[:,4:],axis=1)+lfe
            fold += .707*delayed[:,2,None]
            fold[:,0] += .5*(delayed[:,4]+delayed[:,6]+delayed[:,8])
            fold[:,1] += .5*(delayed[:,5]+delayed[:,7]+delayed[:,9])
            fold += lfe[:,None]
        signals['BassAnchor']=coherent_low*bass_gain
        wet=self.render(signals)
        joined=np.concatenate((self.fold_buffer,fold),axis=0)
        self.fold_buffer=joined[-ARRIVAL:].copy()
        # Modest broadband match measured after tonal correction, for stereo
        # virtualization only. Native signals keep their discrete balance.
        trim_db=(-.35+2.55*rear)*(1-curve)*intensity/.85-.45*curve
        spatial_amount=(1-curve)*intensity+curve
        dry=joined[:len(fold)]
        output=((1-spatial_amount[:,None])*dry+spatial_amount[:,None]*wet)*gain[:,None]
        output*=10**(trim_db[:,None]/20)
        output=output*(1-bypass[:,None])+dry*bypass[:,None]
        guarded=self.guard.process(output)
        # Stereo bypass retains unity gain and shares the spatial path's delay.
        transparent=bypass*(1-curve)
        bypass_samples=np.column_stack((x[:,:2],transparent))
        delayed_bypass=np.concatenate((self.bypass_delay,bypass_samples),axis=0)
        self.bypass_delay=delayed_bypass[-len(self.bypass_delay):].copy()
        raw=delayed_bypass[:len(x)]
        return guarded*(1-raw[:,2,None])+raw[:,:2]*raw[:,2,None]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list',action='store_true')
    parser.add_argument('--input',type=int)
    parser.add_argument('--output',type=int)
    parser.add_argument('--mode',choices=('surround','native','rear-high','bypass'),default='surround')
    parser.add_argument('--intensity',type=float,default=.65)
    parser.add_argument('--gain-db',type=float,default=0.)
    args=parser.parse_args()
    import sounddevice as sd
    if args.list:
        print(sd.query_devices())
        return
    if args.input is None or args.output is None:
        parser.error('Specify the virtual cable recording endpoint and physical headphone output.')
    src,dst = sd.query_devices(args.input),sd.query_devices(args.output)
    if src['hostapi']!=dst['hostapi'] or 'WASAPI' not in sd.query_hostapis(src['hostapi'])['name']:
        parser.error('Select both devices from WASAPI.')
    if 'cable output' not in src['name'].lower() or 'cable' in dst['name'].lower():
        parser.error('Input must be CABLE Output and output must be physical headphones.')
    dsp=Headphones(args.mode,args.intensity,args.gain_db)
    channel_count=10 if src['max_input_channels']>=10 else 2
    def callback(indata,outdata,frames,time,status):
        if status:
            print(status, file=sys.stderr, flush=True)
        try:
            outdata[:] = dsp.process(indata)
        except Exception:
            outdata.fill(0)
            raise
    dsp.prepare(STREAM_BLOCK,channel_count)
    with sd.Stream(device=(args.input,args.output),samplerate=RATE,channels=(channel_count,2),
                   dtype='float32',blocksize=STREAM_BLOCK,latency=STREAM_LATENCY,callback=callback):
        print(f'Processing {src["name"]} → {dst["name"]}; Ctrl+C stops.',flush=True)
        try:
            while True:
                sd.sleep(250)
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
