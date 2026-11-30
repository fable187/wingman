"""Compare local vision models in LM Studio on Wingman's own jobs, on this PC.

For each model: loads it the way Wingman does (16k context), then on a fake 2560x1440 Azure portal page
shrunk to Wingman's screenshot size it measures
  - pointing: 8 "where's X?" questions, first guess and after the close-up (pointing.py)
  - reading:  4 questions answered from text on the screen
  - speed:    load time, time to the first spoken word, and whole-reply time
Free (all local), but it swaps models in LM Studio, so don't use Wingman's local brain meanwhile.
Puts back the model that was loaded before.

    uv run python tools\\local_vision_bench.py                      # every vision model you have
    uv run python tools\\local_vision_bench.py qwen/qwen3.5-9b ...  # just these
"""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import base64
import datetime as dt
import io
import json
import re
import subprocess
import time
from types import SimpleNamespace

from openai import OpenAI
from PIL import Image, ImageDraw, ImageFont

import wingman as c

W, H = 2560, 1440
LMS = c._lms() or "lms"
llm = OpenAI(base_url=c.LMSTUDIO_URL, api_key="lm-studio", timeout=300)


def font(size):
    try:
        return ImageFont.truetype("segoeui.ttf", size)
    except OSError:
        return ImageFont.load_default()


def page():
    """A portal-like page at real 2560x1440 size, with the box of every named thing on it."""
    img = Image.new("RGB", (W, H), "#ffffff")
    d = ImageDraw.Draw(img)
    boxes = {}
    d.rectangle((0, 0, W, 40), fill="#1b1b1b")
    d.text((16, 10), "Microsoft Azure", fill="white", font=font(16))
    d.text((W - 260, 10), "padraic@contoso.com", fill="white", font=font(14))
    d.rectangle((0, 40, 220, H), fill="#f3f2f1")
    side = ["Overview", "Activity log", "Access control (IAM)", "Tags", "Storage browser", "Data management",
            "Lifecycle management", "Networking", "Access keys", "Diagnostic settings"]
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
    rows = [("stshoebox00", "eastus", "Standard_LRS"), ("stshoebox01", "westeurope", "Standard_GRS"),
            ("stinvoices", "eastus", "Premium_LRS"), ("stlogsarchive", "northeurope", "Standard_LRS"),
            ("stbackup2026", "eastus", "Standard_ZRS"), ("stwebassets", "uksouth", "Standard_LRS")]
    for r, (name, region, sku) in enumerate(rows):
        y = 180 + r * 36
        d.line((250, y + 30, W - 30, y + 30), fill="#edebe9")
        d.text((260, y + 6), f"{name}", fill="#0078d4", font=font(14))
        d.text((520, y + 6), f"{region}", fill="#323130", font=font(14))
        d.text((720, y + 6), f"StorageV2    {sku}", fill="#323130", font=font(14))
    d.rectangle((W - 140, H - 70, W - 30, H - 36), fill="#0078d4")
    d.text((W - 113, H - 63), "Save", fill="white", font=font(15))
    boxes["Save"] = (W - 140, H - 70, W - 30, H - 36)
    small = img.resize((c.SCREEN_WIDTH, round(H * c.SCREEN_WIDTH / W)), Image.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode(), boxes, img, small.size


POINT_QS = [("Where's the button to make a new storage account?", "Create"),
            ("Where do I set up lifecycle rules?", "Lifecycle management"),
            ("Where's the save button?", "Save"),
            ("How do I see the access keys?", "Access keys"),
            ("How do I refresh this list?", "Refresh"),
            ("Where are the firewall and network settings?", "Networking"),
            ("How do I download this list as a spreadsheet?", "Export to CSV"),
            ("Where do I add tags to it?", "Tags")]
READ_QS = [("How many storage accounts are in the list? Just the number.", r"\b(6|six)\b"),
           ("Which storage account is Premium? Just its name.", r"stinvoices"),
           ("Which account is in UK South? Just its name.", r"stwebassets"),
           ("Which accounts use zone-redundant storage? Just the name.", r"stbackup2026")]


def ask(model: str, question: str, image: str):
    """One question as Wingman asks it (its local system prompt, pointing on). Returns (reply, first word s, total s, thinking chars)."""
    system = c.SYSTEM_PROMPT.format(today=dt.date.today().strftime("%A %d %B %Y"), done=c.DONE_MARK, name=c.NAME,
                                    pointing=c.LOCAL_POINTING, memory="")
    t0 = time.time()
    first, text, thinking = None, "", 0
    # Thinking off: newer Qwen models otherwise think for seconds before each reply (too slow for voice).
    stream = llm.chat.completions.create(model=model, max_tokens=1500, temperature=0.7, top_p=0.8, stream=True,
                                         extra_body={"reasoning_effort": "none"}, messages=[
        {"role": "system", "content": system},
        {"role": "user", "content": [{"type": "text", "text": question},
                                     {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}}]}])
    for chunk in stream:
        if not chunk.choices:
            continue
        delta = chunk.choices[0].delta
        thinking += len(getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None) or "")
        if delta.content:
            if first is None and delta.content.strip():
                first = time.time() - t0
            text += delta.content
    text = re.sub(r"(?s)<think>.*?</think>", "", text).strip()
    return text, first or (time.time() - t0), time.time() - t0, thinking


