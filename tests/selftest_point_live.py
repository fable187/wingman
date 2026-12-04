"""Live test of pointing accuracy: draws a fake portal page with buttons at known spots on a 2560x1440
"screen", shrinks it the way Wingman does, asks the brain where things are, and checks each ring would land
on the right button: first guess, then after the zoomed-in second look (pointing.py).

    uv run python tests\\selftest_point_live.py local    # LM Studio model (free; needs LM Studio running)
    uv run python tests\\selftest_point_live.py claude   # Claude (a few paid API calls, about 5 cents on Opus)
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import base64
import datetime as dt
import io
import time
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

import wingman as c

W, H = 2560, 1440  # the real screen; what the model sees is shrunk to SCREEN_WIDTH, as in Wingman


def font(size):
    try:
        return ImageFont.truetype("segoeui.ttf", size)
    except OSError:
        return ImageFont.load_default()


def fake_page():
    """A light portal-style page. Returns (base64 JPEG, {name: box})."""
    img = Image.new("RGB", (W, H), "#ffffff")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 40), fill="#1b1b1b")
    d.text((16, 10), "Microsoft Azure", fill="white", font=font(16))
    d.rectangle((0, 40, 220, H), fill="#f3f2f1")
    side = ["Overview", "Activity log", "Access control (IAM)", "Tags", "Storage browser", "Data management",
            "Lifecycle management", "Networking", "Access keys", "Diagnostic settings"]
    boxes = {}
    for i, name in enumerate(side):
        y = 70 + i * 34
        d.text((24, y), name, fill="#323130", font=font(14))
        boxes[name] = (16, y - 6, 215, y + 24)
    d.text((250, 60), "Storage accounts", fill="#323130", font=font(24))
    x = 250
    for name in ["Create", "Manage view", "Refresh", "Export to CSV", "Delete"]:
        wd = d.textlength(name, font=font(14)) + 28
        d.rectangle((x, 110, x + wd, 140), outline="#8a8886")
        d.text((x + 14, 115), name, fill="#0078d4" if name == "Create" else "#323130", font=font(14))
        boxes[name] = (x, 110, x + wd, 140)
        x += wd + 10
    for r in range(6):
        y = 180 + r * 36
        d.line((250, y + 30, W - 30, y + 30), fill="#edebe9")
        d.text((260, y + 6), f"stshoebox{r:02d}   eastus   StorageV2   Standard_LRS", fill="#323130", font=font(14))
    d.rectangle((W - 140, H - 70, W - 30, H - 36), fill="#0078d4")
    d.text((W - 113, H - 63), "Save", fill="white", font=font(15))
    boxes["Save"] = (W - 140, H - 70, W - 30, H - 36)
    small = img.resize((c.SCREEN_WIDTH, round(H * c.SCREEN_WIDTH / W)), Image.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode(), boxes, img, small.size


QUESTIONS = [("Where's the button to make a new storage account?", "Create"),
             ("Where do I set up lifecycle rules?", "Lifecycle management"),
             ("Where's the save button?", "Save"),
             ("How do I see the access keys?", "Access keys")]


def ask_local(question, image):
    from openai import OpenAI

    llm = OpenAI(base_url=c.LMSTUDIO_URL, api_key="lm-studio")
    system = c.SYSTEM_PROMPT.format(today=dt.date.today().strftime("%A %d %B %Y"), done=c.DONE_MARK, name=c.NAME,
                                    pointing=c.LOCAL_POINTING, memory="")
    r = llm.chat.completions.create(model=c.MODEL, max_tokens=300, temperature=0.7, top_p=0.8, messages=[
        {"role": "system", "content": system},
        {"role": "user", "content": [{"type": "text", "text": question},
                                     {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}}]}])
    return r.choices[0].message.content or "", True


def ask_claude(question, image):
    from claude_brain import ClaudeBrain

    return "".join(ClaudeBrain().stream([], question, image, c.DONE_MARK, still_current=lambda: True)), False


def locate_local(crop_b64, w, h, label):
    from openai import OpenAI

    app = SimpleNamespace(llm=OpenAI(base_url=c.LMSTUDIO_URL, api_key="lm-studio"), local_model=c.MODEL)
    return c.Wingman._locate_local(app, crop_b64, w, h, label)


def locate_claude(crop_b64, w, h, label):
    from claude_brain import ClaudeBrain

    return ClaudeBrain().locate(crop_b64, w, h, label)


def main():
    which = (sys.argv[1:] or ["local"])[0]
    ask = ask_claude if which == "claude" else ask_local
    locate = locate_claude if which == "claude" else locate_local
    image, boxes, full, (iw, ih) = fake_page()
    shot = c.Shot(0, 0, W, H, iw, ih, full)
    hits = refined_hits = 0
    for question, target in QUESTIONS:
        t = time.time()
        reply, normalized = ask(question, image)
        points = []
        spoken = "".join(c.split_points(iter([reply]), points.append))
        if not points:
            print(f"MISS  {question!r}: no point. Said: {c.clean_for_speech(spoken)[:120]}")
            continue
        x, y = shot.to_screen(*points[0][:2], normalized=normalized)
        x0, y0, x1, y1 = boxes[target]

        def on(px, py):
            return x0 - 6 <= px <= x1 + 6 and y0 - 6 <= py <= y1 + 6

        hits += on(x, y)
        print(f"{'OK   ' if on(x, y) else 'WRONG'} {question!r}: pointed at {x},{y} '{points[0][2]}'"
              f" (target {target} {x0},{y0}-{x1},{y1}) {time.time() - t:.1f}s")
        t = time.time()
        better = c.refine_point(shot, x, y, points[0][2], locate) or (x, y)
        refined_hits += on(*better)
        print(f"      close-up: {'OK   ' if on(*better) else 'WRONG'} at {better[0]},{better[1]} {time.time() - t:.1f}s")
    print(f"\n{which}: {hits}/{len(QUESTIONS)} on target at first, {refined_hits}/{len(QUESTIONS)} after the close-up")


if __name__ == "__main__":
    main()
