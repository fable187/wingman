"""Privacy and pacing controls: muting the mic, turning screen sharing off, and how often it follows along.

Three ways to change each: the chat panel's buttons, global hotkeys (which work while you're in a call,
in a game, or muted, when it can't hear you ask), and voice. This module holds the parts that don't need
the rest of Wingman: settings, remembered choices, the voice phrases, and the hotkey listener.

Follow-along pace is the minimum gap between follow-along checks (each check is a screenshot sent to
the brain, and with Claude, one API call). "Live" checks every time the screen changes and settles;
"30 s" waits at least 30 seconds after the last check; "off" never checks on its own, so you tell it
when you've done a step. Questions you ask always come with a fresh screenshot, unless screen sharing
is off.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

STATE = Path(__file__).resolve().parent / "wingman-state.json"  # gitignored; shared with voices.py

FOLLOW_OFF = -1  # never follow along on its own
FOLLOW_LIVE = 0  # check whenever the screen changes and settles
# The pace buttons in the chat panel: (seconds, label).
FOLLOW_CHOICES = [(FOLLOW_LIVE, "Live"), (30, "30s"), (60, "1m"), (FOLLOW_OFF, "Off")]
MIN_GAP, MAX_GAP = 5, 3600

MUTE_KEY = os.environ.get("WINGMAN_MUTE_KEY", "<ctrl>+<alt>+m")
SCREEN_KEY = os.environ.get("WINGMAN_SCREEN_KEY", "<ctrl>+<alt>+s")


# ---------------------------------------------------------------- remembered choices
def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(key: str, value) -> None:
    state = _state()
    state[key] = value
    try:
        STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass  # not worth failing a toggle over


def parse_follow(text: str | None) -> int | None:
    """'live' / '0' -> 0, 'off' -> -1, '45', '45s', '2m' -> seconds. None if it isn't one of those."""
    s = (text or "").strip().lower()
    if s in ("live", "0", "on", "always"):
        return FOLLOW_LIVE
    if s in ("off", "never", "no", "false"):
        return FOLLOW_OFF
    m = re.fullmatch(r"(\d+)\s*(s|sec|secs|seconds?|m|min|mins|minutes?)?", s)
    if not m:
        return None
    n = int(m.group(1)) * (60 if (m.group(2) or "s").startswith("m") else 1)
    return FOLLOW_LIVE if n == 0 else max(MIN_GAP, min(MAX_GAP, n))


def start_follow() -> int:
    """The pace picked last time (chat panel or voice), else WINGMAN_FOLLOW, else live."""
    saved = _state().get("follow")
    if isinstance(saved, int) and (saved in (FOLLOW_OFF, FOLLOW_LIVE) or MIN_GAP <= saved <= MAX_GAP):
        return saved
    env = parse_follow(os.environ.get("WINGMAN_FOLLOW"))
    return FOLLOW_LIVE if env is None else env


def save_follow(seconds: int) -> None:
    _save("follow", seconds)


def start_screen() -> bool:
    """Screen sharing at launch. Turning it off is remembered, so a restart never quietly turns it back
    on; WINGMAN_SCREEN=off starts with it off regardless."""
    if os.environ.get("WINGMAN_SCREEN", "on").lower() in ("0", "off", "no", "false"):
        return False
    return _state().get("screen", True) is not False


def save_screen(on: bool) -> None:
    _save("screen", bool(on))


def follow_label(seconds: int) -> str:
    """For the panel and logs: 'live', 'off', 'every 30 seconds', 'every 2 minutes'."""
    if seconds == FOLLOW_OFF:
        return "off"
    if seconds == FOLLOW_LIVE:
        return "live"
    if seconds % 60 == 0:
        n = seconds // 60
        return "every minute" if n == 1 else f"every {n} minutes"
    return f"every {seconds} seconds"


# ---------------------------------------------------------------- voice phrases
# Whole short utterances only, so "how do I mute myself in Teams?" is still a question for the brain.
_POLITE = r"(?:(?:ok(?:ay)?|alright|right|please|hey)[\s,]+)?(?:(?:can|could|would) you\s+)?"
_TAIL = r"(?:\s+(?:now|please|for now|for a bit|for a while|for a minute|thanks|thank you))*"
MUTE_RE = re.compile(
    _POLITE + r"(?:mute(?:\s+(?:yourself|the\s+mic(?:rophone)?|your\s+mic(?:rophone)?|my\s+mic(?:rophone)?))?"
    r"|go\s+(?:on\s+)?mute|stop\s+listening\s+to\s+me"
    r"|i'?m\s+(?:going|jumping|hopping|getting|about\s+to\s+(?:go|jump|hop|get))\s+on\s+(?:a\s+)?call"
    r"|i'?m\s+on\s+(?:a\s+)?call(?:\s+now)?)" + _TAIL, re.I)
SCREEN_OFF_RE = re.compile(
    _POLITE + r"(?:stop\s+(?:looking\s+at|watching|sharing|seeing)\s+(?:my|the)\s+screen"
    r"|(?:don'?t|do\s+not)\s+(?:look\s+at|watch)\s+(?:my|the)\s+screen"
    r"|(?:turn|switch)\s+(?:off\s+)?(?:the\s+)?screen\s*(?:sharing|share)(?:\s+off)?"
    r"|(?:stop|disable|pause)\s+(?:the\s+)?screen\s*(?:sharing|share)"
    r"|screen\s*(?:sharing|share)\s+off|screen\s+off|hide\s+my\s+screen|no\s+more\s+screenshots)" + _TAIL, re.I)
