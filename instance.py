"""Only one Wingman at a time. Two would both hear you and both answer, fight over LM Studio's models
(each unloading the other's), double up on Discord, and overwrite each other's session.log.

Starting Wingman while another is running closes the older one: its console is minimised, so it's easy to
forget. Nothing it was saying is lost for good: its unsaved conversation is kept on disk
(pending_memory.json) and the new one writes it up as a note when it starts.
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

PID_FILE = Path(__file__).parent / "wingman.pid"  # gitignored
MUTEX_NAME = "Local\\WingmanVoiceAssistant"
ERROR_ALREADY_EXISTS = 183
SYNCHRONIZE, PROCESS_TERMINATE, PROCESS_QUERY_LIMITED_INFORMATION = 0x00100000, 0x0001, 0x1000

_mutex = None  # held for the life of this process; Windows releases it when we exit, however we exit


def _image(handle) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    size = ctypes.c_ulong(len(buf))
    ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
    return buf.value if ok else ""


def take_over(say=print) -> None:
    """Claim the one-Wingman slot, closing a Wingman that already has it."""
    global _mutex
    if os.name != "nt":
        return
    k32 = ctypes.windll.kernel32
    k32.CreateMutexW.restype = ctypes.c_void_p
    k32.OpenProcess.restype = ctypes.c_void_p
    _mutex = k32.CreateMutexW(None, False, MUTEX_NAME)
    if k32.GetLastError() == ERROR_ALREADY_EXISTS:
        try:
            old = int(PID_FILE.read_text().strip())
        except (OSError, ValueError):
            old = 0
        handle = k32.OpenProcess(SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION, False, old) if old else None
        # Only ever a Python process: a stale file could name an unrelated program that reused the number.
        if handle and "python" in Path(_image(handle)).name.lower() and old != os.getpid():
            say(f"Wingman was already running (process {old}). Closing that one so you don't get two.")
            k32.TerminateProcess(ctypes.c_void_p(handle), 1)
            k32.WaitForSingleObject(ctypes.c_void_p(handle), 8000)  # let it let go of the mic, Discord and LM Studio
        else:
            say("Another Wingman seems to be running, but I couldn't close it. If you hear two answers, "
                "close the other Wingman window.")
        if handle:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        PID_FILE.write_text(str(os.getpid()))
    except OSError:
        pass
