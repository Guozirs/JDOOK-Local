# -*- coding: utf-8 -*-
"""Local-only stub for the upstream author server module.

JDOOK scripts import helper names from ``author_tasks`` (author codes, author
assist switches, live-code reports, assist counters).  In this local build the
author server is never contacted, so everything here returns the neutral value
("no author task / no author code / author assist disabled") while keeping the
same call signatures the scripts expect.
"""

import threading

DEBUG_TASKS = False
SHOW_LOG = False
ASSIST_VERSION = "0"
TASKS = {}
_in_author = threading.local()
_in_author.active = False

_assist_local = threading.local()


def _count(value):
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, int):
        return value if value > 0 else 0
    try:
        whole = int(value)
    except (TypeError, ValueError):
        return 0
    return whole if whole > 0 else 0


def task(name):
    """Register a server-named task. Nothing is dispatched locally."""

    def wrap(func):
        return func

    return wrap


def ensure_repo():
    return None


def start_in_thread():
    return None


def _refresh_daily():
    return None


def _close_daily():
    return None


def had_tasks():
    return False


def task_results():
    return []


def author_assists():
    return []


def author_code():
    """Author assist code. No server -> empty string."""
    return ""


def author_owner(pin):
    """Whether this pin should report its live invite code. No server -> False."""
    return False


def author_open(activity, default_open=False):
    """Whether to help the author for this activity. Disabled locally."""
    return False


def note_assist(count=1):
    """Remember a successful assist for this run (no server to report to)."""
    current = _count(getattr(_assist_local, "count", 0))
    _assist_local.count = current + _count(count)


def note_assist_fail(pin, reason):
    """Remember a failed assist for this run."""
    lines = ("" if reason is None else str(reason)).splitlines()
    text = lines[0][:200] if lines else "失败"
    who = str(pin or "").strip()
    line = "%s：%s" % (who, text) if who else text
    fails = getattr(_assist_local, "fails", None)
    if not isinstance(fails, list):
        fails = []
        _assist_local.fails = fails
    fails.append(line)


def note_author_assist(activity, pin, status, reason="", code=None):
    """Author assist bookkeeping is dropped locally."""
    return None


def ask_assist_proxy(pin):
    """No author proxy locally."""
    return ""


def report_run(payload):
    return None


def report_sjg_code(pin, code):
    return None


def report_jx_code(pin, code):
    return None


def report_sssp_code(pin, code):
    return None


def report_aizb_code(pin, code):
    return None


def report_jyzs_code(pin, code):
    return None


def report_jjg_code(pin, code):
    return None


def report_ppes_code(pin, code):
    return None


def report_fzms_code(pin, code):
    return None


def report_lsxd_code(pin, code):
    return None


def report_lsgc_code(pin, code):
    return None


def report_jddn_code(pin, code):
    return None


def report_jzcd_code(pin, code):
    return None


# Kept so any external caller importing these helpers still loads cleanly.
__all__ = [
    "DEBUG_TASKS",
    "SHOW_LOG",
    "ASSIST_VERSION",
    "TASKS",
    "task",
    "ensure_repo",
    "start_in_thread",
    "had_tasks",
    "task_results",
    "author_assists",
    "author_code",
    "author_owner",
    "author_open",
    "note_assist",
    "note_assist_fail",
    "note_author_assist",
    "ask_assist_proxy",
    "report_run",
    "report_sjg_code",
    "report_jx_code",
    "report_sssp_code",
    "report_aizb_code",
    "report_jyzs_code",
    "report_jjg_code",
    "report_ppes_code",
    "report_fzms_code",
    "report_lsxd_code",
    "report_lsgc_code",
    "report_jddn_code",
    "report_jzcd_code",
]
