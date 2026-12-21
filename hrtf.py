"""SOFA loading, nearest HRIR selection, and resampling for Basscally."""
import logging
import numpy as np
from scipy.signal import resample_poly

def load_hrtf_from_sofa(sofa_path: str) -> dict:
    """Load HRIR data from a SOFA file."""
    import netCDF4
    with netCDF4.Dataset(sofa_path, 'r') as ds:
        positions = ds.variables['SourcePosition'][:]
        ir_data = ds.variables['Data.IR'][:]
        sr = int(np.squeeze(ds.variables['Data.SamplingRate'][:]))
        return {'positions': np.array(positions), 'irdata': np.array(ir_data), 'sr': sr}


def find_nearest_hrir(hrtf: dict, azimuth_deg: float, elevation_deg: float) -> np.ndarray:
    """Find the HRIR pair closest to the requested direction (great-circle match)."""
    positions = hrtf['positions']
    az_rad = np.deg2rad(positions[:, 0])
    el_rad = np.deg2rad(positions[:, 1])
    target_az = np.deg2rad(azimuth_deg)
    target_el = np.deg2rad(elevation_deg)

    delta_az = az_rad - target_az
    cos_el, sin_el = np.cos(el_rad), np.sin(el_rad)
    cos_t_el, sin_t_el = np.cos(target_el), np.sin(target_el)

    angular_dist = np.arctan2(
        np.sqrt((cos_el * np.sin(delta_az))**2 +
                (cos_t_el * sin_el - sin_t_el * cos_el * np.cos(delta_az))**2),
        sin_t_el * sin_el + cos_t_el * cos_el * np.cos(delta_az)
    )

    idx = np.argmin(angular_dist)
    actual_dist_deg = np.rad2deg(angular_dist[idx])
    best_pos = positions[idx]

    logging.debug(
        f"  HRIR: ({azimuth_deg:.1f}°, {elevation_deg:.1f}°) → "
        f"({best_pos[0]:.1f}°, {best_pos[1]:.1f}°), err {actual_dist_deg:.2f}°"
    )
    if actual_dist_deg > 10.0:
        logging.warning(f"  ⚠ Large HRIR mismatch: {actual_dist_deg:.1f}°")

    return hrtf['irdata'][idx]

def resample_audio(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    """Resample a frame-by-channel array without modifying the source file."""
    samples = np.asarray(samples, dtype=np.float64)
    if source_rate == target_rate:
        return samples.copy()
    from math import gcd

    divisor = gcd(source_rate, target_rate)
    return resample_poly(samples, target_rate // divisor, source_rate // divisor, axis=0)
