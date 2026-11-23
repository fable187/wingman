"""End-to-end check of the Claude brain with real audio in, speech muted. Makes a few small API calls.
Prints time from 'stopped talking' to first spoken words, and what it would say."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import time

import numpy as np

import wingman as c

cp = c.Wingman()
assert cp.claude, "Claude brain didn't start"
marks: list[tuple[float, str]] = []


def fake_voice(s):
    s = c.clean_for_speech(s)
    if s:
        marks.append((time.time(), s))


cp.speaker._voice = fake_voice


def speech(text: str) -> np.ndarray:
    s, sr = cp.speaker.tts.create(text, voice="am_adam", speed=1.0, lang="en-us")
    return np.interp(np.arange(0, len(s), sr / 16000), np.arange(len(s)), s).astype(np.float32)


def turn(label, fn):
    marks.clear()
    t0 = time.time()
    fn()
    first = f"{marks[0][0] - t0:.1f}s" if marks else "-"
    print(f"\n{label}\n  first words after {first}, total {time.time() - t0:.1f}s")
    for t, s in marks:
        print(f"  +{t - t0:4.1f}s  {s}")


turn("Q: Hey Wingman, what am I looking at, and what's one thing worth doing here?",
     lambda: cp.handle(speech("Hey Wingman, what am I looking at, and what's one thing worth doing here?")))
turn("AUTO: follow-along check on the same, unchanged screen (should stay silent)", cp.check_progress)
turn("Q: What's the newest version of Python? Check online.",
     lambda: cp.handle(speech("What's the newest version of Python? Check online.")))
