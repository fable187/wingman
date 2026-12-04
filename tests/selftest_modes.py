"""Modes: parsing modes/*.md, spotting "switch to ... mode", prompt text, and per-mode memory. No network."""

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["WINGMAN_MEMORY"] = "off"
os.environ["WINGMAN_MEMFORGE_NAMESPACE"] = "wingman"
tmp = Path(tempfile.mkdtemp())
os.environ["WINGMAN_ME"] = str(tmp / "me.md")

import memory as mem  # noqa: E402
import modes  # noqa: E402

ms = modes.load_modes()
assert {"general", "azure", "jobs", "linkedin"} <= set(ms), ms.keys()
jobs, linkedin, azure = ms["jobs"], ms["linkedin"], ms["azure"]
assert jobs.name == "Job applications" and jobs.memory == "career" and "company" in jobs.notes
assert linkedin.memory == "career" and azure.memory == ""
assert "Truth only" in jobs.body and not jobs.body.startswith("---")
print("parse OK")


def switch(text):
    low = text.lower().strip(" .!?,")
    m = modes.SWITCH_RE.search(low)
    return m and modes.find(ms, m.group("a") or m.group("b"))


cases = {
    "switch to job mode": "jobs",
    "Switch over to the job hunting mode.": "jobs",
    "can you change to linkedin mode": "linkedin",
    "go into Azure mode": "azure",
    "let's switch to linked in mode please": "linkedin",
    "LinkedIn mode": "linkedin",
    "job applications mode please": "jobs",
    "switch back to general mode": "general",
    "go back to normal mode": "general",
}
for text, want in cases.items():
    got = switch(text)
    assert got and got.key == want, (text, got)
for text in ("how do I switch to dark mode", "turn on airplane mode", "what's in this job posting",
             "put it in tablet mode", "switch to the profile tab"):
    got = switch(text)
    assert not got, (text, got)
assert modes.WHICH_RE.search("what mode are you in") and modes.WHICH_RE.search("which modes do you have")
print("switch phrases OK")

block = modes.prompt_block(jobs, ms)
assert block.startswith("CURRENT MODE: Job applications") and "LinkedIn" in block and "in their own words" not in block
(tmp / "me.md").write_text("Name: Test Person\nRoles I'm targeting: cloud engineer", encoding="utf-8")
block = modes.prompt_block(jobs, ms)
assert "in their own words" in block and "cloud engineer" in block
general = modes.prompt_block(ms["general"], ms)
assert "CURRENT MODE" not in general and "cloud engineer" in general  # me.md applies in every mode
print("prompt OK")

assert mem.namespace_for("") == "wingman" and mem.namespace_for("career") == "wingman-career"
prompt = mem.note_prompt([{"role": "user", "time": "10:00", "text": "hi"}], focus=jobs.notes)
assert "In particular: Name each company" in prompt
mem.PENDING = tmp / "pending.json"
mem.write_pending([{"role": "user", "time": "1", "text": "x"}], "wingman-career")
assert mem.load_pending() == ([{"role": "user", "time": "1", "text": "x"}], "wingman-career")
mem.PENDING.write_text('[{"role": "user", "time": "1", "text": "old"}]', encoding="utf-8")  # older format
assert mem.load_pending() == ([{"role": "user", "time": "1", "text": "old"}], "")
print("memory OK")

# Switching mode in the app: the stretch so far is saved into the old mode's notes, and the new
# mode loads its own.
import wingman  # noqa: E402


class FakeMemory:
    def __init__(self):
        self.namespace = "wingman"
        self.saved = []

    def save(self, note, namespace=None):
        self.saved.append((namespace or self.namespace, note))

    def recent(self, n=6):
        return [f"note in {self.namespace}"]


class FakeSpeaker:
    said = []
    voice_spec = "bm_lewis"

    def set_voice(self, v):  # Lewis is the Cloud mode's persona, so leaving it changes voice
        self.voice_spec = v

    def say(self, t):
        self.said.append(t)


import threading  # noqa: E402

w = wingman.Wingman.__new__(wingman.Wingman)
w.modes, w.mode, w.memory, w.speaker = ms, azure, FakeMemory(), FakeSpeaker()
w.history, w.transcript, w.transcript_started, w.last_note = [{"role": "user", "content": "x"}], [], 0.0, ""
w.memory_text, w.save_retry_at, w.saving, w.watching, w.claude = "", 0.0, threading.Lock(), False, None
w.write_note = lambda transcript, previous="", focus="", **k: f"azure note ({len(transcript)} lines)"
w.record("user", "how do I make a storage account")
w.record("assistant", "Click Create.")
w.set_mode(jobs)
w.saving.acquire()  # wait for the background save
w.saving.release()
assert w.memory.saved == [("wingman", "azure note (2 lines)")], w.memory.saved
assert w.mode is jobs and w.memory.namespace == "wingman-career" and not w.history
assert "note in wingman-career" in w.memory_text
assert w.speaker.said[-1] == "Okay, Job applications mode. I've got my notes from last time."
w.set_mode(linkedin)  # same notes as jobs: nothing to save, namespace unchanged
assert w.memory.namespace == "wingman-career" and len(w.memory.saved) == 1
print("switching OK")
print("all mode tests passed")
