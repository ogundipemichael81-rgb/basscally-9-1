"""Emergency recovery when the monitor is closed."""
from windows_route import defaults,set_defaults,CABLE_IDS,PHYSICAL_ID

def restore():
    if not PHYSICAL_ID:
        raise RuntimeError('Select a physical output in Windows sound settings')
    set_defaults([PHYSICAL_ID if endpoint.lower() in CABLE_IDS else endpoint for endpoint in defaults()])
    print('Windows playback restored.')


if __name__=='__main__':
    restore()
