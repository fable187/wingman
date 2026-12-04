r"""Which model is good enough for follow-along checks? Test them on your own screens.

A follow-along check runs every time your screen changes while Wingman is following you, and most
of the time the right answer is to stay quiet (WAIT). That decision doesn't need the smartest
model, so this compares cheaper ones (Claude Haiku, local models in LM Studio) on real checks.

1. Capture: add  set WINGMAN_CAPTURE=on  to local.bat and use Wingman normally for a while. Each
   follow-along check saves its screenshot, what the brain was told, and what it did, to bench\.
   It stops at 300. These stay on this PC; turn capture off again when you have enough (40+).
2. Label:   uv run python tools\watch_bench.py label
   A window shows each screenshot with the step it was waiting on. Press W if it should have
   stayed quiet, S if it should have said something, D to delete a screenshot you'd rather not keep.
3. Run:     uv run python tools\watch_bench.py run claude:claude-haiku-5-5 local:qwen/qwen3-vl-8b
   Each model gets exactly what Wingman would have sent and the result is compared with your
   labels. Claude runs cost money (the total is printed); local ones need LM Studio running.
   --width 1024 tries smaller screenshots; --limit 20 runs on fewer.

Other commands:  status  (how many captured and labelled)   clear  (delete everything in bench\)
"""

from __future__ import annotations

import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_SESSION_LOG", "off"); os.environ.setdefault("WINGMAN_MEMORY", "off")

import argparse
import base64
import csv
import datetime as dt
import io
import json
import re
import shutil
import statistics
import time
from pathlib import Path

from PIL import Image

import wingman as w

BENCH = w.CAPTURE_DIR
LABELS = {"w": "wait", "s": "speak"}


def samples(labelled_only: bool = False) -> list[tuple[Path, dict]]:
    out = []
    for js in sorted(BENCH.glob("*.json")) if BENCH.exists() else []:
        if not js.with_suffix(".jpg").exists():
            continue
        data = json.loads(js.read_text(encoding="utf-8"))
        if labelled_only and data.get("label") not in LABELS.values():
            continue
        out.append((js, data))
    return out


def last_step(data: dict) -> str:
    return next((m["content"] for m in reversed(data.get("history", [])) if m["role"] == "assistant"), "")


# ---------------------------------------------------------------- status / clear
def status() -> None:
    all_ = samples()
    labelled = [d for _, d in all_ if d.get("label") in LABELS.values()]
    speak = sum(d["label"] == "speak" for d in labelled)
    print(f"{len(all_)} captured in {BENCH}, {len(labelled)} labelled "
          f"({speak} should speak, {len(labelled) - speak} should stay quiet)")


def clear() -> None:
    if not BENCH.exists():
        print("Nothing to delete.")
        return
    if input(f"Delete everything in {BENCH}, screenshots and labels? [y/N] ").strip().lower() == "y":
        shutil.rmtree(BENCH)
        print("Deleted.")


