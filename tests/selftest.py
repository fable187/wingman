"""Silent end-to-end test: real STT, screenshot, streaming model + tools; audio output muted.
Reports time from 'user stopped talking' to the first spoken sentence."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import time

import numpy as np

import wingman as c

cp = c.Wingman()
marks: list[tuple[float, str]] = []
cp.speaker._voice = lambda s: marks.append((time.time(), c.clean_for_speech(s))) if c.clean_for_speech(s) else None


def speech(text: str) -> np.ndarray:
    s, sr = cp.speaker.tts.create(text, voice="am_adam", speed=1.0, lang="en-us")
    return np.interp(np.arange(0, len(s), sr / 16000), np.arange(len(s)), s).astype(np.float32)


for q in [
    "Hey Wingman, what am I looking at right now and what's a good next step?",
    "Okay. What's the newest version of Python? Check online.",
]:
    audio = speech(q)
    marks.clear()
    t0 = time.time()
    cp.handle(audio)
    if marks:
        print(f"\nQ: {q}\n  first words after {marks[0][0]-t0:.1f}s, done after {marks[-1][0]-t0:.1f}s")
        for t, s in marks:
            print(f"  +{t-t0:4.1f}s  {s}")
    else:
        print(f"\nQ: {q}\n  (nothing spoken)")
