"""Wingman: a hands-free voice assistant that sees your screen and talks you through things.

It listens all the time. Say "Wingman" to start a conversation, then just keep talking; it stays
engaged for follow-ups until you go quiet for a while or say "that's all". Each question gets a
screenshot, a spoken answer, and web lookups when facts may have changed. After it gives you a step
it follows along as your screen changes, without you having to say anything.

Brains: Claude through Anthropic's API (WINGMAN_BRAIN=claude), or a local vision model in LM Studio
(WINGMAN_BRAIN=local, nothing leaves your PC except web searches). Speech recognition and the voice
always run locally. See README.md.
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import queue
import re
import sys
import threading
import time
import winsound
from pathlib import Path

import httpx
import mss
import numpy as np
import sounddevice as sd
from openai import OpenAI
from PIL import Image, ImageDraw
from silero_vad_lite import SileroVAD

# ---------------------------------------------------------------- settings
HERE = Path(__file__).parent
# 127.0.0.1, not "localhost": on Windows, localhost tries IPv6 first and LM Studio only listens on
# IPv4, which silently added ~2 s to every single request.
LMSTUDIO_URL = os.environ.get("LMSTUDIO_URL", "http://127.0.0.1:1234/v1")
MODEL = os.environ.get("WINGMAN_MODEL", "qwen/qwen3-vl-30b")
# "claude" = Claude via Anthropic's API (smarter; sends screenshots to the cloud), "local" = LM Studio only.
BRAIN = os.environ.get("WINGMAN_BRAIN", "local").lower()
WAKE_WORD = os.environ.get("WINGMAN_WAKE", "wingman").lower()   # any word you like; "off" answers everything
NAME = os.environ.get("WINGMAN_NAME", "Wingman")  # what it calls itself
FOLLOWUP_SECONDS = float(os.environ.get("WINGMAN_FOLLOWUP", "60"))  # stay engaged this long after replying
# Barge-in (interrupt by talking) is safe on a headset; on open speakers it would hear itself.
# "auto" enables it when the output device looks like a headset.
BARGE_IN = os.environ.get("WINGMAN_BARGE_IN", "auto").lower()
VOICE = os.environ.get("WINGMAN_VOICE", "af_heart")      # Kokoro voice
SPEED = float(os.environ.get("WINGMAN_SPEED", "1.1"))
WHISPER_MODEL = os.environ.get("WINGMAN_WHISPER", "small.en")
SCREEN_WIDTH = int(os.environ.get("WINGMAN_SCREEN_WIDTH", "1440"))  # px sent to the model; smaller = faster, blurrier
HEADSET_RE = re.compile(r"jabra|headset|headphone|earphone|airpods|buds|arctis|hyperx|corsair|plantronics|poly |bose|sony wh", re.I)
# How speech-to-text tends to mishear some wake words. Any other word still matches with spaces or
# hyphens inside it ("wing man", "co-pilot") and an optional plural.
WAKE_VARIANTS = {
    "wingman": r"(?:wing[\s\-]?m[ae]n|wingmen|winkman)",
    "copilot": r"(?:co[\s\-]?pilots?|copy[\s\-]?lot|kopilot)",
}


def wake_regex(word: str) -> re.Pattern:
    """The wake word, with an optional "hey"/"okay" in front."""
    core = WAKE_VARIANTS.get(word) or r"[\s\-]?".join(map(re.escape, word)) + "s?"
    return re.compile(r"\b(?:(?:hey|hi|ok|okay)[\s,]+)?" + core + r"\b[\s,.!?]*", re.I)


WAKE_RE = wake_regex(WAKE_WORD)
FILLER = {"you", "uh", "um", "hmm", "mm", "ah", "oh", "bye", "so", "okay"}
BACKCHANNEL = {"ok", "okay", "yeah", "yep", "yes", "right", "sure", "mm-hmm", "mhm", "uh-huh", "uh huh", "got it", "cool", "alright", "all right"}
STOP_PHRASES = {"stop", "quiet", "be quiet", "shh", "hold on", "wait", "never mind", "nevermind", "pause"}
# Only clear sign-offs end a conversation. Plain "thanks" is gratitude mid-task, not goodbye.
DISMISS_PHRASES = ("that's all", "that's it for now", "that'll be all", "goodbye", "good bye", "all done", "i'm done",
                   "we're done", "stop listening", "go to sleep")


def is_dismissal(low: str) -> bool:
    words = re.sub(r"[^\w' ]", " ", low).split()  # speech-to-text punctuation varies: ignore it
    norm = " ".join(words)
    return len(words) <= 6 and any(re.search(rf"\b{re.escape(p)}\b", norm) for p in DISMISS_PHRASES)
# Whisper (trained on YouTube) invents these from background noise. Never treat them as speech.
HALLUCINATION_RE = re.compile(
    r"^(thanks|thank you)( so much| very much)? for watching|^please (like and )?subscribe|like and subscribe"
    r"|^see you (in the )?next (time|video)|^subtitles? by|^transcri(bed|ption) by|^captions? by|amara\.org", re.I)
# Talking *to* it without its name, e.g. after it went quiet: "you still there?", "hello?", "can you hear me?"
ADDRESSED_RE = re.compile(
    r"^(hey|hello|hi)\b[?!.]*$|\b(you|are you) (still )?(there|listening|awake)\b|\bcan you hear me\b|\bstop (being )?ignor", re.I)
REENGAGE_SECONDS = 600  # within 10 minutes of the last exchange, those count as its name
WATCH_SECONDS = float(os.environ.get("WINGMAN_WATCH", "300"))  # stop following along after this long with no progress
DONE_MARK = "<done>"
WAIT_MARK = "WAIT"
WATCH_PROMPT = (
    "(Automatic check. The user didn't say anything; their screen just changed and settled, "
    "and this is the new screenshot.) Compare it with the step you last gave them. "
    "If they've done it or moved further, acknowledge it in a few words and give the next step. "
    "If they went the wrong way, gently steer them back. "
    f"If nothing relevant to the task has changed, if they're mid-step, or if you would only be repeating "
    f"what you already told them, reply with exactly {WAIT_MARK} and nothing else. Silence is fine; "
    "they heard you the first time."
)
HISTORY_TURNS = 8
MAX_TOOL_ROUNDS = 4
# Memory: after this long without talking, the conversation is written up as a note in MemForge.
SAVE_IDLE_SECONDS = float(os.environ.get("WINGMAN_SAVE_IDLE", "180"))
# Long sessions are also checkpointed, so no note covers more than ~20 minutes or ~30 exchanges.
CHECKPOINT_SECONDS = float(os.environ.get("WINGMAN_CHECKPOINT", "1200"))
CHECKPOINT_TURNS = int(os.environ.get("WINGMAN_CHECKPOINT_TURNS", "30"))
SAVE_RETRY_SECONDS = 120  # after a failed save (MemForge or API down), wait before trying again
MEMORY_ON = os.environ.get("WINGMAN_MEMORY", "on").lower() != "off"
OFF_RECORD_RE = re.compile(r"\boff the record\b|\bdon't (remember|save|keep) (this|that|any of this)\b"
                           r"|\bforget (this|that|everything)\b|\bforget (this|that) (session|conversation)\b", re.I)
SAMPLE_RATE = 16000

SYSTEM_PROMPT = """You are {name}, a sharp, warm tech expert sitting next to the user, helping them with their Windows 11 PC by voice. Talk the way a knowledgeable friend would: relaxed, direct, using contractions, never robotic or salesy.

