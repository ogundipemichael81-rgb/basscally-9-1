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

IDS=(CABLE_91_ID,CAPTURE_ID)
BACKUP=Path(__file__).with_name('Original_Endpoint_Formats.json')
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
        if not BACKUP.exists():
            BACKUP.write_text(json.dumps({id:b.hex() for id,b in before.items()},indent=2))
        desired=({id:bytes.fromhex(value) for id,value in json.loads(BACKUP.read_text()).items()}
                 if restore else dict.fromkeys(IDS,FORMAT))
        if set(desired)!=set(IDS):
            raise RuntimeError('Saved endpoint formats belong to a different installation')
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