# ---------------------------------------------------------------- label
def label() -> None:
    import tkinter as tk
    from PIL import ImageTk

    items = samples()
    if not items:
        print(f"Nothing captured yet. Set WINGMAN_CAPTURE=on in local.bat and use Wingman for a while. ({BENCH})")
        return
    pos = next((i for i, (_, d) in enumerate(items) if d.get("label") not in LABELS.values()), 0)

    root = tk.Tk()
    root.title("Wingman: label follow-along checks")
    root.configure(bg="#1e1f22")
    pic = tk.Label(root, bg="#1e1f22")
    pic.pack(padx=8, pady=8)
    info = tk.Label(root, bg="#1e1f22", fg="#e6e6e6", justify="left", anchor="w", wraplength=1150, font=("Segoe UI", 11))
    info.pack(fill="x", padx=12)
    keys = tk.Label(root, bg="#1e1f22", fg="#9a9ca3", font=("Segoe UI", 10),
                    text="W = should have stayed quiet    S = should have spoken    D = delete    "
                         "Left/Right = back/skip    Esc = done")
    keys.pack(pady=(4, 10))
    state = {"img": None}

    def show() -> None:
        if not items:
            root.destroy()
            return
        js, data = items[pos]
        img = Image.open(js.with_suffix(".jpg"))
        img.thumbnail((1180, 640))
        state["img"] = ImageTk.PhotoImage(img)
        pic.configure(image=state["img"])
        said = data.get("said") or ""
        done = sum(d.get("label") in LABELS.values() for _, d in items)
        info.configure(text=(
            f"{pos + 1} of {len(items)}  ({done} labelled)   {data.get('time', '')}   mode: {data.get('mode', '')}"
            f"   current label: {data.get('label', '-')}\n\n"
            f"Step it was waiting on: {last_step(data)[:400] or '(none)'}\n\n"
            f"{data.get('brain', 'Brain')} " + (f"said: {said[:400]}" if said else "stayed quiet")))

    def move(step: int) -> None:
        nonlocal pos
        pos = max(0, min(len(items) - 1, pos + step))
        show()

    def mark(key: str) -> None:
        js, data = items[pos]
        data["label"] = LABELS[key]
        js.write_text(json.dumps(data, indent=1), encoding="utf-8")
        if pos == len(items) - 1:
            show()
            print("All done. Next: uv run python tools\\watch_bench.py run claude:claude-haiku-5-5 ...")
        else:
            move(1)

    def delete() -> None:
        nonlocal pos
        js, _ = items.pop(pos)
        js.unlink(missing_ok=True)
        js.with_suffix(".jpg").unlink(missing_ok=True)
        pos = min(pos, len(items) - 1)
        show()

    root.bind("<Key-w>", lambda e: mark("w"))
    root.bind("<Key-s>", lambda e: mark("s"))
    root.bind("<Key-d>", lambda e: delete())
    root.bind("<Left>", lambda e: move(-1))
    root.bind("<Right>", lambda e: move(1))
    root.bind("<Escape>", lambda e: root.destroy())
    show()
    root.mainloop()
    status()


# ---------------------------------------------------------------- run
def load_image(js: Path, width: int | None) -> str:
    raw = js.with_suffix(".jpg").read_bytes()
    if width:
        img = Image.open(io.BytesIO(raw))
        if img.width > width:
            img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=85)
            raw = buf.getvalue()
    return base64.b64encode(raw).decode()


def decide(pieces, last: str) -> tuple[bool, str, float]:
    """Consume a reply stream the way Wingman does: it decides on the first sentence.
    Returns (stayed quiet?, full spoken text, seconds until the decision)."""
    t0 = time.time()
    spoken = ""
    decided_at = None
    # Points and commands for the chat panel aren't spoken.
    gen = w.split_shows(w.split_points(pieces, lambda _p: None), lambda _text: None)
    try:
        while True:
            spoken += next(gen)
            if decided_at is None and (re.search(r"[.!?](\s|$)", spoken) or len(spoken) > 120):
                decided_at = time.time() - t0
    except StopIteration:
        pass
    if decided_at is None:
        decided_at = time.time() - t0
    head = re.split(r"(?<=[.!?])\s", spoken.strip(), maxsplit=1)[0] if spoken.strip() else ""
    quiet = not head or w.is_wait(head) or bool(last and w.repeats(head, last))
    return quiet, spoken.strip(), decided_at


def claude_runner(model: str):
    from claude_brain import ClaudeBrain
    from costs import price

    brain = ClaudeBrain(model=model, watch_model=model, note_model=model, gate="")  # each model judged on its own
    spent: list[float] = []
    brain.on_usage = lambda kind, m, u: spent.append(price(m, u) or 0.0)

    def run(data: dict, image: str):
        spent.clear()
        pieces = brain.stream(data.get("history", []), w.CLAUDE_WATCH_TEXT, image, w.DONE_MARK,
                              still_current=lambda: True, memory=data.get("memory_text", ""),
                              mode=data.get("mode_text", ""), watch=True)
        quiet, text, secs = decide(pieces, last_step(data))
        return quiet, text, secs, sum(spent)

    return run


