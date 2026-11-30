"""End-to-end memory check against the real MemForge and Claude, in a throwaway namespace.
Simulates a session, saves it as a note, then starts 'a new session' and asks where we left off."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os
import tempfile
import uuid
from pathlib import Path

os.environ["WINGMAN_MEMFORGE_NAMESPACE"] = "wingman-selftest"
os.environ["WINGMAN_MEMORY"] = "on"

import wingman as c
import memory as mem

mem.PENDING = Path(tempfile.gettempdir()) / f"wingman-pending-{uuid.uuid4().hex}.json"
tag = uuid.uuid4().hex[:6]  # unique resource name so we know the note came from this run
rg = f"rg-shoebox-{tag}"

said: list[str] = []
cp = c.Wingman()
assert cp.memory and cp.claude, "need MemForge and Claude"
cp.speaker.say = lambda t: said.append(t)
cp.speaker._voice = lambda s: said.append(c.clean_for_speech(s))

# --- session 1: a few turns about a task, then a goodbye
cp.record("user", f"I'm setting up a lifecycle management rule on the storage account stshoebox{tag} in resource group {rg}")
cp.record("assistant", "Open the storage account, then Lifecycle management under Data management in the left menu.")
cp.record("user", "Okay I'm in, I added the rule to move blobs to cool after 30 days but haven't saved it yet")
cp.record("assistant", "Click Add at the bottom to save it.")
assert mem.load_pending()[0], "transcript should be on disk until saved"
cp.save_conversation(background=False)
assert not mem.load_pending()[0], "pending file should be gone once the note is saved"
assert rg in cp.memory_text, f"new note should be loaded:\n{cp.memory_text}"
print("session note saved and loaded: OK")
print("   ", cp.memory_text.split("- ", 1)[1][:400])

# --- session 2: fresh app, nothing in history; ask where we were
cp2 = c.Wingman()
cp2.load_memory()
assert rg in cp2.memory_text
said.clear()
cp2.speaker._voice = lambda s: said.append(c.clean_for_speech(s))
answer = "".join(cp2.ask("Wingman, where did we leave off last time?", c.screenshot_b64(), cp2.generation))
print("where did we leave off ->", c.clean_for_speech(answer))
assert "lifecycle" in answer.lower() or "cool" in answer.lower(), answer
print("picks up where it left off: OK")

# --- recall tool: hide the notes so it has to search for them
cp2.memory_text = ""
cp2.history.clear()
answer = "".join(cp2.ask(f"What was the resource group for the storage account with {tag} in its name? Check your notes.",
                         c.screenshot_b64(), cp2.generation))
print("recall ->", c.clean_for_speech(answer))
assert tag in answer.replace(" ", "").lower(), answer
print("recall tool finds older notes: OK")

# --- checkpoints: a long, busy stretch gets saved even though the conversation never goes quiet
import time

cp2.engaged_until = time.time() + 999  # still mid-conversation
cp2.last_exchange = time.time()
cp2.forget_conversation()
cp2.record("user", "next I'm doing the blob versioning part")
assert cp2.save_due() == "", "too soon for a checkpoint"
for i in range(c.CHECKPOINT_TURNS):
    cp2.record("screen", f"step {i} done")
assert "checkpoint" in cp2.save_due(), "30 exchanges should trigger a checkpoint"
cp2.transcript = cp2.transcript[:3]
cp2.transcript_started = time.time() - c.CHECKPOINT_SECONDS - 1
assert "minutes" in cp2.save_due(), "20 minutes should trigger a checkpoint"
print("checkpoint triggers (30 exchanges, 20 minutes): OK")

# --- a failed save keeps the transcript and backs off instead of retrying every second
real_save = cp2.memory.save
cp2.memory.save = lambda note, ns=None: (_ for _ in ()).throw(ConnectionError("MemForge down"))
cp2.transcript = []
cp2.record("user", f"Turned on blob versioning for stshoebox{tag}, now testing restoring a previous version")
cp2.record("assistant", "Open the container, pick the blob, then the Versions tab.")
cp2.save_conversation(background=False, why="test failure")
assert len(cp2.transcript) == 2 and mem.load_pending()[0], "transcript must survive a failed save"
assert cp2.save_due() == "", "must back off after a failure"
print("failed save keeps everything and backs off: OK")

# --- continuation: the next note builds on the previous one from this session
cp2.memory.save = real_save
cp2.save_retry_at = 0
cp2.save_conversation(background=False, why="test continuation")
print("continuation note ->", cp2.last_note)
assert "version" in cp2.last_note.lower() and not cp2.transcript and not mem.load_pending()[0]
print("continuation note saved: OK")

# --- off the record leaves nothing behind
cp2.record("user", "something private")
cp2.forget_conversation()
assert not cp2.transcript and not mem.load_pending()[0]
print("off the record: OK")
