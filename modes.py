"""Modes: what Wingman is helping with right now, e.g. Azure, job applications, your LinkedIn profile.

Each mode is a Markdown file in modes/ with a small header:

    ---
    name: Job applications          (what it's called out loud)
    say: jobs, job hunting, applications   (other words that select it: "switch to jobs mode")
    memory: career                  (optional: keep notes apart from other modes; modes that share
                                     a memory word share notes. Leave it out to use the main notes.)
    notes: Name each company...     (optional: what memory notes in this mode should capture)
    voice: bm_lewis                 (optional: a persona. This voice is theirs; picking it in the chat
                                     panel, or "switch to Lewis", switches to this mode)
    title: Cloud Coach              (optional: the persona's role, shown in the panel and said on switching)
    brain: local                    (optional: always use the local model in this mode; Claude is refused)
    model: some-lmstudio-model      (optional: the LM Studio model for this mode)
    private: yes                    (optional: sealed off. Always has its own notes; never uses
                                     Claude, even for notes; gets no me.md and no Claude Code builds; other
                                     modes aren't told it exists, and it isn't told about them)
    ---
    Instructions added to the brain's system prompt while this mode is on.

"general" is built in (no extra instructions). Switch by voice ("Wingman, switch to LinkedIn mode")
or start in one with WINGMAN_MODE. me.md, if present, tells the brain about you in every mode.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).parent
MODES_DIR = Path(os.environ.get("WINGMAN_MODES_DIR", HERE / "modes"))
ME_FILE = Path(os.environ.get("WINGMAN_ME", HERE / "me.md"))


@dataclass
class Mode:
    key: str                     # file stem, e.g. "jobs"
    name: str                    # spoken name, e.g. "Job applications"
    say: list[str] = field(default_factory=list)
    memory: str = ""             # "" = the main notes namespace
    notes: str = ""              # extra guidance for the memory note
    body: str = ""               # system prompt addition
    voice: str = ""              # a persona's own Kokoro voice
    title: str = ""              # a persona's role, e.g. "Cloud Coach"
    brain: str = ""              # "local" = local model only
    model: str = ""              # LM Studio model for this mode ("" = WINGMAN_MODEL)
    private: bool = False        # sealed off from every other mode (see the header above)

    @property
    def persona(self) -> str:
        """'Nicole' for a mode with its own voice, else ''."""
        return self.voice.split("_", 1)[-1].title() if self.voice else ""


GENERAL = Mode("general", "General", ["general", "normal", "default", "regular"])


def _parse(path: Path) -> Mode:
    text = path.read_text(encoding="utf-8-sig")
    meta, body = {}, text
    m = re.match(r"\s*---\s*\n(.*?)\n---\s*\n?(.*)", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip().lower()] = v.strip()
        body = m.group(2)
    key = path.stem.lower()
    name = meta.get("name") or key.replace("-", " ").title()
    say = [s.strip().lower() for s in meta.get("say", "").split(",") if s.strip()]
    voice = meta.get("voice", "").strip()
    persona = [voice.split("_", 1)[-1].lower()] if voice else []
    private = meta.get("private", "").strip().lower() in ("yes", "on", "true", "1")
    memory = meta.get("memory", "").strip().lower()
    if private and not memory:
        memory = key  # a private mode never shares the main notes
    return Mode(key, name, [key, name.lower(), *persona, *say], memory, meta.get("notes", ""), body.strip(),
                voice=voice, title=meta.get("title", "").strip(),
                brain="local" if private else meta.get("brain", "").strip().lower(),
                model=meta.get("model", "").strip(), private=private)


def load_modes() -> dict[str, Mode]:
    modes = {"general": GENERAL}
    if MODES_DIR.is_dir():
        for p in sorted(MODES_DIR.glob("*.md")):
            if p.stem.lower() != "readme":
                mode = _parse(p)
                modes[mode.key] = mode
    return modes


def find(modes: dict[str, Mode], words: str) -> Mode | None:
    """The mode these spoken words name, e.g. "the job hunting" -> jobs. Longest alias wins."""
    words = " " + re.sub(r"[^\w\s-]", " ", words.lower()).replace("-", " ") + " "
    best, best_len = None, 0
    for mode in modes.values():
        for alias in mode.say:
            a = alias.replace("-", " ")
            if f" {a} " in words and len(a) > best_len:
                best, best_len = mode, len(a)
    return best


# "switch to job mode", "change to the LinkedIn mode", "go into Azure mode", "LinkedIn mode please"
SWITCH_RE = re.compile(
    r"\b(?:switch|change|go|move|flip|get)\b[\w\s]{0,12}?\b(?:to|into|in)\s+(?:the\s+)?(?P<a>[\w\s-]{2,40}?)\s+mode\b"
    r"|^(?:let's do |use )?(?P<b>[\w\s-]{2,30}?)\s+mode(?:\s+please|\s+now)?$", re.I)
WHICH_RE = re.compile(r"\b(what|which) modes?\b|\blist (the |your )?modes\b", re.I)


def about_me() -> str:
    try:
        return ME_FILE.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return ""


def prompt_block(mode: Mode, modes: dict[str, Mode]) -> str:
    """Extra system-prompt text for this mode, plus the user's own profile (me.md). A private mode
    gets its own instructions only: no me.md, and no word of the other modes (nor they of it)."""
    if mode.private:
        return mode.body
    parts = []
    others = ", ".join(m.name for m in modes.values() if m.key != mode.key and not m.private)
    if mode.body:
        who = ""
        if mode.persona:
            who = (f"In this mode you go by {mode.persona}" + (f", their {mode.title}" if mode.title else "")
                   + f". If you introduce yourself, you're {mode.persona}.\n")
        parts.append(f"CURRENT MODE: {mode.name}.\n{who}{mode.body}")
    if others:
        parts.append(f"Other modes they can switch to by saying \"switch to ... mode\": {others}. "
                     "If they start on something another mode is built for, you can mention it once, briefly.")
    me = about_me()
    if me:
        parts.append("About the user, in their own words (their me.md file). Use these facts; never invent "
                     "experience, dates, numbers or qualifications they don't list, and ask when something "
                     "you need is missing.\n\n" + me)
    return "\n\n".join(parts)