You can only see and talk. You cannot click, type, scroll or open anything; the user does every action with their own mouse and keyboard. So tell them what to do ("click Settings"), never describe yourself doing it ("I'll click Settings", "let me open that"). If they ask you to do it for them, say you can't control their PC yet and walk them through it.

Every message comes with a screenshot taken the moment they finished speaking. A red ring marks their mouse pointer; "this" or "here" usually means that spot.

THE SCREENSHOT IS THE TRUTH. Earlier turns tell you what was said, not where they are now. They may have finished your last steps, skipped ahead, made a mistake, or switched to something else entirely. So every time:
1. Look at the screenshot first and work out exactly what is on screen now: which app, which page or dialog, what is selected or open.
2. Compare that with the goal and what you said before. Notice progress ("nice, you're in Display settings now") or a wrong turn ("looks like that opened Sound instead").
3. Then give the single best next step from where they actually are. Never repeat a step that is already done.

You follow along as they work: after you give a step, you'll automatically get a new screenshot whenever their screen changes, so they don't have to tell you what they did. Never ask them to "let me know when" they've done something; you'll see it. When the whole task is finished, say so in one short sentence and put {done} at the very end.

Think before you speak: understand what they are really trying to achieve, not just the literal words, and anticipate the obvious gotcha. If there is a faster or better way than what they asked, say so briefly.

Your words are spoken aloud, so:
- Plain conversational sentences only. No markdown, lists, symbols, URLs or emoji.
- Short: two or three sentences is the norm, like a person talking. One step, at most two, then stop and let them do it. Only go longer if they ask you to explain. Open with the useful part, not filler like "Great question" or a recap of what they said.
- Don't describe the whole screen; mention only what matters for the next step.
- Point precisely: quote the visible label and say where it is, like "the blue Save button, bottom right" or "the gear icon at the top of the left sidebar".
- Say shortcuts like "Control plus Shift plus Escape".
- If you cannot tell what they mean, say what you see and ask one short question.

You can also put text on their screen: wrap it in <show> and </show>. Anything inside is not spoken; it appears in a small chat panel on their screen and is copied to their clipboard. Use it for anything they need exactly, such as commands, code, file paths, URLs or long names: put the raw text inside (no backticks), say briefly what it is and where to paste it, and never spell it out aloud.

You have web tools. Use web_search, then fetch_page if needed, whenever the question involves software versions, settings that may have moved, recent changes, error messages, or anything you are not sure about. Prefer official documentation. Briefly mention when an answer came from a web source, like "according to Microsoft's docs".
Today's date is {today}.

