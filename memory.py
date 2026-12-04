"""Long-term memory for Wingman, kept in a MemForge server (https://github.com/salishforge/memforge).

Optional: it switches on when MEMFORGE_TOKEN is set, or WINGMAN_MEMFORGE_ENV points at MemForge's .env.

One note per conversation: when a conversation winds down, the brain writes a short, self-contained
note (what you were doing, where you got to, what's next) and it's stored in MemForge. At startup the
newest notes go into the brain's instructions, and it can search older ones with its `recall` tool.

Only text is stored. Screenshots never leave memory. Until a conversation's note is written, its
text transcript sits in pending_memory.json so a crash or a closed window doesn't lose it; that file
is turned into a note and deleted at the next launch.

MemForge quirks this works around (keyword-only deployment):
- add writes to the hot tier, query reads the warm tier, so every note is consolidated right away.
- consolidation concatenates everything pending in the namespace, so one note per consolidate.
- search is lexical, so notes must name concrete things (apps, pages, resource names, errors).
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import httpx

URL = os.environ.get("WINGMAN_MEMFORGE_URL", "http://127.0.0.1:3333")
AGENT = os.environ.get("WINGMAN_MEMFORGE_AGENT", "wingman")
NAMESPACE = os.environ.get("WINGMAN_MEMFORGE_NAMESPACE", "wingman")
ENV_FILE = Path(os.environ["WINGMAN_MEMFORGE_ENV"]) if os.environ.get("WINGMAN_MEMFORGE_ENV") else None
NAME = os.environ.get("WINGMAN_NAME", "Wingman")
PENDING = Path(__file__).with_name("pending_memory.json")
RECENT_NOTES = 6        # newest notes put in front of the brain every session
RECENT_DAYS = 60

NOTE_PROMPT = """Below is the transcript of a voice session where you ({name}) helped the user on their PC. Write a memory note for your future self, so next time you can pick up where you left off without them re-explaining.

Write plain prose, 2 to 6 sentences, starting with the date ({today}). Cover what they were working on and why, where they got to (the last screen or step reached), what's still unfinished or the obvious next step, and any lasting facts about them or their setup that came up (names of resources, accounts, apps, files, preferences). Use the exact names and labels from the session, because these notes are found later by keyword search. Don't describe screenshots in detail, and don't include passwords, keys or other secrets.

This may be one stretch of a longer session (notes are written at each finished task and every 20 minutes or so), so it can end mid-task; then say exactly where they are in it.{previous}

If nothing worth remembering happened (small talk, a mic test, a one-off trivial question), reply with exactly NOTHING.

Transcript:
{transcript}"""

PREVIOUS = """

Your previous note from earlier in this same session is below. Don't repeat it; write what happened since and where they are now, and if it's the same task, say it continues (e.g. "Continuing the router setup: ..."), naming the task again so the note makes sense on its own.
Previous note: {note}"""


def configured() -> bool:
    return bool(_token())


def _token() -> str:
    tok = os.environ.get("MEMFORGE_TOKEN", "")
    if not tok and ENV_FILE and ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("MEMFORGE_TOKEN="):
                tok = line.split("=", 1)[1].strip()
    return tok


class Memory:
    def __init__(self, namespace: str = NAMESPACE) -> None:
        self.namespace = namespace  # changes with the mode (see modes.py)
        self.http = httpx.Client(
            base_url=f"{URL}/memory/{AGENT}",
            headers={"Authorization": f"Bearer {_token()}"},
            timeout=httpx.Timeout(8.0, connect=2.0),
        )

    def _data(self, r: httpx.Response):
        r.raise_for_status()
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(body.get("error", "MemForge error"))
        return body["data"]

    def recent(self, n: int = RECENT_NOTES) -> list[str]:
        """Newest notes first."""
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=RECENT_DAYS)).isoformat()
        rows = self._data(self.http.get("/timeline", params={"namespace": self.namespace, "from": since, "limit": 500}))
        return [r["content"] for r in reversed(rows)][:n]

    def search(self, query: str, limit: int = 4) -> list[str]:
        rows = self._data(self.http.get("/query", params={"q": query, "namespace": self.namespace, "limit": limit}))
        return [r["content"] for r in rows]

    def save(self, note: str, namespace: str | None = None) -> None:
        ns = namespace or self.namespace
        self._data(self.http.post("/add", json={"content": note, "namespace": ns, "outcome_type": "observation"}))
        self._data(self.http.post("/consolidate", json={"namespace": ns}))


def namespace_for(memory_word: str) -> str:
    """Modes with their own memory keep notes in "<main namespace>-<word>"; the rest share the main one."""
    return f"{NAMESPACE}-{memory_word}" if memory_word else NAMESPACE


# --- the not-yet-summarised transcript, kept on disk until its note is saved
def load_pending() -> tuple[list[dict], str]:
    """The unsaved transcript and the namespace it belongs to ("" if unknown)."""
    try:
        data = json.loads(PENDING.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return [], ""
    if isinstance(data, list):  # older format: transcript only
        return data, ""
    return data.get("transcript", []), data.get("namespace", "")


def write_pending(transcript: list[dict], namespace: str = "") -> None:
    try:
        if transcript:
            PENDING.write_text(json.dumps({"namespace": namespace, "transcript": transcript}, ensure_ascii=False),
                               encoding="utf-8")
        else:
            PENDING.unlink(missing_ok=True)
    except OSError:
        pass


def transcript_text(transcript: list[dict]) -> str:
    lines = []
    for t in transcript:
        who = {"user": "User", "assistant": NAME, "screen": f"(their screen changed) {NAME}"}[t["role"]]
        lines.append(f"[{t['time']}] {who}: {t['text']}")
    return "\n".join(lines)


def note_prompt(transcript: list[dict], previous: str = "", focus: str = "") -> str:
    """`focus` is the current mode's guidance on what its notes should capture."""
    return NOTE_PROMPT.format(
        name=NAME,
        today=dt.date.today().strftime("%A %d %B %Y"),
        transcript=transcript_text(transcript),
        previous=(PREVIOUS.format(note=previous) if previous else "") + (f"\n\nIn particular: {focus}" if focus else ""),
    )


def memory_block(notes: list[str]) -> str:
    if not notes:
        return ""
    joined = "\n\n".join(f"- {n.strip()}" for n in notes)
    return (
        "What you remember from earlier sessions with this user (your own notes, newest first). "
        "Use them so they never have to re-explain: if they say \"where were we\" or pick up an old task, "
        "carry on from here. The screen may have moved on since, so trust the screenshot over the notes. "
        "Don't recite these unprompted. For anything older or not covered here, use the recall tool.\n\n" + joined
    )
