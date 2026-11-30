"""The Kokoro voices Wingman offers, and the one picked in the chat panel (kept across launches).

A voice is one Kokoro name ("bm_lewis") or a blend ("af_heart+af_bella", "af_heart*0.7+af_sky*0.3").
The panel and the voice command only offer the single voices below; blends still work from
WINGMAN_VOICE in local.bat.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "wingman-state.json"  # gitignored; delete it to go back to WINGMAN_VOICE

VOICES = {  # name: (accent, description)
    "af_heart": ("US", "warm female, the default"),
    "af_bella": ("US", "bright, expressive female"),
    "af_nicole": ("US", "soft, calm female, close-mic"),
    "af_sarah": ("US", "clear, neutral female"),
    "af_kore": ("US", "relaxed female"),
    "am_michael": ("US", "warm, steady male"),
    "am_fenrir": ("US", "deeper male"),
    "am_puck": ("US", "lively male"),
    "am_echo": ("US", "plain male"),
    "bf_emma": ("UK", "British female"),
    "bf_isabella": ("UK", "British female, softer"),
    "bm_george": ("UK", "British male, mature"),
    "bm_fable": ("UK", "British male, storyteller"),
    "bm_lewis": ("UK", "British male, deeper"),
}


def label(voice: str) -> str:
    """'bm_lewis' -> 'Lewis'; a blend or unknown voice -> 'Custom'."""
    return voice.split("_", 1)[1].title() if voice in VOICES else "Custom"


def by_name(word: str) -> str | None:
    """'Lewis' / 'lewis' / 'bm_lewis' -> 'bm_lewis'."""
    w = word.strip().lower()
    return next((v for v in VOICES if w in (v, v.split("_", 1)[1])), None)


def _state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def saved() -> str | None:
    """The voice picked last time, if any (and still a known voice)."""
    v = _state().get("voice")
    return v if v in VOICES else None


def save(voice: str) -> None:
    state = _state()
    state["voice"] = voice
    try:
        STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass  # not worth failing a voice change over