def local_runner(model: str):
    from openai import OpenAI

    llm = OpenAI(base_url=w.LMSTUDIO_URL, api_key="lm-studio")
    # Load the model before timing anything (LM Studio loads it on first use).
    llm.chat.completions.create(model=model, max_tokens=1, messages=[{"role": "user", "content": "hi"}])

    def run(data: dict, image: str):
        system = w.SYSTEM_PROMPT.format(
            today=dt.date.today().strftime("%A %d %B %Y"), done=w.DONE_MARK, name=w.NAME,
            pointing=w.LOCAL_POINTING if w.POINTING else "",
            memory="\n\n".join(t for t in (data.get("mode_text", ""), data.get("memory_text", "")) if t))
        messages = [{"role": "system", "content": system}, *data.get("history", []), {"role": "user", "content": [
            {"type": "text", "text": w.WATCH_PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
        ]}]

        def pieces():
            # Same settings as Wingman's local brain (web tools left out: checks rarely search).
            for chunk in llm.chat.completions.create(
                    model=model, messages=messages, temperature=0.7, top_p=0.8, presence_penalty=1.0,
                    extra_body={"top_k": 20, "repeat_penalty": 1.05}, max_tokens=300, stream=True):
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content

        quiet, text, secs = decide(pieces(), last_step(data))
        return quiet, text, secs, 0.0

    return run


def run(specs: list[str], width: int | None, limit: int | None, yes: bool) -> None:
    items = samples(labelled_only=True)[:limit]
    if not items:
        print("No labelled checks yet. Capture some, then run: uv run python tools\\watch_bench.py label")
        return
    paid = [s for s in specs if s.startswith("claude:")]
    if paid and not yes:
        answer = input(f"{len(items)} checks x {len(paid)} Claude model(s) = {len(items) * len(paid)} paid API calls. Go? [y/N] ")
        if answer.strip().lower() != "y":
            return
    BENCH.mkdir(exist_ok=True)
    out_path = BENCH / f"results-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    summary = []
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(["model", "check", "label", "result", "correct", "decide_seconds", "dollars", "said"])
        for spec in specs:
            kind, _, model = spec.partition(":")
            if kind not in ("claude", "local") or not model:
                print(f"Skipping {spec!r}: use claude:<model> or local:<LM Studio model>")
                continue
            print(f"\n{spec}" + (f" at {width}px" if width else ""))
            try:
                runner = claude_runner(model) if kind == "claude" else local_runner(model)
            except Exception as e:
                print(f"  can't start: {e}")
                continue
            right = false_speak = missed = errors = 0
            times, dollars = [], 0.0
            for js, data in items:
                try:
                    quiet, text, secs, cost = runner(data, load_image(js, width))
                except Exception as e:
                    errors += 1
                    print(f"  {js.stem}: error {e}")
                    continue
                result = "wait" if quiet else "speak"
                ok = result == data["label"]
                right += ok
                false_speak += result == "speak" and data["label"] == "wait"
                missed += result == "wait" and data["label"] == "speak"
                times.append(secs)
                dollars += cost
                out.writerow([spec, js.stem, data["label"], result, int(ok), f"{secs:.2f}", f"{cost:.5f}", text])
                f.flush()
                print(f"  {js.stem}: {'ok   ' if ok else 'WRONG'} wanted {data['label']:<5} got {result:<5} "
                      f"{secs:4.1f}s  {text[:70]}")
            n = len(times)
            if n:
                summary.append((spec, right, n, false_speak, missed, statistics.median(times), dollars / n, errors))
    if not summary:
        return
    print(f"\n{'model':<34} {'right':>9} {'spoke, should wait':>19} {'quiet, should speak':>20} {'decides in':>11} {'$/check':>9}")
    for spec, right, n, fs, ms, med, per, errors in summary:
        err = f"  ({errors} errors)" if errors else ""
        print(f"{spec:<34} {right:>3}/{n:<3} {right / n:>4.0%} {fs:>19} {ms:>20} {med:>10.1f}s {per:>9.4f}{err}")
    print(f"\n'Quiet, should speak' is the costly mistake: you'd do a step and hear nothing back.\n"
          f"This only scores the speak-or-wait decision. What each model said is in {out_path}")


def main() -> None:
    p = argparse.ArgumentParser(description="Compare models on your captured follow-along checks.",
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("label")
    sub.add_parser("clear")
    r = sub.add_parser("run")
    r.add_argument("models", nargs="+", help="claude:claude-haiku-5-5, local:qwen/qwen3-vl-8b, ...")
    r.add_argument("--width", type=int, help="shrink screenshots to this width first, e.g. 1024")
    r.add_argument("--limit", type=int, help="only use this many labelled checks")
    r.add_argument("--yes", action="store_true", help="don't ask before making paid Claude calls")
    a = p.parse_args()
    if a.cmd == "status":
        status()
    elif a.cmd == "label":
        label()
    elif a.cmd == "clear":
        clear()
    else:
        run(a.models, a.width, a.limit, a.yes)


if __name__ == "__main__":
    main()
