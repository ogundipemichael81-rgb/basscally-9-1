"""Read-only FFmpeg EBU R128 analysis."""
import json,re,shutil,subprocess,os
from pathlib import Path
import numpy as np
SR=48000

def ffmpeg_path():
    explicit=os.environ.get('BASSCALLY_FFMPEG')
    path=explicit or shutil.which('ffmpeg')
    if not path or not Path(path).is_file():raise FileNotFoundError('Install FFmpeg or set BASSCALLY_FFMPEG to its executable')
    return str(path)

def measure(x):
    if x.ndim!=2 or x.shape[1]!=2 or len(x)<SR//2 or not np.isfinite(x).all():raise ValueError('Finite stereo audio at 48 kHz, at least 0.5 seconds, required')
    command=[ffmpeg_path(),'-hide_banner','-nostdin','-f','f64le','-ar',str(SR),'-ac','2','-i','pipe:0',
      '-af','loudnorm=I=-23:TP=-1:LRA=7:print_format=json','-f','null','-']
    p=subprocess.run(command,input=np.asarray(x,dtype='<f8').tobytes(),capture_output=True,check=True)
    match=re.search(rb'\{\s*"input_i".*?\}',p.stderr,re.S)
    if match is None:raise RuntimeError('FFmpeg loudness measurement unavailable')
    m=json.loads(match.group());return {k:float(m[k]) for k in ('input_i','input_tp','input_lra')}
