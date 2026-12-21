"""Stage the reference-qualified native profile, vendor driver, and license notices."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import shutil
import sys
import zipfile


ROOT=Path(__file__).resolve().parents[1]


def prepare(driver_archive,staging):
    staging.mkdir(parents=True,exist_ok=True)
    driver=staging/'driver'
    driver.mkdir(exist_ok=True)
    with zipfile.ZipFile(driver_archive) as archive:
        for member in archive.infolist():
            destination=(driver/member.filename).resolve()
            if not destination.is_relative_to(driver.resolve()):
                raise ValueError('Unsafe vendor archive path')
        archive.extractall(driver)
    if not (driver/'VBCABLE_Setup_x64.exe').is_file():
        raise FileNotFoundError('The original VB-CABLE Pack46 x64 setup is required')

    profile={'enabled':True,'release_profile':True,'backend':'native WASAPI direct virtual capture',
             'dll_sha256':hashlib.sha256((ROOT/'native_wasapi.dll').read_bytes()).hexdigest(),
             'capture_period_frames':480,'render_period_frames':480,'render_target_frames':720,
             'reference_stress_report':'Native_WASAPI_Stress_v07.json',
             'reference_latency_report':'Native_WASAPI_Latency_Comparison_v07.json'}
    (staging/'Release_Native_Profile.json').write_text(json.dumps(profile,indent=2)+'\n',encoding='utf-8')

    notices=staging/'ThirdPartyLicenses'
    notices.mkdir(exist_ok=True)
    packages=('numpy','scipy','netCDF4','cftime','certifi','sounddevice','soundfile','cffi',
              'pycparser','typing_extensions','pyinstaller','setuptools','packaging')
    inventory=[]
    for name in packages:
        try:
            distribution=metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        inventory.append(f'{name} {distribution.version}')
        destination=notices/name
        destination.mkdir(exist_ok=True)
        for file in distribution.files or ():
            if ('license' in file.name.lower() or file.name.lower().startswith(('copying','notice','copyright'))
                or ('licenses' in file.parts and not file.name.endswith(('.pyc','.dll')))):
                original=Path(distribution.locate_file(file))
                if original.is_file() and original.stat().st_size<5_000_000:
                    filename='__'.join(part for part in file.parts if part not in ('..','.'))
                    shutil.copyfile(original,destination/filename)
    python_license=Path(sys.base_prefix)/'LICENSE.txt'
    if python_license.is_file():
        shutil.copyfile(python_license,notices/'Python-LICENSE.txt')
    for license_file in (Path(sys.base_prefix)/'tcl').glob('*/license.terms'):
        shutil.copyfile(license_file,notices/(license_file.parent.name+'-license.terms'))
    shutil.copyfile(ROOT/'assets'/'NOTICE.md',notices/'MIT-KEMAR-NOTICE.md')
    (notices/'versions.txt').write_text('\n'.join([f'Python {sys.version}',*inventory])+'\n',encoding='utf-8')
    print(f'Prepared release data. Native DLL SHA-256: {profile["dll_sha256"]}')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--driver-archive',type=Path,required=True)
    parser.add_argument('--staging',type=Path,required=True)
    args=parser.parse_args()
    prepare(args.driver_archive,args.staging)
