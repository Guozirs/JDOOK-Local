# -*- coding: utf-8 -*-
"""Local-only stub: disables the author server polling and reporting."""

import threading

DEBUG_TASKS = False
SHOW_LOG = False
ASSIST_VERSION = "0"
TASKS = {}
_in_author = threading.local()
_in_author.active = False


def ensure_repo():
    return None


def start_in_thread():
    return None


def author_assists():
    return []


def had_tasks():
    return False


def task_results():
    return []


def report_run(payload):
    return None


def note_assist(*args, **kwargs):
    return None


def note_assist_fail(*args, **kwargs):
    return None


def note_author_assist(*args, **kwargs):
    return None


def _refresh_daily():
    return None