# No "can you ..." here: "can you see my screen?" is a question, and turning sharing on is your call to make.
SCREEN_ON_RE = re.compile(
    r"(?:(?:ok(?:ay)?|alright|right|please|hey)[\s,]+)?"
    r"(?:(?:you\s+can\s+)?(?:look\s+at|watch)\s+my\s+screen(?:\s+again)?|you\s+can\s+see\s+my\s+screen(?:\s+again)?"
    r"|(?:turn|switch)\s+(?:on\s+|back\s+on\s+)?(?:the\s+)?screen\s*(?:sharing|share)(?:\s+(?:back\s+)?on)?"
    r"|(?:start|resume|enable)\s+(?:the\s+)?screen\s*(?:sharing|share)|(?:start\s+)?shar(?:e|ing)\s+my\s+screen(?:\s+again)?"
    r"|screen\s*(?:sharing|share)\s+on|screen\s+on)" + _TAIL, re.I)

_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
        "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty-five": 45,
        "fifty": 50, "sixty": 60, "ninety": 90}
_FOLLOW_TOPIC = r"(?:check(?:ing)?|look(?:ing)?\s+at|watch(?:ing)?|screenshots?|follow(?:ing)?(?:[\s-]+along)?)"
_EVERY_RE = re.compile(r"\bevery\s+(?:(?P<n>\d+|[a-z]+(?:-[a-z]+)?)\s+)?(?P<u>sec(?:ond)?s?|min(?:ute)?s?)\b", re.I)
_LIVE_RE = re.compile(_FOLLOW_TOPIC + r".*\b(?:live|constantly|all the time|whenever (?:it|my screen|the screen) changes|as (?:it|i) go(?:es)?)\b", re.I)
_FOLLOW_OFF_RE = re.compile(
    r"\b(?:turn|switch)\s+off\s+(?:the\s+)?(?:follow(?:ing)?[\s-]+along|screen\s+checks|automatic\s+checks)\b"
    r"|\b(?:disable|no\s+more)\s+(?:the\s+)?(?:follow(?:ing)?[\s-]+along|screen\s+checks|automatic\s+checks)\b"
    r"|\b(?:don'?t|do\s+not|never)\s+follow\s+along\b"
    r"|\bonly\s+(?:look|check)\s+(?:at\s+my\s+screen\s+)?when\s+i\s+(?:ask|talk|speak)\b", re.I)


def follow_request(low: str) -> int | None:
    """A spoken change of follow-along pace -> seconds (0 live, -1 off), else None.
    "check my screen every 30 seconds", "follow along every two minutes", "follow along live",
    "turn off follow along", "only look when I ask"."""
    if len(low.split()) > 14:
        return None
    if _FOLLOW_OFF_RE.search(low):
        return FOLLOW_OFF
    m = _EVERY_RE.search(low)
    if m and re.search(_FOLLOW_TOPIC, low[: m.start()], re.I):
        word = (m.group("n") or "a").lower()
        n = int(word) if word.isdigit() else _NUM.get(word)
        if n is None:
            return None
        seconds = n * (60 if m.group("u").lower().startswith("min") else 1)
        return max(MIN_GAP, min(MAX_GAP, seconds))
    if _LIVE_RE.search(low):
        return FOLLOW_LIVE
    return None


def _say_key(key: str) -> str:
    """'<ctrl>+<alt>+m' -> 'Control Alt M', for speech."""
    names = {"ctrl": "Control", "alt": "Alt", "shift": "Shift", "cmd": "Windows"}
    return " ".join(names.get(p.strip("<>"), p.strip("<>").upper()) for p in key.split("+"))


def show_key(key: str) -> str:
    """'<ctrl>+<alt>+m' -> 'Ctrl+Alt+M', for the panel and logs."""
    names = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}
    return "+".join(names.get(p.strip("<>"), p.strip("<>").upper()) for p in key.split("+"))


def say_mute_key() -> str:
    return _say_key(MUTE_KEY) if hotkey_on(MUTE_KEY) else ""


def say_screen_key() -> str:
    return _say_key(SCREEN_KEY) if hotkey_on(SCREEN_KEY) else ""


def hotkey_on(key: str) -> bool:
    return key.strip().lower() not in ("", "off", "none", "no")


# ---------------------------------------------------------------- hotkeys
def start_hotkeys(on_mute, on_screen, log) -> object | None:
    """Global hotkeys (they work whichever window has focus). Each callback runs on its own thread, so
    pynput's keyboard hook is never held up. Returns the listener, or None if there are none."""
    keys = {}
    for key, fn in ((MUTE_KEY, on_mute), (SCREEN_KEY, on_screen)):
        if hotkey_on(key):
            keys[key] = lambda fn=fn: threading.Thread(target=fn, daemon=True, name="hotkey").start()
    if not keys:
        return None
    try:
        from pynput import keyboard

        hk = keyboard.GlobalHotKeys(keys)
        hk.daemon = True
        hk.start()
        return hk
    except Exception as e:  # a malformed WINGMAN_*_KEY, most likely
        log("warn", f"hotkeys unavailable ({e!r}); check WINGMAN_MUTE_KEY / WINGMAN_SCREEN_KEY")
        return None
