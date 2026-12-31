"""Taking turns, so the nightly run, the approval page and any other run never collide.

Each shared thing (the local model, the agent's browser, one job's documents) has a small lock file in
data/locks. A run that needs it waits until the other one is done with it, then carries on. The lock belongs to
the running program, so Windows frees it by itself if a window is closed or the laptop restarts.
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager

from . import config
from .util import say, slug

_guard = threading.Lock()
_threads: dict[str, threading.RLock] = {}
_held: dict[str, list] = {}  # name -> [open file, how many times we hold it]


def _try(f) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _free(f) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    f.close()


@contextmanager
def turn(name: str, what: str = "", wait: bool = True):
    """Hold `name` while the block runs. Yields False (without waiting) if wait=False and it's taken."""
    name = slug(name, 80)
    with _guard:
        lock = _threads.setdefault(name, threading.RLock())
    if not lock.acquire(blocking=wait):
        yield False
        return
    try:
        if name in _held:
            _held[name][1] += 1
        else:
            folder = config.DATA / "locks"
            folder.mkdir(parents=True, exist_ok=True)
            f = open(folder / f"{name}.lock", "a+b")
            told = False
            while not _try(f):
                if not wait:
                    f.close()
                    yield False
                    return
                if not told and what:
                    say(f"  Waiting for another run to finish with {what}...", "dim")
                    told = True
                time.sleep(1)
            _held[name] = [f, 1]
        try:
            yield True
        finally:
            _held[name][1] -= 1
            if _held[name][1] == 0:
                _free(_held.pop(name)[0])
    finally:
        lock.release()
