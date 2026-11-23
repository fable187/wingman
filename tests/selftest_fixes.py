"""Checks for the 'got dumb / repeated itself' fixes. Silent."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import wingman as c

# 1. Repeat detection used by follow-along
last = "Click the Start button on the taskbar, then click Settings. From there, go to System, then Display."
assert c.repeats("Click the Start button on the taskbar, then click Settings.", last)
assert not c.repeats("Nice, you're in Settings now. Click System on the left.", last)
print("repeat detection: OK")

# 2. Interrupted replies are remembered
cp = c.Wingman.__new__(c.Wingman)
cp.history = []
cp.remember_interrupted("Click the Start button, then", "how do I change scaling")
assert "cut off" in cp.history[-1]["content"] and "scaling" in cp.history[-2]["content"]
print("interrupted reply kept in history: OK")

# 3. Own-voice filter (only used on open speakers)
s = c.Speaker.__new__(c.Speaker)
import time
s.recent = [(time.time(), "Click the gear icon at the top of the left sidebar.")]
assert s.heard_myself("click the gear icon at the top")
assert not s.heard_myself("which one is the gear icon exactly, I can't find it")
print("own-voice filter: OK")

# 4. Prompt now says it can't act
assert "cannot click" in c.SYSTEM_PROMPT and "repeating" in c.WATCH_PROMPT
print("prompts: OK")
