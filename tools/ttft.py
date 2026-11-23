"""Time-to-first-token: text-only vs screenshots at different widths."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import time

import wingman as c
from openai import OpenAI

llm = OpenAI(base_url=c.LMSTUDIO_URL, api_key="x")


def ttft(content):
    t = time.time()
    for ch in llm.chat.completions.create(model=c.MODEL, stream=True, max_tokens=5,
                                          messages=[{"role": "user", "content": content}]):
        if ch.choices and ch.choices[0].delta.content:
            return time.time() - t


print(f"model {c.MODEL}")
print("text ~1500 tok: %.2fs" % ttft("word " * 1500 + " Say hi."))
for w in (1600, 1280, 1024):
    c.SCREEN_WIDTH = w
    img = c.screenshot_b64()
    msg = [{"type": "text", "text": "Say hi."}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + img}}]
    print(f"image {w}px: %.2fs (repeat %.2fs)" % (ttft(msg), ttft(msg)))
