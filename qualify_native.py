"""Qualify a locally built native WASAPI DLL before enabling it for playback."""
import argparse
import hashlib
import json
from datetime import datetime,timezone
from pathlib import Path

from verify_native_bridge import verify
from measure_native_latency import run


def write_json(path,data):
    path.write_text(json.dumps(data,indent=2)+'\n',encoding='utf-8')


def qualify(seconds,workers):
    root=Path(__file__).resolve().parent
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder=root/'qualification'/stamp
    folder.mkdir(parents=True)
    dll=root/'native_wasapi.dll'
    profile_path=root/'Native_Transport_Profile.json'
    digest=hashlib.sha256(dll.read_bytes()).hexdigest()
    profile={'enabled':False,'dll_sha256':digest}
    write_json(profile_path,profile)
    stress=verify(seconds,workers,False)
    write_json(folder/'stress.json',stress)
    faults=('discontinuities','timestamp_errors','active_underruns','overruns','input_overruns',
            'render_starvations','producer_underflows')
    if (stress['result'] or any(stress[k] for k in faults)
        or min(stress['channel_rms'].values())<=.005
        or stress['captured_frames']<48000*(seconds-1)
        or stress['worker_exit_codes']!=[0]*workers):
        raise RuntimeError(f'Native transport did not qualify. See {folder / "stress.json"}')
    baseline=run('portaudio',2.)
    native=run('native-capture',2.)
    write_json(folder/'latency.json',[baseline,native])
    if any(native['bridge_stats'][key] for key in faults if key!='producer_underflows'):
        raise RuntimeError('The latency test reported a native transport fault')
    if any(not (.7<item['source_match'] and .65<item['render_match'] and 0<item['latency_ms']<250)
           for report in (baseline,native) for item in report['measurements']):
        raise RuntimeError('The matched-signal latency measurement was inconclusive')
    if native['median_ms']>=baseline['median_ms']:
        raise RuntimeError(f'The native transport did not reduce measured latency on this device. See {folder / "latency.json"}')
    profile.update({'enabled':True,'backend':'native WASAPI direct virtual capture',
                    'capture_period_frames':stress['capture_period'],'render_period_frames':stress['render_period'],
                    'baseline_measured_ms':baseline['median_ms'],'native_measured_ms':native['median_ms'],
                    'stress_report':str((folder/'stress.json').relative_to(root)),
                    'latency_report':str((folder/'latency.json').relative_to(root)),
                    'processing_budget_overruns':stress.get('processing_budget_overruns',0)})
    temporary=profile_path.with_suffix('.tmp')
    write_json(temporary,profile)
    temporary.replace(profile_path)
    print(f"Native WASAPI qualified: {baseline['median_ms']:.2f} ms → {native['median_ms']:.2f} ms")


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds',type=int,default=90)
    parser.add_argument('--workers',type=int,default=4)
    args=parser.parse_args()
    qualify(args.seconds,args.workers)