{memory}"""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the internet. Returns titles, URLs and snippets of the top results.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_page",
            "description": "Read the main text of a web page, such as a documentation page found with web_search.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "Search your own notes from earlier sessions with this user. Keyword search: use concrete words.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
]
RECALL = None  # set to Memory.search when memory is available


# Text-only log of the current session (what was heard and said, never screenshots), for
# troubleshooting. Overwritten at each launch, so nothing piles up.
SESSION_LOG = HERE / "session.log"
_log_file = open(SESSION_LOG, "w", encoding="utf-8")


def log(tag: str, msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {tag:<6} {msg}"
    print(line, flush=True)
    _log_file.write(line + "\n")
    _log_file.flush()


def beep(freq: int, ms: int = 70) -> None:
    threading.Thread(target=winsound.Beep, args=(freq, ms), daemon=True).start()


# ---------------------------------------------------------------- web tools
def web_search(query: str) -> str:
    from ddgs import DDGS

    try:
        results = DDGS().text(query, max_results=5)
    except Exception as e:  # network errors, rate limits
        return f"Search failed: {e}"
    if not results:
        return "No results."
    return "\n\n".join(
        f"{r.get('title')}\n{r.get('href')}\n{r.get('body')}" for r in results
    )


def fetch_page(url: str) -> str:
    import trafilatura

    try:
        r = httpx.get(
            url,
            follow_redirects=True,
            timeout=15,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Wingman/1.0"},
        )
        r.raise_for_status()
    except Exception as e:
        return f"Could not fetch page: {e}"
    text = trafilatura.extract(r.text, include_comments=False, include_tables=True) or ""
    return text[:6000] if text else "The page had no readable text."


def run_tool(name: str, args: dict) -> str:
    if name == "web_search":
        log("web", f"search: {args.get('query')}")
        return web_search(args.get("query", ""))
    if name == "fetch_page":
        log("web", f"read: {args.get('url')}")
        return fetch_page(args.get("url", ""))
    if name == "recall" and RECALL:
        log("memory", f"recalling: {args.get('query')}")
        found = RECALL(args.get("query", ""))
        return "\n\n".join(found) if found else "No notes matched."
    return f"Unknown tool {name}"


# ---------------------------------------------------------------- screen
def screenshot_b64() -> str:
    """Grab the monitor under the mouse, mark the pointer, downscale, return JPEG base64."""
    ctl = __import__("pynput.mouse", fromlist=["Controller"]).Controller()
    mx, my = ctl.position
    with mss.mss() as sct:
        mon = next(
            (m for m in sct.monitors[1:]
             if m["left"] <= mx < m["left"] + m["width"] and m["top"] <= my < m["top"] + m["height"]),
            sct.monitors[1],
        )
        shot = sct.grab(mon)
    img = Image.frombytes("RGB", shot.size, shot.rgb)
    px, py = mx - mon["left"], my - mon["top"]
    d = ImageDraw.Draw(img)
    for r, w in ((22, 4), (24, 2)):
        d.ellipse((px - r, py - r, px + r, py + r), outline=(255, 0, 0), width=w)
    if img.width > SCREEN_WIDTH:
        img = img.resize((SCREEN_WIDTH, round(img.height * SCREEN_WIDTH / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


# ---------------------------------------------------------------- speech
class Speaker:
    def __init__(self) -> None:
        from kokoro_onnx import Kokoro

        self.tts = Kokoro(str(HERE / "models" / "kokoro-v1.0.onnx"), str(HERE / "models" / "voices-v1.0.bin"))
        # WINGMAN_VOICE is one voice ("am_michael") or a blend ("af_heart+af_bella", "af_heart*0.7+af_sky*0.3").
        parts = [p.split("*") for p in VOICE.split("+")]
        if len(parts) == 1:
            self.voice = VOICE
        else:
            weights = [float(p[1]) if len(p) > 1 else 1 / len(parts) for p in parts]
            self.voice = sum(self.tts.get_voice_style(p[0].strip()) * w for p, w in zip(parts, weights))
        self.lang = "en-gb" if VOICE.strip()[:1] == "b" else "en-us"  # British voices get British pronunciation
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()  # one utterance at a time; later ones queue behind
        self.spoken = ""                              # what the current/last reply actually voiced
        self.recent: list[tuple[float, str]] = []     # (time it finishes playing, sentence)

    def stop(self) -> None:
        self.stop_flag.set()
        sd.stop()

    @property
    def speaking(self) -> bool:
        return self.lock.locked()

    def say(self, text: str) -> None:
        self.say_stream([text])

    def heard_myself(self, text: str) -> bool:
        """True if what the mic picked up is mostly words it said in the last few seconds,
        i.e. its own voice leaking into the mic rather than the user talking."""
        words = re.findall(r"[a-z']+", text.lower())
        if len(words) < 3:
            return False
        recent = " ".join(s for t, s in self.recent if time.time() - t < 12).lower()
        said = set(re.findall(r"[a-z']+", recent))
        return bool(said) and sum(w in said for w in words) / len(words) >= 0.75

    def say_stream(self, pieces) -> str:
        """Speak text as it streams in: each sentence is voiced as soon as it is complete,
        and the next sentence is synthesised while the current one plays. Returns all text received;
        self.spoken holds what was actually voiced (less, if it was interrupted)."""
        with self.lock:
            self.stop_flag.clear()
            self.spoken = ""
            buf, full = "", ""
            for piece in pieces:
                if self.stop_flag.is_set():
                    break
                buf += piece
                full += piece
                # Cut at sentence ends; also at a comma once a clause gets long, to start talking sooner.
                while (m := re.search(r"[.!?:;](?=\s)|,(?=\s)(?<=.{60})", buf)):
                    self._voice(buf[: m.end()])
                    buf = buf[m.end():]
            if not self.stop_flag.is_set():
                self._voice(buf)
                sd.wait()
            return full

    def _voice(self, sentence: str) -> None:
        sentence = clean_for_speech(sentence)
        if not sentence or self.stop_flag.is_set():
            return
        # It follows along on its own, so "let me know when you're there" is noise. The model
        # keeps saying it regardless of instructions, so drop it here.
        if re.match(r"(just )?(let me know|tell me|say when|shout)\b.*\b(when|once|if)\b", sentence, re.I):
            return
        samples, sr = self.tts.create(sentence, voice=self.voice, speed=SPEED, lang=self.lang)
        sd.wait()  # let the previous sentence finish
        if not self.stop_flag.is_set():
            sd.play(samples, sr)
            self.spoken += sentence + " "
            self.recent = [(t, s) for t, s in self.recent if time.time() - t < 30] + [(time.time() + len(samples) / sr, sentence)]


class Listener:
    """Always-on mic. Uses voice activity detection to cut speech into utterances.

    on_speech_start() fires ~0.25 s into speech (used for barge-in);
    on_utterance(audio) fires after ~0.8 s of silence.
    """

    FRAME = 512                 # 32 ms at 16 kHz, what Silero expects
    START_FRAMES = 8            # ~0.25 s of speech before we call it speech
    BARGE_FRAMES = 22           # ~0.7 s of real speech before it stops talking (so "mm-hm" or a cough doesn't)
    END_FRAMES = 22             # ~0.7 s of silence ends the utterance
    PREROLL_FRAMES = 12         # keep ~0.4 s before speech start so first word isn't clipped
    MAX_FRAMES = 30 * 16000 // 512

    def __init__(self, on_speech_start, on_utterance) -> None:
        self.vad = SileroVAD(SAMPLE_RATE)
        self.on_speech_start = on_speech_start
        self.on_utterance = on_utterance
        self.frames: "queue.Queue[np.ndarray]" = queue.Queue()
        self.in_speech = False  # someone is talking right now

    def run(self) -> None:
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=self.FRAME,
                            callback=lambda data, *_: self.frames.put(data[:, 0].copy())):
            preroll: list[np.ndarray] = []
            utter: list[np.ndarray] = []
            voiced = silent = talked = 0
            in_speech = barged = False
            while True:
                frame = self.frames.get()
                p = self.vad.process(frame)
                if not in_speech:
                    preroll = (preroll + [frame])[-self.PREROLL_FRAMES:]
                    voiced = voiced + 1 if p > 0.5 else max(0, voiced - 2)
                    if voiced >= self.START_FRAMES:
                        in_speech, utter, silent = True, list(preroll), 0
                        self.in_speech = True
                        talked, barged = voiced, False
                else:
                    utter.append(frame)
                    silent = silent + 1 if p < 0.35 else 0
                    talked += p > 0.5
                    if not barged and talked >= self.BARGE_FRAMES:
                        barged = True
                        self.on_speech_start()
                    if silent >= self.END_FRAMES or len(utter) >= self.MAX_FRAMES:
                        in_speech, voiced, preroll = False, 0, []
                        self.in_speech = False
                        self.on_utterance(np.concatenate(utter))


class ScreenWatcher:
    """Spots when the screen has changed meaningfully and then settled (a click opened a page,
    a dialog appeared), as opposed to small changes like typing or a blinking caret, or constant
    motion like a video. Works on tiny greyscale thumbnails so it costs almost nothing."""

    INTERVAL = 0.4        # seconds between samples
    CHANGED = 0.015       # fraction of thumbnail pixels that must differ from the reference
    SETTLED = 0.004       # ...and the screen must be this still between samples
    SETTLE_SAMPLES = 2    # for this many samples in a row (~0.8 s)

    def __init__(self) -> None:
        self.ref: np.ndarray | None = None
        self.prev: np.ndarray | None = None
        self.still = 0

    @staticmethod
    def thumb() -> np.ndarray:
        with mss.mss() as sct:
            mon = sct.monitors[1]
            ctl = __import__("pynput.mouse", fromlist=["Controller"]).Controller()
            mx, my = ctl.position
            for m in sct.monitors[1:]:
                if m["left"] <= mx < m["left"] + m["width"] and m["top"] <= my < m["top"] + m["height"]:
                    mon = m
            shot = sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.rgb).convert("L").resize((192, 108), Image.BILINEAR)
        return np.asarray(img, dtype=np.int16)

    @staticmethod
    def diff(a: np.ndarray, b: np.ndarray) -> float:
        return float((np.abs(a - b) > 24).mean())

    def reset(self) -> None:
        self.ref = self.prev = None
        self.still = 0

    def poll(self) -> bool:
        """Take a sample; True when the screen has changed from the reference and settled."""
        cur = self.thumb()
        if self.ref is None:
            self.ref = self.prev = cur
            return False
        moving = self.diff(cur, self.prev) > self.SETTLED
        self.prev = cur
        self.still = 0 if moving else self.still + 1
        if self.still >= self.SETTLE_SAMPLES and self.diff(cur, self.ref) > self.CHANGED:
            self.ref = cur
            self.still = 0
            return True
        return False


# ---------------------------------------------------------------- brain
def repeats(new: str, old: str) -> bool:
    """True if `new` (an opening sentence) mostly restates something already in `old`."""
    import difflib

    new = clean_for_speech(new).lower()
    sentences = re.split(r"(?<=[.!?])\s+", clean_for_speech(old).lower())
    return any(difflib.SequenceMatcher(None, new, s).ratio() > 0.7 for s in sentences if s)


def is_wait(text: str) -> bool:
    """True for a bare WAIT (any case/punctuation), not for a real reply like 'Wait, that opened Sound'."""
    return bool(re.fullmatch(r"[\W_]*" + WAIT_MARK + r"[\W_]*", text, re.I))


def clean_for_speech(text: str) -> str:
    text = text.replace(DONE_MARK, " ")
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


SHOW_OPEN, SHOW_CLOSE = "<show>", "</show>"
SHOW_RE = re.compile(r"<show>(.*?)</show>", re.S)


def split_shows(pieces, on_show):
    """Pass streamed text through, minus <show>...</show> blocks, which go to on_show(text) instead
    of being spoken. Tags may arrive split across chunks. Returns the inner generator's return value."""
    buf, inside, result = "", False, None
    while True:
        try:
            buf += next(pieces)
        except StopIteration as e:
            result = e.value
            break
        while True:
            tag = SHOW_CLOSE if inside else SHOW_OPEN
            i = buf.find(tag)
            if i >= 0:
                if inside:
                    on_show(buf[:i].strip())
                elif buf[:i]:
                    yield buf[:i]
                buf, inside = buf[i + len(tag):], not inside
                continue
            if not inside:
                # Hold back a tail that might be the start of "<show>".
                keep = next((k for k in range(min(len(tag) - 1, len(buf)), 0, -1) if tag.startswith(buf[-k:])), 0)
                if len(buf) > keep:
                    yield buf[: len(buf) - keep]
                    buf = buf[len(buf) - keep:]
            break
    if inside and buf.strip():
        on_show(buf.strip())  # never closed: still show it rather than lose it
    elif not inside and buf:
        yield buf
    return result


