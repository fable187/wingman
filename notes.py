"""Notes you ask Wingman to write down, kept as Markdown files you can read anywhere.

"Note that down", "save this as a LinkedIn post idea", "add to my dog-walking idea": the brain calls the
`notes` tool and the note becomes one Markdown file in a topic folder under WINGMAN_NOTES_PATH, e.g.

    <notes>/Company Ideas/2026-12-04 Dog-walking marketplace.md

Point WINGMAN_NOTES_PATH at a synced folder (OneDrive by default, when it's there) and the notes are on
your phone too, even with the PC off. These are *your* notes; Wingman's own memory of past sessions is
separate (memory.py).

Folders are one level deep and chosen by the brain. To stop "LinkedIn Posts", "linkedin posts" and
"LinkedIn Post" becoming three folders, a proposed folder is matched against the existing ones (case,
punctuation, plurals and near-misspellings ignored). A genuinely new name isn't created straight away:
the tool answers with the existing folders, and the brain calls again with one of them or with
new_folder set. That costs a round trip only when a folder is born, and keeps the tool definition fixed,
so the prompt cache survives a new folder.

Only the Claude brain has tools, so a local-only (private) mode never writes notes.

    WINGMAN_NOTES=off           turn notes off
    WINGMAN_NOTES_PATH=...      where they go (default: OneDrive\\Wingman Notes, else notes\\ here)
"""

from __future__ import annotations

import datetime as dt
import difflib
import os
import re
from pathlib import Path


def default_dir() -> Path:
    if os.environ.get("WINGMAN_NOTES_PATH"):
        return Path(os.path.expandvars(os.environ["WINGMAN_NOTES_PATH"])).expanduser()
    onedrive = os.environ.get("OneDrive") or os.path.join(os.path.expanduser("~"), "OneDrive")
    if os.path.isdir(onedrive):
        return Path(onedrive) / "Wingman Notes"
    return Path(__file__).with_name("notes")


ON = os.environ.get("WINGMAN_NOTES", "on").lower() not in ("off", "0", "no", "false")

TOOL = {
    "name": "notes",
    "description": (
        "The user's own notes: Markdown files in topic folders that sync to their phone. Use it when they ask you "
        "to note, jot, write down, save or remember something for later, to add to a note, or to find what they "
        "noted. Actions: 'save' writes a new note into a topic folder; 'append' adds to an existing note; 'find' "
        "searches notes by keywords; 'list' names the folders, or the notes in one folder. Choose a broad topic "
        "folder that will hold many notes ('Company Ideas', 'LinkedIn Posts', 'Shopping', 'AZ-104'), not one per "
        "note. If the folder doesn't exist yet you'll be shown the existing ones: reuse one that fits, or call "
        "again with new_folder true. Save what the user said, in their words, tidied up so it makes sense later: "
        "never add ideas, details or features of your own. Never save passwords or keys."),
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["save", "append", "find", "list"]},
            "folder": {"type": "string", "description": "Topic folder, e.g. 'Company Ideas'. For list: the folder to list (omit for all folders)."},
            "title": {"type": "string", "description": "For save: a short title (3-8 words). For append: the title of the note to add to."},
            "text": {"type": "string", "description": "For save and append: the note itself, in Markdown: only what the user said."},
            "new_folder": {"type": "boolean", "description": "For save: create the folder, after you've been told it's new and seen the existing ones."},
            "query": {"type": "string", "description": "For find: keywords."},
        },
        "required": ["action"],
    },
}

PROMPT = """

You can keep notes for them with the notes tool: Markdown files in topic folders that sync to their phone. When they ask you to note something down, save it without asking first, with only what they said (add nothing of your own), then confirm in a few words: the title and the folder, and say so when you started a new folder. If they say a note went in the wrong folder, tell them where it is; you can't move notes, they can in OneDrive."""

BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_NAME = 60


def clean_name(name: str) -> str:
    """A safe, tidy file or folder name: no path characters, single spaces, all-lowercase words capitalised
    (so 'company ideas' becomes 'Company Ideas' while 'LinkedIn' and 'AZ-104' are left alone)."""
    name = BAD.sub(" ", name or "")
    words = [w if not w.islower() else w[0].upper() + w[1:] for w in name.split()]
    name = " ".join(words)[:MAX_NAME].strip(" .")  # Windows drops trailing dots and spaces
    return name


def _key(name: str) -> str:
    """What two folder names are compared on: letters and digits, lower case, without a plural s."""
    k = re.sub(r"[^a-z0-9]", "", name.lower())
    return k[:-1] if k.endswith("s") and len(k) > 3 else k


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9\-]*", text.lower()) if len(w) > 1]


