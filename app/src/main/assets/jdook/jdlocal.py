# -*- coding: utf-8 -*-
"""In-process task execution helpers replacing child processes on Android."""

import os
import runpy
import sys

_SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
_KEEP = {"jdlocal", "aesbox"}


def purge_state():
    """Drop every module loaded from the scripts directory so a new run starts clean."""
    for name, mod in list(sys.modules.items()):
        if name in _KEEP or name.startswith("java") or name.startswith("com.chaquo"):
            continue
        path = getattr(mod, "__file__", None)
        if isinstance(path, str) and path.startswith(_SCRIPTS_DIR):
            sys.modules.pop(name, None)
        elif name in ("__main__",):
            continue
    import importlib
    try:
        importlib.invalidate_caches()
    except Exception:
        pass


def run_child(path: str, stdout_obj=None):
    """Execute a script file inside this interpreter with fresh modules."""
    old_stdout = sys.stdout
    old_stderr = sys.stderr
    old_cwd = os.getcwd()
    savers = []
    try:
        if stdout_obj is not None:
            sys.stdout = stdout_obj
            sys.stderr = stdout_obj
        os.chdir(_SCRIPTS_DIR)
        purge_state()
        runpy.run_path(path, run_name="__main__")
    finally:
        sys.stdout = old_stdout
        sys.stderr = old_stderr
        try:
            os.chdir(old_cwd)
        except OSError:
            pass
        purge_state()
