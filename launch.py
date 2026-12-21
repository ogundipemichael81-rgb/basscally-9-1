"""Start the installed native headphone monitor and retain a stereo fallback."""
import runpy
from pathlib import Path
from native_format import apply

try:
    apply()
except Exception as error:
    Path(__file__).with_name('Format_Startup_Error.txt').write_text(str(error),encoding='utf-8')

runpy.run_path(str(Path(__file__).with_name('app.py')),run_name='__main__')