def load(model: str) -> float | None:
    subprocess.run([LMS, "unload", "--all"], capture_output=True)
    t = time.time()
    r = subprocess.run([LMS, "load", model, "--context-length", str(c.LOCAL_CONTEXT), "--parallel", "1", "-y"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        # lms can give up waiting on a big model that then finishes loading anyway: believe `lms ps`.
        loaded = subprocess.run([LMS, "ps", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        if f'"{model}"' not in (loaded or ""):
            print(f"  couldn't load: {(r.stderr or r.stdout).strip()[-300:]}")
            return None
        print("  (lms reported an error, but the model did load)")
    return time.time() - t


def bench(model: str, image, boxes, full, size) -> dict:
    print(f"\n=== {model}")
    secs = load(model)
    if secs is None:
        return {"model": model, "error": "load failed"}
    print(f"  loaded in {secs:.0f}s")
    shot = c.Shot(0, 0, W, H, size[0], size[1], full)
    app = SimpleNamespace(llm=llm, local_model=model)
    locate = lambda b64, w, h, label: c.Wingman._locate_local(app, b64, w, h, label)
    res = {"model": model, "load_s": round(secs), "point": 0, "point_close": 0, "point_if_pixels": 0, "read": 0,
           "first_word": [], "reply": [], "thinking": 0}
    for q, target in POINT_QS:
        try:
            reply, first, total, think = ask(model, q, image)
        except Exception as e:
            print(f"  ERROR {q!r}: {e!r}")
            continue
        res["first_word"].append(first); res["reply"].append(total); res["thinking"] += think
        pts = []
        "".join(c.split_points(iter([reply]), pts.append))
        x0, y0, x1, y1 = boxes[target]
        on = lambda px, py: x0 - 6 <= px <= x1 + 6 and y0 - 6 <= py <= y1 + 6
        if not pts:
            print(f"  no point  {target:22s} said: {c.clean_for_speech(reply)[:90]}")
            continue
        sx, sy = shot.to_screen(*pts[0][:2], normalized=True)
        px, py = shot.to_screen(*pts[0][:2], normalized=False)  # in case it answered in image pixels
        res["point"] += on(sx, sy)
        res["point_if_pixels"] += on(px, py)
        better = c.refine_point(shot, sx, sy, pts[0][2], locate) or (sx, sy)
        res["point_close"] += on(*better)
        print(f"  {'hit ' if on(sx, sy) else 'MISS'} -> close-up {'hit ' if on(*better) else 'MISS'}  {target:22s} {total:5.1f}s")
    for q, pattern in READ_QS:
        try:
            reply, first, total, think = ask(model, q, image)
        except Exception as e:
            print(f"  ERROR {q!r}: {e!r}")
            continue
        res["first_word"].append(first); res["reply"].append(total); res["thinking"] += think
        ok = bool(re.search(pattern, reply, re.I))
        res["read"] += ok
        print(f"  {'right' if ok else 'WRONG'} {q[:45]:45s} -> {c.clean_for_speech(reply)[:60]}")
    return res


def main():
    models = sys.argv[1:]
    listed = json.loads(subprocess.run([LMS, "ls", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or "[]")
    if not models:
        seen = set()
        # Vision models, skipping re-uploads of the same weights (the publisher's own copy first).
        for m in sorted(listed, key=lambda m: "/" not in m.get("modelKey", "") or "huihui" in m.get("modelKey", "")):
            key = m.get("modelKey", "")
            base = key.split("/")[-1].replace("huihui-", "").replace("-abliterated", "")
            if m.get("vision") and base not in seen:
                seen.add(base)
                models.append(key)
    before = [m.get("modelKey") or m.get("identifier") for m in
              json.loads(subprocess.run([LMS, "ps", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout or "[]")]
    image, boxes, full, size = page()
    results = []
    try:
        for m in models:
            results.append(bench(m, image, boxes, full, size))
    finally:
        if before:
            print(f"\nputting back {before[0]}...")
            load(before[0])
    print(f"\n{'model':32s} {'point':>6s} {'+close':>7s} {'read':>5s} {'1st word':>9s} {'reply':>6s} {'load':>5s}  thinks?")
    for r in results:
        if "error" in r:
            print(f"{r['model']:32s} {r['error']}")
            continue
        med = lambda xs: sorted(xs)[len(xs) // 2] if xs else 0
        pix = "  (answers in pixels?)" if r["point_if_pixels"] > r["point"] else ""
        print(f"{r['model']:32s} {r['point']:>4d}/8 {r['point_close']:>5d}/8 {r['read']:>3d}/4 {med(r['first_word']):>8.1f}s"
              f" {med(r['reply']):>5.1f}s {r['load_s']:>4d}s  {'yes' if r['thinking'] else 'no'}{pix}")


if __name__ == "__main__":
    main()
