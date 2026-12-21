"""Local controls for the Basscally headphone monitor."""
import tkinter as tk
from tkinter import ttk
from threading import Thread
from collections import deque
from time import perf_counter
import queue
import json
import ctypes
import hashlib
import os
import subprocess
import sys
from pathlib import Path

from monitor import Headphones, RATE, ARRIVAL, STREAM_BLOCK, STREAM_LATENCY, WINDOWS_91, np
from scipy.signal import butter,sosfilt
from windows_route import defaults, set_defaults, CABLE_ID, CABLE_91_ID, CABLE_IDS, PHYSICAL_ID, physical_name, physical_endpoint
from native_transport import NativeStream
from runtime_paths import ROOT,state_path
import sounddevice as sd


class Window(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('Basscally 9.1 Headphone Audio')
        self.geometry('640x475')
        self.configure(padx=24,pady=20)
        self.stream = None
        self.native_failed = False
        self.transport = 'idle'
        self.watchdog = None
        self.retry_job = None
        self.recovery_attempts = 0
        self.processor = None
        self.requested_settings = None
        self.save_job = None
        self.callback_times = deque(maxlen=2048)
        self.stream_errors = 0
        self.deadline_misses = 0
        self.callback_max_ms = 0.
        self.callback_io_span_ms = None
        self.test_thread = None
        self.health_path = state_path('Playback_Status.json')
        self.settings_path = state_path('Playback_Settings.json')
        self.messages = queue.SimpleQueue()
        self.restore_ids = None
        self.level = (0.,0.)
        self.level_text = tk.StringVar(value='Input and output idle')
        self.mode = tk.StringVar(value='surround')
        self.intensity = tk.DoubleVar(value=.85)
        self.gain = tk.DoubleVar(value=0.)
        self.bass = tk.DoubleVar(value=1.5)
        try:
            settings=json.loads(self.settings_path.read_text(encoding='utf-8'))
            if settings['mode'] in ('surround','native','rear-high','bypass'):
                self.mode.set(settings['mode'])
            self.intensity.set(float(np.clip(settings['intensity'],0,1)))
            self.gain.set(float(np.clip(settings['gain_db'],-20,6)))
            self.bass.set(float(np.clip(settings.get('bass_db',1.5),-3,4)))
        except (OSError,ValueError,KeyError,TypeError):
            pass
        self.status = tk.StringVar(value='Select the virtual cable and physical headphone device.')
        self.source, self.output = tk.StringVar(), tk.StringVar()
        ttk.Label(self,text='Basscally Headphone Audio',font=('Segoe UI',18,'bold')).pack(anchor='w')
        ttk.Label(self,text='System-wide WASAPI · native 9.1 and stereo headphone spatial audio').pack(anchor='w',pady=(0,14))
        self.controls = []
        for label,var in (('Input — virtual cable',self.source),('Output — headphones',self.output)):
            ttk.Label(self,text=label).pack(anchor='w')
            box=ttk.Combobox(self,textvariable=var,state='readonly',width=76)
            box.pack(fill='x',pady=(0,6))
            self.controls.append(box)
        row=ttk.Frame(self)
        row.pack(fill='x',pady=8)
        for label,value in (('Auto Surround','surround'),('Native 9.1','native'),('Rear +30°','rear-high'),('Bypass','bypass')):
            ttk.Radiobutton(row,text=label,variable=self.mode,value=value,command=self.configure_dsp).pack(side='left',padx=5)
        sliders=ttk.Frame(self)
        sliders.pack(fill='x')
        ttk.Label(sliders,text='Stereo spatial amount').grid(row=0,column=0,sticky='w')
        ttk.Scale(sliders,from_=0,to=1,variable=self.intensity,command=self.configure_dsp).grid(row=0,column=1,sticky='ew')
        ttk.Label(sliders,text='Output gain (dB)').grid(row=1,column=0,sticky='w')
        ttk.Scale(sliders,from_=-20,to=6,variable=self.gain,command=self.configure_dsp).grid(row=1,column=1,sticky='ew')
        ttk.Label(sliders,text='Bass and LFE (dB)').grid(row=2,column=0,sticky='w')
        ttk.Scale(sliders,from_=-3,to=4,variable=self.bass,command=self.configure_dsp).grid(row=2,column=1,sticky='ew')
        sliders.columnconfigure(1,weight=1)
        button=ttk.Frame(self)
        button.pack(anchor='w',pady=8)
        ttk.Button(button,text='Refresh devices',command=self.refresh).pack(side='left')
        ttk.Button(button,text='Start',command=self.start).pack(side='left',padx=8)
        ttk.Button(button,text='Stop',command=self.stop).pack(side='left')
        ttk.Button(button,text='Test 9.1 channels',command=self.test_channels).pack(side='left',padx=8)
        self.audition_channel=tk.StringVar(value='All channels')
        ttk.Combobox(button,textvariable=self.audition_channel,state='readonly',width=13,
                     values=('All channels',*WINDOWS_91)).pack(side='left')
        ttk.Label(self,textvariable=self.status,wraplength=570).pack(anchor='w')
        ttk.Label(self,textvariable=self.level_text).pack(anchor='w',pady=5)
        self.refresh()
        self.after(500,self.poll)
        self.after(500,self.start)
        self.protocol('WM_DELETE_WINDOW',self.close)

    def refresh(self):
        if self.stream:
            return
        previous_output=self.output.get()
        options=[(i,d) for i,d in enumerate(sd.query_devices())
                 if 'WASAPI' in sd.query_hostapis(d['hostapi'])['name']]
        self.inputs={f'{i}: {d["name"]}': i for i,d in options
                     if d['max_input_channels']>=2 and 'cable output' in d['name'].lower()}
        self.outputs={f'{i}: {d["name"]}': i for i,d in options
                      if d['max_output_channels']>=2 and 'cable' not in d['name'].lower()}
        for box,values,var in zip(self.controls,(self.inputs,self.outputs),(self.source,self.output)):
            box['values']=list(values)
            if var.get() not in values:
                var.set(next(iter(values),''))
        preferred=physical_name()
        if preferred:
            physical=next((key for key in self.outputs if key.split(': ',1)[1].casefold()==preferred.casefold()),None)
            if physical and previous_output not in self.outputs:
                self.output.set(physical)
        if not self.inputs:
            self.status.set('Cable Output is unavailable. Complete VB-CABLE installation and restart Windows.')

    def configure_dsp(self,*_):
        mode='native' if self.test_thread and self.test_thread.is_alive() else self.mode.get()
        self.requested_settings=(mode,self.intensity.get(),self.gain.get(),self.bass.get())
        if self.save_job is not None:
            self.after_cancel(self.save_job)
        self.save_job=self.after(300,self.save_settings)

    def save_settings(self):
        self.save_job=None
        try:
            tmp=self.settings_path.with_suffix('.tmp')
            tmp.write_text(json.dumps({'mode':self.mode.get(),
                'intensity':self.intensity.get(),'gain_db':self.gain.get(),
                'bass_db':self.bass.get()},indent=2),encoding='utf-8')
            os.replace(tmp,self.settings_path)
        except OSError as error:
            self.status.set(f'Could not save settings: {error}')

    def start(self,recovering=False):
        if self.retry_job is not None:
            self.after_cancel(self.retry_job)
            self.retry_job=None
        if self.stream:
            return
        if not recovering:
            self.recovery_attempts=0
            self.native_failed=False
        try:
            src,dst=self.inputs[self.source.get()],self.outputs[self.output.get()]
            count=10 if sd.query_devices(src)['max_input_channels']>=10 else 2
            if count==2 and self.mode.get()=='native':
                raise RuntimeError('Windows has not exposed the ten-channel capture endpoint.')
            self.input_count=count
            self.processor=Headphones(self.mode.get(),self.intensity.get(),self.gain.get(),self.bass.get())
            self.requested_settings=(self.mode.get(),self.intensity.get(),self.gain.get(),self.bass.get())
            self.callback_times.clear()
            self.stream_errors=self.deadline_misses=0
            self.callback_max_ms=0.
            self.callback_io_span_ms=None
            self.processor.prepare(STREAM_BLOCK,count)
            output_id=physical_endpoint(sd.query_devices(dst)['name'])
            route_id=CABLE_91_ID if count==10 else CABLE_ID
            if not route_id:
                raise RuntimeError('The required VB-CABLE playback endpoint is unavailable')
            restore_ids=[(output_id or PHYSICAL_ID) if endpoint.lower() in CABLE_IDS else endpoint
                         for endpoint in defaults()]
            if not all(restore_ids):
                raise RuntimeError('A physical playback endpoint is required for safe restoration')
            native_profile=self.native_profile() if count==10 and output_id is not None else None
            native_supported=bool(native_profile)
            if native_supported and not self.native_failed:
                try:
                    native=NativeStream(self.callback,loopback=False,block=STREAM_BLOCK,destination_id=output_id,
                                        capture_period=native_profile.get('capture_period_frames',0),
                                        render_period=native_profile.get('render_period_frames',0))
                    native.start()
                    self.stream=native
                    self.transport='native WASAPI'
                except Exception as error:
                    self.native_failed=True
                    self.messages.put(f'Native transport unavailable; compatibility mode: {error}')
                    self.processor=Headphones(*self.requested_settings)
                    self.processor.prepare(STREAM_BLOCK,count)
            if self.stream is None:
                self.stream=sd.Stream(device=(src,dst),samplerate=RATE,channels=(count,2),
                    dtype='float32',blocksize=STREAM_BLOCK,latency=STREAM_LATENCY,callback=self.callback)
                self.stream.start()
                self.transport='PortAudio WASAPI'
            self.restore_ids=restore_ids
            watchdog=[sys.executable,'--watchdog'] if getattr(sys,'frozen',False) else [sys.executable,str(ROOT/'route_watchdog.py')]
            self.watchdog=subprocess.Popen([*watchdog,str(os.getpid()),*self.restore_ids],
                             creationflags=subprocess.CREATE_NO_WINDOW)
            set_defaults([route_id]*3)
            self.stream_started=perf_counter()
            self.status.set(f'Running · {self.transport} · {count} input channels.')
            self.publish_status(True)
        except Exception as error:
            self.stop(manual=False)
            self.status.set(f'Unable to start: {error}')
            if recovering and not self.stream:
                self.schedule_recovery()

    def native_profile(self):
        try:
            local=state_path('Native_Transport_Profile.json')
            profile_path=local if local.exists() else ROOT/'Release_Native_Profile.json'
            profile=json.loads(profile_path.read_text(encoding='utf-8'))
            if profile['enabled'] and profile['dll_sha256']==hashlib.sha256((ROOT/'native_wasapi.dll').read_bytes()).hexdigest():
                return profile
        except (OSError,ValueError,KeyError,TypeError):
            pass
        return None

    def schedule_recovery(self):
        if self.retry_job is not None or self.recovery_attempts>=3:
            return
        self.recovery_attempts+=1
        self.status.set(f'Windows audio restored. Reconnecting ({self.recovery_attempts}/3)…')
        self.retry_job=self.after(1000*self.recovery_attempts,self.recover)

    def recover(self):
        self.retry_job=None
        try:
            self.refresh()
        except Exception as error:
            self.status.set(f'Device refresh failed: {error}')
            self.schedule_recovery()
            return
        self.start(recovering=True)

    def callback(self,indata,outdata,frames,time,status):
        started=perf_counter()
        if time.inputBufferAdcTime>0 and time.outputBufferDacTime>time.inputBufferAdcTime:
            self.callback_io_span_ms=(time.outputBufferDacTime-time.inputBufferAdcTime)*1000
        if status:
            self.stream_errors+=1
        try:
            self.processor.configure(*self.requested_settings)
            outdata[:]=self.processor.process(indata)
            self.level=(float(np.sqrt(np.mean(indata**2))),float(np.sqrt(np.mean(outdata**2))))
        except Exception as error:
            outdata.fill(0)
            self.messages.put('Processing error: '+str(error))
            raise sd.CallbackAbort
        finally:
            elapsed=(perf_counter()-started)*1000
            self.callback_times.append(elapsed)
            self.callback_max_ms=max(self.callback_max_ms,elapsed)
            self.deadline_misses+=int(elapsed>frames/RATE*1000)

    def test_channels(self):
        if not self.stream or self.input_count!=10:
            self.status.set('Start a ten-channel stream before testing the speaker positions.')
            return
        if self.test_thread and self.test_thread.is_alive():
            return
        self.requested_settings=('native',self.intensity.get(),self.gain.get(),self.bass.get())
        selected=self.audition_channel.get()
        order=('C','L','Lw','Ls','Lrs','Rrs','Rs','Rw','R','LFE') if selected=='All channels' else (selected,)
        self.test_thread=Thread(target=self.play_channel_test,args=(order,),daemon=True)
        self.test_thread.start()

    def play_channel_test(self,order):
        try:
            device=next(i for i,d in enumerate(sd.query_devices())
                if 'cable in 16ch' in d['name'].lower() and d['max_output_channels']>=10
                and 'WASAPI' in sd.query_hostapis(d['hostapi'])['name'])
            rng=np.random.default_rng(91)
            n=round(1.1*RATE)
            edge=round(.025*RATE)
            envelope=np.ones(n)
            envelope[:edge]=np.linspace(0,1,edge)
            envelope[-edge:]=np.linspace(1,0,edge)
            noise=sosfilt(butter(2,[150,7600],fs=RATE,btype='bandpass',output='sos'),
                          rng.standard_normal(n))
            noise=noise*min(.035/max(np.sqrt(np.mean(noise**2)),1e-12),
                            .13/max(np.max(abs(noise)),1e-12))*envelope
            sub=.05*np.sin(2*np.pi*55*np.arange(n)/RATE)*envelope
            with sd.OutputStream(device=device,samplerate=RATE,channels=10,
                                 dtype='float32',latency='high') as output:
                for name in order:
                    if not self.stream:
                        break
                    self.messages.put(f'9.1 channel test: {name}')
                    block=np.zeros((n+RATE//3,10),dtype='float32')
                    block[:n,WINDOWS_91.index(name)]=sub if name=='LFE' else noise
                    output.write(block)
            self.messages.put('9.1 channel test complete.')
        except Exception as error:
            self.messages.put(f'Channel test failed: {error}')

    def poll(self):
        while not self.messages.empty():
            self.status.set(self.messages.get())
        if self.test_thread and not self.test_thread.is_alive():
            self.test_thread=None
            self.configure_dsp()
        active=False
        if self.stream:
            native=isinstance(self.stream,NativeStream)
            try:
                active=self.stream.active
            except (sd.PortAudioError,OSError,RuntimeError):
                active=False
            if native:
                stats=self.stream.stats
                self.stream_errors=(stats.discontinuities+stats.timestamp_errors+stats.active_underruns+
                                    stats.overruns+stats.input_overruns+stats.render_starvations)
                if stats.active_underruns+stats.overruns+stats.input_overruns+stats.render_starvations>=3:
                    active=False
            if not active:
                if native:
                    self.native_failed=True
                self.stop(manual=False)
                if not self.stream:
                    self.status.set('Audio stream stopped unexpectedly. Windows audio restored.')
                    self.schedule_recovery()
            else:
                if perf_counter()-self.stream_started>30:
                    self.recovery_attempts=0
                level=20*np.log10(np.maximum(self.level,1e-7))
                source='Native 9.1 signal' if self.processor.native_detected else 'Stereo source'
                self.level_text.set(f'{source} · {self.transport}\nInput {level[0]:.0f} dBFS RMS    Output {level[1]:.0f} dBFS RMS\n'
                                    f'Stream errors {self.stream_errors} · DSP overruns {self.deadline_misses}')
        self.publish_status(bool(self.stream and active))
        self.after(500,self.poll)

    def publish_status(self,active):
        try:
            native=isinstance(self.stream,NativeStream)
            status={'running':bool(self.stream and active),
                    'pid':os.getpid(),'mode':self.mode.get(),'status':self.status.get(),
                    'input_rms':self.level[0],'output_rms':self.level[1],
                    'input_channels':getattr(self,'input_count',0),
                    'native_signal':bool(self.processor and self.processor.native_detected),
                    'native_rendering':bool(self.processor and self.processor.native_active),
                    'stream_errors':self.stream_errors,'deadline_misses':self.deadline_misses,
                    'callback_max_ms':self.callback_max_ms,
                    'callback_budget_ms':STREAM_BLOCK/RATE*1000,
                    'transport':self.transport,
                    'callback_io_span_ms':self.callback_io_span_ms,
                    'block_frames':STREAM_BLOCK,
                    'dsp_latency_ms':(self.processor.split.delay+ARRIVAL+self.processor.guard.lookahead)/RATE*1000
                                     if self.processor else None,
                    'callback_p99_ms':float(np.percentile(list(self.callback_times),99)) if self.callback_times else 0.,
                    'stream_latency_ms':[1000*v for v in self.stream.latency] if self.stream and not native else None,
                    'native_transport_stats':self.stream.stats.report() if native else None,
                    'limiter_reduction_db':self.processor.guard.reduction if self.processor else 0.,
                    'limiter_peak_reduction_db':self.processor.guard.maximum_reduction if self.processor else 0.}
            tmp=self.health_path.with_suffix(f'.{os.getpid()}.tmp')
            tmp.write_text(json.dumps(status),encoding='utf-8')
            os.replace(tmp,self.health_path)
        except (OSError,sd.PortAudioError,RuntimeError):
            pass

    def stop(self,manual=True):
        if manual:
            self.recovery_attempts=0
            if self.retry_job is not None:
                self.after_cancel(self.retry_job)
                self.retry_job=None
        if self.restore_ids is not None:
            try:
                current=defaults()
                restore=[old if active.lower() in CABLE_IDS else active
                         for active,old in zip(current,self.restore_ids)]
                if restore!=current:
                    set_defaults(restore)
            except Exception as error:
                self.status.set(f'Output restoration failed: {error}')
                return
            self.restore_ids=None
            if self.watchdog is not None:
                if self.watchdog.poll() is None:
                    self.watchdog.terminate()
                self.watchdog=None
        if self.stream:
            try:
                self.stream.close()
            except sd.PortAudioError:
                pass
            except RuntimeError as error:
                self.status.set(str(error))
                return
            self.stream=None
        self.transport='idle'
        self.level=(0.,0.)
        self.level_text.set('Input and output idle')
        self.status.set('Stopped. Windows playback restored.')
        self.publish_status(False)

    def close(self):
        if self.save_job is not None:
            self.after_cancel(self.save_job)
            self.save_settings()
        self.stop()
        self.destroy()


def main(configure_endpoints=False):
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.argtypes=(ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p)
    kernel.CreateMutexW.restype=ctypes.c_void_p
    handle=kernel.CreateMutexW(None,False,'Local\\BasscallyHeadphoneAudio')
    if not handle:
        raise OSError('Unable to acquire the Basscally application lock')
    if ctypes.get_last_error()==183:
        user32=ctypes.windll.user32
        user32.FindWindowW.restype=ctypes.c_void_p
        user32.FindWindowW.argtypes=(ctypes.c_wchar_p,ctypes.c_wchar_p)
        hwnd=user32.FindWindowW(None,'Basscally 9.1 Headphone Audio')
        if hwnd:
            user32.ShowWindow.argtypes=(ctypes.c_void_p,ctypes.c_int)
            user32.SetForegroundWindow.argtypes=(ctypes.c_void_p,)
            user32.ShowWindow(hwnd,9)
            user32.SetForegroundWindow(hwnd)
    else:
        if configure_endpoints:
            try:
                from native_format import apply
                apply()
            except Exception as error:
                state_path('Format_Startup_Error.txt').write_text(str(error),encoding='utf-8')
        Window().mainloop()
    kernel.CloseHandle.argtypes=(ctypes.c_void_p,)
    kernel.CloseHandle(handle)


if __name__=='__main__':
    main()