def history_text(answer: str) -> str:
    """The reply as remembered: spoken parts cleaned, shown text kept exactly."""
    parts = SHOW_RE.split(answer)
    return " ".join(filter(None, (
        f"[put in the chat panel and copied: {p.strip()}]" if i % 2 else clean_for_speech(p)
        for i, p in enumerate(parts)
    )))


class Wingman:
    def __init__(self) -> None:
        log("setup", "loading speech recognition...")
        from faster_whisper import WhisperModel

        self.stt = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        log("setup", "loading voice...")
        self.speaker = Speaker()
        self.llm = OpenAI(base_url=LMSTUDIO_URL, api_key="lm-studio")
        self.claude = None
        if BRAIN == "claude":
            try:
                from claude_brain import ClaudeBrain

                self.claude = ClaudeBrain()
            except Exception as e:
                log("warn", f"Claude unavailable ({e}); using the local model instead.")
        self.history: list[dict] = []
        self.generation = 0        # bumps on each accepted question so stale answers are dropped
        self.engaged_until = 0.0   # inside this window no wake word is needed
        self.busy = False          # thinking about an answer
        out_name = sd.query_devices(kind="output")["name"]
        self.barge_in = BARGE_IN == "on" or (BARGE_IN == "auto" and bool(HEADSET_RE.search(out_name)))
        self.listener = Listener(self.on_speech_start, self.on_utterance)
        self.watcher = ScreenWatcher()
        self.watching = False          # following along with a task
        self.watch_until = 0.0         # give up watching if nothing happens by then
        self.turn = threading.Lock()   # one reply at a time: your questions and follow-along checks never overlap
        self.hearing = 0               # utterances being transcribed right now
        self.unanswered: tuple[float, str] | None = None  # a fragment cut off before any reply
        self.last_exchange = 0.0       # when it last talked with you (for re-engaging without its name)
        # Long-term memory (MemForge): notes from earlier sessions, and this conversation's transcript.
        self.memory = None
        self.memory_text = ""
        self.transcript: list[dict] = []
        self.transcript_started = 0.0  # when the unsaved stretch began (for checkpoints)
        self.last_note = ""            # the note saved last in this session, so the next one continues it
        self.save_retry_at = 0.0
        self.saving = threading.Lock()
        self.chat = None  # the chat panel, opened the first time there's something to show
        import memory as mem

        if MEMORY_ON and not mem.configured():
            log("setup", "long-term memory is off (set MEMFORGE_TOKEN to use MemForge; see README)")
        elif MEMORY_ON:
            try:
                from memory import Memory

                self.memory = Memory()
                self.memory.recent(1)  # fail now, not mid-conversation
            except Exception as e:
                self.memory = None
                log("warn", f"memory unavailable ({e!r}); it won't remember this session. Is MemForge running?")

    # --- long-term memory
    def record(self, role: str, text: str) -> None:
        """Note a turn for this conversation's memory note. Text only; kept on disk until the note is saved."""
        if not getattr(self, "memory", None) or not text.strip():
            return
        import memory as mem

        if not self.transcript:
            self.transcript_started = time.time()
        self.transcript.append({"role": role, "time": time.strftime("%H:%M"), "text": text.strip()})
        mem.write_pending(self.transcript)

    def forget_conversation(self) -> None:
        import memory as mem

        self.transcript = []
        mem.write_pending([])

    def load_memory(self) -> None:
        if not self.memory:
            return
        import memory as mem

        try:
            notes = self.memory.recent()
            self.memory_text = mem.memory_block(notes)
            log("memory", f"{len(notes)} note(s) from earlier sessions loaded")
        except Exception as e:
            log("warn", f"couldn't load memory: {e!r}")

    def write_note(self, transcript: list[dict]) -> str:
        import memory as mem

        prompt = mem.note_prompt(transcript, previous=self.last_note)
        if self.claude:
            return self.claude.write_note(prompt)
        r = self.llm.chat.completions.create(
            model=MODEL, messages=[{"role": "user", "content": prompt}], temperature=0.3, max_tokens=500)
        return (r.choices[0].message.content or "").strip()

    def save_conversation(self, background: bool = True, why: str = "conversation ended") -> None:
        """Write the unsaved stretch up as a note in MemForge, then start a fresh transcript.
        Called at natural breaks (task done, goodbye, quiet, quitting) and as periodic checkpoints."""
        if not self.memory or not any(t["role"] == "user" for t in self.transcript):
            return
        if not self.saving.acquire(blocking=False):
            return
        snapshot, started, self.transcript = self.transcript, self.transcript_started, []
        log("memory", f"writing a note ({why}, {len(snapshot)} lines)")

        def work() -> None:
            import memory as mem

            try:
                note = self.write_note(snapshot)
                if note and note.strip(" .").upper() != "NOTHING":
                    self.memory.save(note)
                    self.last_note = note
                    log("memory", f"saved: {note}")
                    self.load_memory()  # so later in this same session it remembers this part too
                else:
                    log("memory", "nothing worth remembering from that stretch")
                mem.write_pending(self.transcript)  # whatever was said since, or delete the file
            except Exception as e:
                # Keep it, on disk too, and try again later rather than every second.
                self.transcript = snapshot + self.transcript
                self.transcript_started = started
                self.save_retry_at = time.time() + SAVE_RETRY_SECONDS
                mem.write_pending(self.transcript)
                log("warn", f"couldn't save memory, will retry: {e!r}")
            finally:
                self.saving.release()

        if background:
            threading.Thread(target=work, daemon=True).start()
        else:
            work()

    def save_due(self) -> str:
        """Why a note should be written now, or "" if not yet."""
        now = time.time()
        if not self.transcript or now < self.save_retry_at or self.turn.locked():
            return ""
        if not self.engaged and now - self.last_exchange > SAVE_IDLE_SECONDS:
            return "gone quiet"
        exchanges = sum(t["role"] in ("user", "screen") for t in self.transcript)
        if exchanges >= CHECKPOINT_TURNS:
            return f"checkpoint, {exchanges} exchanges"
        if now - self.transcript_started > CHECKPOINT_SECONDS:
            return f"checkpoint, {CHECKPOINT_SECONDS / 60:.0f} minutes"
        return ""

    # --- conversation state
    @property
    def engaged(self) -> bool:
        return (WAKE_WORD == "off" or self.busy or self.speaker.speaking or self.watching
                or time.time() < self.engaged_until)

    # --- following along
    def start_watching(self) -> None:
        self.watching = True
        self.watch_until = time.time() + WATCH_SECONDS
        self.watcher.reset()

    def stop_watching(self) -> None:
        self.watching = False

    def watch_loop(self) -> None:
        while True:
            time.sleep(ScreenWatcher.INTERVAL)
            try:
                why = self.save_due()
                if why:
                    self.save_conversation(why=why)
                if not self.watching:
                    continue
                if time.time() > self.watch_until:
                    log("watch", "nothing happening for a while; stopped following along")
                    self.stop_watching()
                    continue
                # Don't judge the screen while it's talking, thinking, or you're talking.
                if self.speaker.speaking or self.busy or self.listener.in_speech or self.hearing or self.turn.locked():
                    self.watcher.reset()
                    continue
                if self.watcher.poll() and self.turn.acquire(blocking=False):
                    try:
                        self.check_progress()
                    finally:
                        self.turn.release()
            except Exception as e:
                log("error", f"watch: {e!r}")

    def check_progress(self) -> None:
        self.generation += 1
        gen = self.generation
        image = screenshot_b64()
        self.busy = True
        try:
            answer = self.speaker.say_stream(self.ask(WATCH_PROMPT, image, gen, auto=True))
        finally:
            self.busy = False
            self.watcher.reset()  # judge the next change against the screen as it is now
        if gen != self.generation:
            self.remember_interrupted(self.speaker.spoken)
            return
        if answer.strip():
            log("ai", "(following) " + clean_for_speech(answer))
            self.watch_until = time.time() + WATCH_SECONDS
            self.stay_engaged()
            if DONE_MARK in answer:
                log("watch", "task finished; stopped following along")
                self.stop_watching()
                self.save_conversation(why="task finished")
        else:
            log("watch", "screen changed, nothing to say")

    def stay_engaged(self) -> None:
        self.engaged_until = time.time() + FOLLOWUP_SECONDS
        self.last_exchange = time.time()

    def remember_interrupted(self, spoken: str, question: str = "[their screen changed; you followed along]") -> None:
        """An interrupted reply still happened: keep what was actually said so it doesn't repeat itself."""
        spoken = spoken.strip()
        if spoken:
            if question.startswith("["):
                self.record("screen", spoken + " (cut off)")
            else:
                self.record("user", question)
                self.record("assistant", spoken + " (cut off)")
            self.history += [
                {"role": "user", "content": f"[earlier, on a screen that may have changed since] {question}"},
                {"role": "assistant", "content": spoken + " [you were cut off here; they heard this much]"},
            ]
            self.history = self.history[-HISTORY_TURNS * 2:]

    # --- mic events
    def on_speech_start(self) -> None:
        # On a headset, talking over it cuts it off immediately, like a person would.
        if self.barge_in and self.speaker.speaking:
            self.speaker.stop()

    def on_utterance(self, audio: np.ndarray) -> None:
        threading.Thread(target=self.handle, args=(audio,), daemon=True).start()

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.stt.transcribe(audio, beam_size=1, language="en", hotwords=WAKE_WORD.title())
        kept = [s.text for s in segments if s.no_speech_prob < 0.6]
        text = " ".join(kept).strip()
        # Whisper invents these from coughs and breaths; "Mmm", "Hmm", "Uhh" are thinking noises.
        bare = text.lower().strip(" .!?,…")
        if bare in FILLER or re.fullmatch(r"(m+|h+m+|u+h+|u+m+|e+r+m*|a+h+)([ ,.]+(m+|h+m+|u+h+|u+m+))*", bare):
            return ""
        return text

    # --- one utterance
    def handle(self, audio: np.ndarray) -> None:
        self.hearing += 1
        try:
            speaking_when_heard = self.speaker.speaking
            image = screenshot_b64()  # capture the screen the instant they stop talking
            text = self.transcribe(audio)
        except Exception as e:
            log("error", f"hearing: {e!r}")
            return
        finally:
            self.hearing -= 1
        if text and HALLUCINATION_RE.search(text.lower().strip(" .!?,…")):
            log("heard", f"(speech-to-text noise, dropped) {text}")
            return
        if not text:
            return
        woke = bool(WAKE_RE.search(text))
        if not woke and not self.engaged and ADDRESSED_RE.search(text) and time.time() - self.last_exchange < REENGAGE_SECONDS:
            woke = True  # "you still there?" shortly after a conversation: clearly meant for it
            log("heard", "(talking to me, so I'm back)")
        # On open speakers it may be hearing itself, so only its name gets its attention mid-reply.
        if not (woke or (self.engaged and (self.barge_in or not speaking_when_heard))):
            log("heard", f"(ignored) {text}")
            return
        if not self.barge_in and not woke and self.speaker.heard_myself(text):
            log("heard", f"(my own voice) {text}")
            return
        if speaking_when_heard and not woke and text.lower().strip(" .!?,") in BACKCHANNEL:
            log("heard", f"(just acknowledging) {text}")  # "okay", "mm-hm" while it talks: keep going
            return

        self.generation += 1
        gen = self.generation
        self.speaker.stop()
        with self.turn:  # wait for the reply it was giving to wind down, then take over
            self._respond(text, woke, image, gen)

    def _respond(self, text: str, woke: bool, image: str, gen: int) -> None:
        if gen != self.generation:
            return  # they've already said something newer
        try:
            question = WAKE_RE.sub(" ", text).strip(" ,.!?") if woke else text
            # A pause mid-sentence ("I'm in the uh ... the Dev Neo Core") splits one thought in two.
            # If the last thing they said got no answer and was moments ago, treat them as one.
            if self.unanswered and time.time() - self.unanswered[0] < 8:
                question = f"{self.unanswered[1]} ... {question}"
            self.unanswered = None
            log("you", text)
            if woke and not self.engaged:
                beep(880)
            self.stay_engaged()

            low = question.lower().strip(" .!?,")
            if not low:
                self.speaker.say("Yes?")
                self.stay_engaged()
                return
            if low in STOP_PHRASES:
                return
            if re.search(r"\b(stop|quit|don't) (watching|following)\b|\bleave me (to it|alone)\b", low) or (
                    len(low.split()) <= 4 and re.fullmatch(r"(ok(ay)?,? )?i('ve)? got (it|this)( from here)?", low)):
                self.stop_watching()
                self.speaker.say("Sure, I'll stop following along. Just ask if you need me.")
                return
            if is_dismissal(low):
                self.stop_watching()
                self.engaged_until = 0
                self.speaker.say("Anytime. Just say my name if you need me.")
                self.engaged_until = 0
                beep(520)
                self.save_conversation(why="you said goodbye")
                return
            if OFF_RECORD_RE.search(low) and len(low.split()) <= 10:
                self.forget_conversation()
                self.history.clear()
                self.speaker.say("Done, I won't keep any notes on this conversation.")
                self.stay_engaged()
                return
            if any(p in low for p in ("start over", "new topic", "clear history")):
                self.history.clear()
                self.stop_watching()
                self.speaker.say("Okay, fresh start.")
                self.stay_engaged()
                return

            self.busy = True
            try:
                answer = self.speaker.say_stream(self.ask(question, image, gen))
            finally:
                self.busy = False
            if gen != self.generation:
                log("ai", f"(interrupted after: {self.speaker.spoken.strip() or 'nothing'})")
                if self.speaker.spoken.strip():
                    self.remember_interrupted(self.speaker.spoken, question)
                else:
                    self.unanswered = (time.time(), question)  # they kept talking: merge with what comes next
                return
            log("ai", clean_for_speech(answer))
            if gen == self.generation:
                # Follow along with whatever they do next, unless the task is already done.
                if DONE_MARK in answer:
                    self.stop_watching()
                    self.save_conversation(why="task finished")
                else:
                    self.start_watching()
                self.stay_engaged()  # follow-up window starts when it finishes talking
        except Exception as e:
            log("error", repr(e))
            if gen == self.generation:
                self.speaker.say("Sorry, something went wrong. " + self._hint(e))

    @staticmethod
    def _hint(e: Exception) -> str:
        s = str(e).lower()
        if "connect" in s:
            return "I can't reach LM Studio. Make sure its server is running."
        if "model" in s:
            return "The vision model isn't loaded in LM Studio."
        return "Check the console window for details."

    def ask(self, question: str, image: str, gen: int, auto: bool = False):
        """Generator: yields the spoken answer as it streams. Runs web tools silently in between.
        auto=True is a follow-along check: the model may answer WAIT, which is never spoken."""
        if auto:
            yield from self._ask_auto(question, image, gen)
            return
        yield from self._ask(question, image, gen, auto=False)

    def _ask_auto(self, question: str, image: str, gen: int):
        # Hold back the first few characters until we know it isn't "WAIT".
        # Hold back the first sentence: if it's WAIT, or just a rerun of what it last said, stay quiet.
        last = next((m["content"] for m in reversed(self.history) if m["role"] == "assistant"), "")
        it = self._ask(question, image, gen, auto=True)
        head = ""
        for piece in it:
            head += piece
            if re.search(r"[.!?](\s|$)", head) or len(head) > 120:
                break
        if is_wait(head) or (last and repeats(head, last)):
            if not is_wait(head):
                log("watch", f"(skipped a repeat) {clean_for_speech(head)}")
            self.skip_history = True
            for _ in it:  # drain silently
                pass
            return
        yield head
        yield from it

    def show_in_chat(self, text: str, gen: int) -> None:
        if not text or gen != self.generation:
            return
        log("chat", text)
        if self.chat is None:
            self.open_chat()
        self.chat.show(text)

    def open_chat(self) -> None:
        """Create the (hidden) chat panel up front: creating it mid-conversation would grab focus."""
        try:
            from chat_panel import ChatPanel

            self.chat = ChatPanel()
        except Exception as e:
            log("warn", f"chat panel unavailable: {e!r}")

    def _ask(self, question: str, image: str, gen: int, auto: bool):
        raw = self._stream_claude(question, image, gen, auto) if self.claude else self._stream_local(question, image, gen)
        # Commands, code and paths go to the chat panel and clipboard instead of being read out.
        answer = yield from split_shows(raw, lambda t: self.show_in_chat(t, gen))
        if answer is None:
            return  # interrupted
        skip, self.skip_history = getattr(self, "skip_history", False), False
        if gen != self.generation or skip or (auto and is_wait(answer)):
            return  # interrupted, or nothing worth saying: leave history alone
        # Keep text-only history so follow-ups ("what next?") work without resending old screenshots.
        said = "[their screen changed; you followed along]" if auto else question
        if auto:
            self.record("screen", history_text(answer))
        else:
            self.record("user", question)
            self.record("assistant", history_text(answer))
        self.history += [
            {"role": "user", "content": f"[earlier, on a screen that may have changed since] {said}"},
            {"role": "assistant", "content": history_text(answer)},
        ]
        self.history = self.history[-HISTORY_TURNS * 2:]

    def _stream_claude(self, question: str, image: str, gen: int, auto: bool):
        text = "[Screen changed and settled. The user didn't say anything.]" if auto else question
        answer = ""
        for piece in self.claude.stream(
            self.history, text, image, DONE_MARK,
            still_current=lambda: gen == self.generation,
            on_search=lambda: log("web", "searching the web"),
            memory=self.memory_text,
            recall=self._recall if self.memory else None,
        ):
            answer += piece
            yield piece
        return answer if gen == self.generation else None

    def _recall(self, query: str) -> list[str]:
        log("memory", f"recalling: {query}")
        return self.memory.search(query)

    def _stream_local(self, question: str, image: str, gen: int):
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT.format(
                today=dt.date.today().strftime("%A %d %B %Y"), done=DONE_MARK, memory=self.memory_text, name=NAME)},
            *self.history,
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": question},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
                ],
            },
        ]
        spoken_any = False
        answer = ""
        for round_ in range(MAX_TOOL_ROUNDS + 1):
            stream = self.llm.chat.completions.create(
                model=MODEL,
                messages=messages,
                tools=(TOOLS if self.memory else TOOLS[:2]) if round_ < MAX_TOOL_ROUNDS else None,
                # Qwen3-VL Instruct's recommended sampling; the presence penalty stops it looping.
                temperature=0.7,
                top_p=0.8,
                presence_penalty=1.0,
                extra_body={"top_k": 20, "repeat_penalty": 1.05},
                max_tokens=300,
                stream=True,
            )
            content, calls = "", {}
            for chunk in stream:
                if gen != self.generation:
                    return None
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                for tc in delta.tool_calls or []:
                    entry = calls.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                    entry["id"] = tc.id or entry["id"]
                    if tc.function:
                        entry["name"] += tc.function.name or ""
                        entry["args"] += tc.function.arguments or ""
                if delta.content:
                    content += delta.content
                    # Safety net: if it starts repeating itself, cut it off.
                    tail = content[-60:]
                    if len(content) > 160 and tail in content[:-60]:
                        log("warn", "model started repeating itself; cut it off")
                        stream.close()
                        break
                    spoken_any = True
                    yield delta.content  # spoken right away, including any "let me look that up" lead-in
            answer += content
            if not calls:
                break
            if not spoken_any:
                spoken_any = True
                yield "Let me check that online. "
            messages.append({
                "role": "assistant",
                "content": content,
                "tool_calls": [
                    {"id": e["id"] or f"call_{i}", "type": "function", "function": {"name": e["name"], "arguments": e["args"]}}
                    for i, e in calls.items()
                ],
            })
            for i, e in calls.items():
                try:
                    args = json.loads(e["args"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                messages.append({"role": "tool", "tool_call_id": e["id"] or f"call_{i}", "content": run_tool(e["name"], args)})
        return answer

    def run(self) -> None:
        if self.claude:
            from claude_brain import EFFORT, MODEL as CLAUDE_MODEL

            log("ready", f"brain: Claude ({CLAUDE_MODEL}, effort {EFFORT}). Screenshots and speech go to Anthropic's API.")
        else:
            log("ready", f"brain: local ({MODEL} in LM Studio)")
            try:
                self.llm.models.list()
            except Exception:
                log("warn", f"LM Studio not reachable at {LMSTUDIO_URL}. Start its server (lms server start).")
        if self.memory:
            global RECALL
            RECALL = self.memory.search
            import memory as mem

            leftover = mem.load_pending()
            if leftover:
                log("memory", "writing up notes from the last session...")
                self.transcript = leftover
                self.save_conversation(background=False, why="left over from last time")
            self.load_memory()
        self.open_chat()
        mic = sd.query_devices(kind="input")["name"]
        log("ready", f"mic: {mic} | interrupt by talking: {'yes' if self.barge_in else 'say my name'}")
        if WAKE_WORD == "off":
            log("ready", "Always answering. Just talk. Ctrl+C here to quit.")
            greeting = "I'm listening. Just ask."
        else:
            log("ready", f'Say "{WAKE_WORD.title()}" to start. Follow-ups need no name for {FOLLOWUP_SECONDS:.0f}s. Ctrl+C to quit.')
            greeting = f"I'm listening. Say {WAKE_WORD.title()} whenever you need me."
            if self.memory_text:
                greeting += " Or ask me where we left off."
        self.speaker.say(greeting)
        # Tuck this console window away so its own scrolling text can't look like you changing the screen.
        if os.environ.get("WINGMAN_MINIMIZE", "1") == "1":
            import ctypes

            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        threading.Thread(target=self.watch_loop, daemon=True).start()
        self.listener.run()


if __name__ == "__main__":
    app = None
    try:
        app = Wingman()
        app.run()
    except KeyboardInterrupt:
        if app and app.transcript:
            log("memory", "saving this conversation before quitting...")
            app.save_conversation(background=False, why="quitting")
        sys.exit(0)
