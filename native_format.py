"""Configure the signed VB-CABLE endpoint for native Windows 9.1 PCM.

Windows mask 0x6ff contains ten horizontal speakers including the LFE.
The original endpoint formats are saved before the first configuration.
"""
import argparse
import json
import struct
from pathlib import Path
import ctypes as c

from windows_route import P, CABLE_91_ID, CAPTURE_ID, create, invoke, release, guid
from runtime_paths import state_path

IDS=(CABLE_91_ID,CAPTURE_ID)
BACKUP=state_path('Original_Endpoint_Formats.json')
FORMAT=struct.pack('<HHIIHHHHI',0xfffe,10,48000,1440000,30,24,22,24,0x6ff)+bytes(
    guid('00000001-0000-0010-8000-00AA00389B71'))


def get_format(policy,endpoint):
    address=P()
    invoke(policy,4,[c.c_wchar_p,c.c_int,P],endpoint,0,c.byref(address))
    try:
        header=c.string_at(address,18)
        return c.string_at(address,18+struct.unpack('<H',header[-2:])[0])
    finally:
        c.windll.ole32.CoTaskMemFree(address)


def set_format(policy,endpoint,fmt):
    buffer=c.create_string_buffer(fmt)
    invoke(policy,6,[c.c_wchar_p,P,P],endpoint,c.byref(buffer),c.byref(buffer))
    if get_format(policy,endpoint)!=fmt:
        raise RuntimeError(f'Endpoint did not retain the requested format: {endpoint}')


def apply(restore=False):
    if not all(IDS):
        raise RuntimeError('The 16-channel VB-CABLE render and capture endpoints were not found. Install VB-CABLE Pack46 or newer.')
    if restore and not BACKUP.exists():
        raise FileNotFoundError('No saved endpoint formats to restore')
    c.windll.ole32.CoInitialize(None)
    policy=create('870AF99C-171D-4F9E-AF0D-E63DF40C2BC9','F8679F50-850A-41CF-9C72-430F290290C8')
    try:
        before={id:get_format(policy,id) for id in IDS}
        saved=json.loads(BACKUP.read_text()) if BACKUP.exists() else {}
        if restore:
            if not all(id in saved for id in IDS):
                raise RuntimeError('Saved endpoint formats are unavailable for the current installation')
            desired={id:bytes.fromhex(saved[id]) for id in IDS}
        else:
            for id,value in before.items():
                saved.setdefault(id,value.hex())
            temporary=BACKUP.with_suffix('.tmp')
            temporary.write_text(json.dumps(saved,indent=2),encoding='utf-8')
            temporary.replace(BACKUP)
            desired=dict.fromkeys(IDS,FORMAT)
        try:
            for endpoint,fmt in desired.items():
                if before[endpoint]!=fmt:
                    set_format(policy,endpoint,fmt)
        except Exception:
            for endpoint,fmt in before.items():
                if get_format(policy,endpoint)!=fmt:
                    set_format(policy,endpoint,fmt)
            raise
    finally:
        release(policy)
        c.windll.ole32.CoUninitialize()


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--restore',action='store_true')
    apply(parser.parse_args().restore)
    print('Endpoint formats verified')
