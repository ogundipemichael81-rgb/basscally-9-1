"""Windows endpoint selection and restoration using Core Audio."""
import ctypes as c
import uuid
from ctypes import wintypes

P = c.c_void_p
ROLE_COUNT = 3

class PropertyKey(c.Structure):
    _fields_=[('fmtid',c.c_ubyte*16),('pid',c.c_uint32)]


class StringProperty(c.Structure):
    # PROPVARIANT has space for a two-pointer value on a 64-bit process.
    _fields_=[('vt',c.c_ushort),('reserved',c.c_ushort*3),('value',P),('padding',P)]


def guid(s):
    return (c.c_ubyte*16).from_buffer_copy(uuid.UUID(s).bytes_le)


def check(status):
    if status < 0:
        raise OSError(f'Windows audio error 0x{status & 0xffffffff:08X}')


def invoke(pointer, slot, types, *args):
    table = c.cast(pointer,c.POINTER(c.POINTER(P))).contents
    check(c.WINFUNCTYPE(c.c_long,P,*types)(table[slot])(pointer,*args))


def create(clsid,iid):
    pointer=P()
    check(c.windll.ole32.CoCreateInstance(guid(clsid),None,1,guid(iid),c.byref(pointer)))
    return pointer


def release(pointer):
    if pointer:
        table=c.cast(pointer,c.POINTER(c.POINTER(P))).contents
        c.WINFUNCTYPE(c.c_ulong,P)(table[2])(pointer)


def defaults():
    c.windll.ole32.CoInitialize(None)
    enumerator=create('BCDE0395-E52F-467C-8E3D-C4579291692E','A95664D2-9614-4F35-A746-DE8DB63617E6')
    result=[]
    try:
        for role in range(ROLE_COUNT):
            device=P()
            address=P()
            try:
                invoke(enumerator,4,[c.c_int,c.c_int,P],0,role,c.byref(device))
                invoke(device,5,[P],c.byref(address))
                result.append(c.wstring_at(address))
            finally:
                if address:
                    c.windll.ole32.CoTaskMemFree(address)
                release(device)
        return result
    finally:
        release(enumerator)
        c.windll.ole32.CoUninitialize()


def endpoints(direction):
    """Return active endpoint IDs and friendly names using IMMDevice properties."""
    c.windll.ole32.CoInitialize(None)
    enumerator=P()
    collection=P()
    result=[]
    try:
        enumerator=create('BCDE0395-E52F-467C-8E3D-C4579291692E','A95664D2-9614-4F35-A746-DE8DB63617E6')
        invoke(enumerator,3,[c.c_int,c.c_ulong,P],direction,1,c.byref(collection))
        count=c.c_uint()
        invoke(collection,3,[P],c.byref(count))
        key=PropertyKey(guid('A45C254E-DF1C-4EFD-8020-67D146A850E0'),14)
        for i in range(count.value):
            device=P()
            address=P()
            store=P()
            value=StringProperty()
            try:
                invoke(collection,4,[c.c_uint,P],i,c.byref(device))
                invoke(device,5,[P],c.byref(address))
                invoke(device,4,[c.c_ulong,P],0,c.byref(store))
                invoke(store,5,[P,P],c.byref(key),c.byref(value))
                if value.vt==31 and value.value:
                    result.append((c.wstring_at(address),c.wstring_at(value.value)))
            finally:
                c.windll.ole32.PropVariantClear(c.byref(value))
                if address:
                    c.windll.ole32.CoTaskMemFree(address)
                release(store)
                release(device)
        return result
    finally:
        release(collection)
        release(enumerator)
        c.windll.ole32.CoUninitialize()


def named_endpoint(devices,prefix):
    matches=[identifier for identifier,name in devices if name.lower().startswith(prefix)]
    return matches[0] if len(matches)==1 else None


def physical_endpoint(name):
    matches=[identifier for identifier,friendly_name in endpoints(0)
             if friendly_name.casefold()==name.casefold() and identifier.lower() not in CABLE_IDS]
    return matches[0] if len(matches)==1 else None


def physical_name():
    return next((name for identifier,name in endpoints(0) if identifier==PHYSICAL_ID),None)


def discover():
    outputs=endpoints(0)
    inputs=endpoints(1)
    cable_stereo=named_endpoint(outputs,'cable input (')
    cable_native=named_endpoint(outputs,'cable in 16ch')
    capture=named_endpoint(inputs,'cable output')
    cable_ids={identifier.lower() for identifier in (cable_stereo,cable_native) if identifier}
    physical=[identifier for identifier,name in outputs if identifier.lower() not in cable_ids
              and 'vb-audio' not in name.lower()]
    try:
        preferred=next((identifier for identifier in defaults() if identifier in physical),None)
    except OSError:
        preferred=None
    return cable_stereo,cable_native,capture,cable_ids,preferred or next(iter(physical),None)


CABLE_ID,CABLE_91_ID,CAPTURE_ID,CABLE_IDS,PHYSICAL_ID=discover()


def set_defaults(ids):
    """Use Windows' policy client, checking the resulting role IDs."""
    if len(ids)!=ROLE_COUNT or not all(ids):
        raise ValueError('Three valid Windows playback endpoint IDs are required')
    c.windll.ole32.CoInitialize(None)
    policy=create('870AF99C-171D-4F9E-AF0D-E63DF40C2BC9','F8679F50-850A-41CF-9C72-430F290290C8')
    try:
        for role,endpoint in enumerate(ids):
            invoke(policy,13,[c.c_wchar_p,c.c_int],endpoint,role)
    finally:
        release(policy)
        c.windll.ole32.CoUninitialize()
    if defaults()!=list(ids):
        raise RuntimeError('Windows did not apply the requested output device')


if __name__=='__main__':
    print(defaults())
