"""Silent test of hands-free flow: synthesize speech, feed it through VAD + wake word logic."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import time

import numpy as np

import wingman as c

cp = c.Wingman()
spoken: list[str] = []
cp.speaker.say = lambda t: spoken.append(t)          # mute
cp.speaker.say_stream = lambda p: (lambda s: (spoken.append(s), s)[1])("".join(p))
cp.ask = lambda q, img, g, auto=False: iter([f"ANSWER to: {q}"])  # skip the LLM, tested separately


def speech(text: str) -> np.ndarray:
    s, sr = cp.speaker.tts.create(text, voice="am_adam", speed=1.0, lang="en-us")
    return np.interp(np.arange(0, len(s), sr / 16000), np.arange(len(s)), s).astype(np.float32)


def feed(audio: np.ndarray) -> list[np.ndarray]:
    """Run audio (padded with silence) through the real VAD segmenter; return utterances."""
    got: list[np.ndarray] = []
    L = c.Listener(lambda: None, got.append)
    pad = np.zeros(16000, np.float32)
    x = np.concatenate([pad, audio, pad, pad])
    for i in range(0, len(x) - 512, 512):
        L.frames.put(x[i:i + 512])
    # drive the loop body manually
    import threading
    t = threading.Thread(target=lambda: _drain(L), daemon=True)
    t.start(); t.join(5)
    return got


def _drain(L):
    preroll, utter, voiced, silent, ins = [], [], 0, 0, False
    while not L.frames.empty():
        f = L.frames.get(); p = L.vad.process(f)
        if not ins:
            preroll = (preroll + [f])[-L.PREROLL_FRAMES:]
            voiced = voiced + 1 if p > 0.5 else max(0, voiced - 2)
            if voiced >= L.START_FRAMES:
                ins, utter, silent = True, list(preroll), 0
        else:
            utter.append(f); silent = silent + 1 if p < 0.35 else 0
            if silent >= L.END_FRAMES:
                ins, voiced, preroll = False, 0, []
                L.on_utterance(np.concatenate(utter))


cases = [
    ("What's the weather like today?", "ignored: not engaged, no name"),
    ("Hey Wingman, how do I take a screenshot?", "answered + now engaged"),
    ("And where does it save it?", "answered: follow-up, no name needed"),
    ("Thanks, that's all.", "dismissed"),
    ("How do I open settings?", "ignored again"),
    ("Wingman.", "says Yes?"),
]
print("barge-in:", cp.barge_in)
for text, expect in cases:
    spoken.clear()
    utts = feed(speech(text))
    for u in utts:
        cp.handle(u)
    print(f"{text!r:45} utterances={len(utts)} engaged={cp.engaged!s:5} said={spoken}   expect: {expect}")
