"""Separate writable per-user state from read-only packaged resources."""
import os
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def state_dir():
    override=os.environ.get('BASSCALLY_STATE_DIR')
    if override:
        folder=Path(override)
    elif getattr(sys,'frozen',False):
        folder=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData'/'Local'))/'Basscally'/'9.1'
    else:
        folder=ROOT
    folder.mkdir(parents=True,exist_ok=True)
    return folder


def state_path(name):
    return state_dir()/name
