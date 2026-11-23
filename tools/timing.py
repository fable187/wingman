"""Measure where the delay goes: screenshot, speech-to-text, model, first spoken audio."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import time

import numpy as np

import wingman as c
from openai import OpenAI
from faster_whisper import WhisperModel

llm = OpenAI(base_url=c.LMSTUDIO_URL, api_key="x")
spk = c.Speaker()
s, sr = spk.tts.create("Okay, I did that. What should I click next?", voice="am_adam", lang="en-us")
audio = np.interp(np.arange(0, len(s), sr / 16000), np.arange(len(s)), s).astype(np.float32)

for name in ("small.en", "base.en"):
    m = WhisperModel(name, device="cpu", compute_type="int8")
    m.transcribe(audio, beam_size=1)  # warm
    t = time.time(); list(m.transcribe(audio, beam_size=1, language="en")[0]); print(f"STT {name}: {time.time()-t:.2f}s")

for width in (1600, 1280, 1024):
    c.SCREEN_WIDTH = width
    t = time.time(); img = c.screenshot_b64(); shot = time.time() - t
    t = time.time()
    stream = llm.chat.completions.create(
        model=c.MODEL, stream=True, max_tokens=300, temperature=0.3,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": "In one or two short spoken sentences, what app is in front and what should I do next?"},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img}"}}]}],
        stream_options={"include_usage": True},
    )
    first = None; text = ""; reasoning = 0; usage = None
    for ch in stream:
        if ch.usage: usage = ch.usage
        if not ch.choices: continue
        d = ch.choices[0].delta
        if getattr(d, "reasoning_content", None): reasoning += 1
        if d.content:
            if first is None: first = time.time() - t
            text += d.content
    total = time.time() - t
    print(f"{width}px: shot {shot:.2f}s | first token {first:.2f}s | full {total:.2f}s | "
          f"prompt_tok {usage.prompt_tokens if usage else '?'} out_tok {usage.completion_tokens if usage else '?'} reasoning_chunks {reasoning}")
    print("   ", text[:160].replace("\n", " "))

t = time.time(); spk.tts.create("Okay, click the blue Save button at the bottom right.", voice=c.VOICE, lang="en-us"); print(f"TTS first sentence: {time.time()-t:.2f}s")
