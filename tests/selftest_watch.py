"""Silent test of follow-along: change detection on synthetic frames, WAIT handling, and the
model's judgement on an unchanged screen (should stay quiet)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import time

import numpy as np

import wingman as c

# 1. Change detector on fake thumbnails
w = c.ScreenWatcher()
base = np.full((108, 192), 40, np.int16)
page2 = base.copy(); page2[20:90, 30:170] = 220          # a new dialog
typed = base.copy(); typed[50:53, 40:60] = 200           # a few typed characters
frames = iter([base, base, typed, typed, typed,          # typing: should NOT trigger
               page2, page2, page2, page2])              # new page, settles: SHOULD trigger
w.thumb = staticmethod(lambda: next(frames))
hits = [w.poll() for _ in range(9)]
print("detector:", hits, "->", "OK" if hits == [False] * 7 + [True, False] or hits.count(True) == 1 and hits.index(True) >= 6 else "UNEXPECTED")

video = iter([base] + [np.random.randint(0, 255, (108, 192)).astype(np.int16) for _ in range(8)])
w2 = c.ScreenWatcher(); w2.thumb = staticmethod(lambda: next(video))
print("video never settles:", not any(w2.poll() for _ in range(9)))

# 2. WAIT parsing
for s, want in [("WAIT", True), ("Wait.", True), (" wait ", True), ("Wait, that opened Sound instead.", False), ("Nice, next click Display.", False)]:
    assert c.is_wait(s) == want, s
print("is_wait: OK")

# 3. Real model: give a step, then an automatic check on the SAME screen -> expect silence
cp = c.Wingman.__new__(c.Wingman)
cp.llm = c.OpenAI(base_url=c.LMSTUDIO_URL, api_key="x")
cp.history, cp.generation = [], 0
cp.claude, cp.memory, cp.memory_text, cp.chat = None, None, "", None
try:
    loaded = [m.id for m in cp.llm.models.list().data]
except Exception:
    loaded = []
if c.MODEL not in loaded:
    print(f"(skipped the live check: {c.MODEL} isn't loaded in LM Studio)")
    raise SystemExit(0)
img = c.screenshot_b64()
t = time.time()
first = "".join(cp.ask("How do I change the display scaling on this PC?", img, 0))
print(f"\nstep given ({time.time()-t:.1f}s): {c.clean_for_speech(first)}")
t = time.time()
auto = "".join(cp.ask(c.WATCH_PROMPT, img, 0, auto=True))
print(f"auto-check on unchanged screen ({time.time()-t:.1f}s): {auto!r} ->", "OK (silent)" if not auto else "spoke")