class Notes:
    def __init__(self, root: Path | None = None, now=None):
        self.root = Path(root) if root else default_dir()
        self.now = now or dt.datetime.now  # replaced in tests
        self.offered: set[str] = set()  # new folder names the brain has been shown the existing folders for

    # --- folders
    def folders(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted((p.name for p in self.root.iterdir() if p.is_dir() and not p.name.startswith(".")), key=str.lower)

    def match_folder(self, name: str) -> str | None:
        """The existing folder this name means, if any: same name ignoring case, punctuation and plurals,
        or a near-miss spelling of it."""
        key = _key(name)
        if not key:
            return None
        best, score = None, 0.0
        for f in self.folders():
            k = _key(f)
            if k == key:
                return f
            r = difflib.SequenceMatcher(None, k, key).ratio()
            if r > score:
                best, score = f, r
        return best if score >= 0.88 else None

    # --- the tool
    def handle(self, inp: dict) -> str:
        action = str(inp.get("action", "")).lower()
        if action == "save":
            return self.save(str(inp.get("folder", "")), str(inp.get("title", "")), str(inp.get("text", "")),
                             bool(inp.get("new_folder")))
        if action == "append":
            return self.append(str(inp.get("title", "")), str(inp.get("text", "")), str(inp.get("folder", "")))
        if action == "find":
            return self.find(str(inp.get("query", "")))
        if action == "list":
            return self.overview(str(inp.get("folder", "")))
        return f"Unknown action {action!r}: use save, append, find or list."

    def save(self, folder: str, title: str, text: str, new_folder: bool = False) -> str:
        text = text.strip()
        if not text:
            return "Nothing to save: give the note's text."
        wanted = clean_name(folder) or "Inbox"
        existing = self.match_folder(wanted)
        created = False
        if existing:
            wanted = existing
        elif self.folders() and not (new_folder and _key(wanted) in self.offered):
            # new_folder counts only once the brain has seen the existing folders for this name: a model that
            # sets it on the first try would otherwise make "Startup Ideas" next to "Company Ideas".
            self.offered.add(_key(wanted))
            return (f"There's no folder called {wanted!r} yet. Existing folders: {', '.join(self.folders())}. "
                    "Call save again with one of these if it fits, or with the same folder and new_folder true. "
                    "Nothing was saved yet.")
        else:
            created = True
        title = clean_name(title) or clean_name(" ".join(text.split()[:6])) or "Note"
        now = self.now()
        directory = self.root / wanted
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{now:%Y-%m-%d} {title}.md"
        n = 2
        while path.exists():
            path = directory / f"{now:%Y-%m-%d} {title} ({n}).md"
            n += 1
        path.write_text(f"# {title}\n\n*{now:%Y-%m-%d %H:%M}*\n\n{text}\n", encoding="utf-8")
        where = f"new folder {wanted!r}" if created else f"folder {wanted!r}"
        return f"Saved {title!r} in the {where}."

    def _note_files(self, folder: str = "") -> list[Path]:
        if not self.root.is_dir():
            return []
        if folder:
            f = self.match_folder(clean_name(folder))
            return sorted((self.root / f).glob("*.md")) if f else []
        return sorted(self.root.glob("*/*.md"))

    def append(self, title: str, text: str, folder: str = "") -> str:
        text = text.strip()
        if not text:
            return "Nothing to add: give the text."
        files = self._note_files(folder) or self._note_files()
        want = _key(title)
        if not want:
            return "Say which note to add to (its title)."
        scored = []
        for p in files:
            k = _key(re.sub(r"^\d{4}-\d{2}-\d{2} ", "", p.stem))
            r = 1.0 if want in k else difflib.SequenceMatcher(None, k, want).ratio()
            scored.append((r, p))
        scored.sort(key=lambda t: (-t[0], -t[1].stat().st_mtime))
        good = [(r, p) for r, p in scored if r >= 0.75]
        if not good:
            return f"No note titled like {title!r}. Use find to look for it, or save a new note."
        if len(good) > 1 and good[0][0] == good[1][0]:
            names = "; ".join(f"{p.parent.name}/{p.stem}" for _, p in good[:5])
            return f"Several notes match {title!r}: {names}. Call append again with the exact title or the folder."
        path = good[0][1]
        with path.open("a", encoding="utf-8") as f:
            f.write(f"\n*Added {self.now():%Y-%m-%d %H:%M}*\n\n{text}\n")
        return f"Added to {path.stem!r} in {path.parent.name!r}."

    def find(self, query: str, limit: int = 5) -> str:
        words = _words(query)
        if not words:
            return "Give some keywords to search for."
        hits = []
        for p in self._note_files():
            try:
                body = p.read_text(encoding="utf-8")
            except OSError:
                continue
            hay = f"{p.parent.name} {p.stem}\n{body}".lower()
            score = sum(hay.count(w) for w in words) + 3 * sum(w in p.stem.lower() for w in words)
            if score:
                hits.append((score, p, body))
        if not hits:
            return "No notes matched. Try other keywords, or list the folders."
        hits.sort(key=lambda t: (-t[0], -t[1].stat().st_mtime))
        out = []
        for _, p, body in hits[:limit]:
            out.append(f"[{p.parent.name}/{p.stem}]\n{body.strip()[:1200]}")
        return "\n\n".join(out)

    def overview(self, folder: str = "") -> str:
        if folder:
            f = self.match_folder(clean_name(folder))
            if not f:
                return f"No folder like {folder!r}. Folders: {', '.join(self.folders()) or 'none yet'}."
            files = sorted((self.root / f).glob("*.md"), key=lambda p: p.name, reverse=True)
            return f"{f} ({len(files)} notes, newest first): " + ("; ".join(p.stem for p in files[:30]) or "empty")
        folders = self.folders()
        if not folders:
            return f"No notes yet. They'll be saved under {self.root}."
        return "Folders: " + ", ".join(f"{f} ({len(list((self.root / f).glob('*.md')))})" for f in folders)
