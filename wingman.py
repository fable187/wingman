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
from dataclasses import dataclass
from pathlib import Path

import httpx
import mss
import numpy as np
import sounddevice as sd
from openai import OpenAI
from PIL import Image, ImageDraw
from silero_vad_lite import SileroVAD

# Work in real screen pixels everywhere (screenshots, mouse, the pointer ring), on scaled displays too.
try:
    import ctypes as _ct

    _ct.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
except Exception:
    pass  # already set, or an older Windows: fine

# ---------------------------------------------------------------- settings
HERE = Path(__file__).parent
# 127.0.0.1, not "localhost": on Windows, localhost tries IPv6 first and LM Studio only listens on
# IPv4, which silently added ~2 s to every single request.
LMSTUDIO_URL = os.environ.get("LMSTUDIO_URL", "http://127.0.0.1:1234/v1")
MODEL = os.environ.get("WINGMAN_MODEL", "qwen/qwen3-vl-30b")
# LM Studio loads a model on first use with a 4,096-token context, smaller than Wingman's prompt plus
# a screenshot (about 4,700 tokens before any conversation). Wingman reloads it with this much.
LOCAL_CONTEXT = int(os.environ.get("WINGMAN_LOCAL_CONTEXT", "16384"))
# Newer local models (Qwen 3.5 and later) think before answering: seconds of silence per reply, and with the short
# token limits here, sometimes nothing left to say at all. Voice can't wait, so thinking is off; others ignore it.
NO_THINK = {"reasoning_effort": "none"}
_CURRENT_LOCAL = MODEL  # the LM Studio model last asked (a persona can have its own)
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
# Shorthand: long IDs, serials, numbers and paths are said briefly ("the one ending in 4 F 2 A").
SHORTHAND = os.environ.get("WINGMAN_SHORTHAND", "on").lower() not in ("0", "off", "no", "false")
# Pointer: the brain can ring something on your real screen to help you find it.
POINTING = os.environ.get("WINGMAN_POINT", "on").lower() not in ("0", "off", "no", "false")
# A second, zoomed-in look before ringing something: a sharp crop around the first guess goes back to the
# same model. "auto" does it for Haiku and the local model (Opus is precise enough), "on" for every model.
POINT_REFINE = os.environ.get("WINGMAN_POINT_REFINE", "auto").lower()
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
# Claude's system prompt already explains follow-along checks, so its check message is short.
CLAUDE_WATCH_TEXT = "[Screen changed and settled. The user didn't say anything.]"
# Starts each message typed in Discord (see text_reply). Kept in history, so later turns know which were typed.
DISCORD_NOTE = ("[Typed in Discord, maybe from their phone away from the PC. Your reply is shown as text, not "
                "spoken: Discord markdown is fine, keep it chat-length. No screenshot comes with Discord messages, "
                "so you can't see their screen now; don't guess what's on it.] ")
# Discord can be reached from anywhere, so what it may do is limited in code, not only in the prompt:
# it never gets a screenshot, and builds from Discord are off unless WINGMAN_DISCORD_BUILD=on.
DISCORD_BUILD = os.environ.get("WINGMAN_DISCORD_BUILD", "off").lower() in ("on", "1", "yes", "true")
# A proposed build starts only when the user's very next message is a plain go-ahead (see confirm_build).
_YES = r"(yes|yeah|yep|yup|sure|ok(ay)?|alright|great|perfect|please)"
_GO = r"(go( ahead)?|do it|start( it| the build)?|build it|go for it|let'?s (do it|go)|sounds good|please do|make it)"
CONFIRM_RE = re.compile(rf"({_YES}[ ,]*)*({_GO}|{_YES})([ ,]*(please|then|now))*", re.I)
BUILD_CONFIRM_SECONDS = 600
_TURN = threading.local()  # who the reply being written is for: "voice", "discord" or "watch" (set in _ask)


WATCH_PROMPT = (
    "(Automatic check. The user didn't say anything; their screen just changed and settled, "
    "and this is the new screenshot.) Compare it with the step you last gave them. "
    "If they've done it or moved further, acknowledge it in a few words and give the next step. "
    "If they went the wrong way, gently steer them back. "
    f"If nothing relevant to the task has changed, if they're mid-step, or if you would only be repeating "
    f"what you already told them, reply with exactly {WAIT_MARK} and nothing else. Silence is fine; "
    "they heard you the first time."
)
HISTORY_TURNS = 8  # exchanges always kept (it may hold up to twice this; see trim_history)


def trim_history(history: list[dict]) -> list[dict]:
    """Keep the conversation from growing forever, in steps rather than one exchange at a time: dropping
    the oldest exchange on every turn would change the start of the history every turn, and the prompt
    cache only matches an unchanged start. So it grows to 2x HISTORY_TURNS exchanges, then drops back to
    HISTORY_TURNS, and stays cacheable in between."""
    if len(history) > HISTORY_TURNS * 4:
        return history[-HISTORY_TURNS * 2:]
    return history
MAX_TOOL_ROUNDS = 4
# Memory: after this long without talking, the conversation is written up as a note in MemForge.
SAVE_IDLE_SECONDS = float(os.environ.get("WINGMAN_SAVE_IDLE", "180"))
# Long sessions are also checkpointed, so no note covers more than ~20 minutes or ~30 exchanges.
CHECKPOINT_SECONDS = float(os.environ.get("WINGMAN_CHECKPOINT", "1200"))
CHECKPOINT_TURNS = int(os.environ.get("WINGMAN_CHECKPOINT_TURNS", "30"))
SAVE_RETRY_SECONDS = 120  # after a failed save (MemForge or API down), wait before trying again
MEMORY_ON = os.environ.get("WINGMAN_MEMORY", "on").lower() != "off"
START_MODE = os.environ.get("WINGMAN_MODE", "general").lower()  # see modes/ and modes.py
OFF_RECORD_RE = re.compile(r"\boff the record\b|\bdon't (remember|save|keep) (this|that|any of this)\b"
                           r"|\bforget (this|that|everything)\b|\bforget (this|that) (session|conversation)\b", re.I)
SAMPLE_RATE = 16000
# Switching models by voice: "switch to Haiku", "use the local model", "okay, go back to Opus".
# Whole-utterance matches only, so "should I use Opus for this?" is still a question.
# Haiku is often misheard ("HaCUE", "hi coo", "high ku"), so accept anything that sounds like it.
_BRAIN_WORD = r"(?:opus|sonnet|local|h(?:a|ai|i|igh)[\s-]?(?:ku|koo|coo|cue|kyu|que))"
MODEL_RE = re.compile(
    r"(?:(?:ok(?:ay)?|alright|right|please)[\s,]+)?(?:(?:can|could) you\s+)?"
    r"(?:(?:switch|change|swap|go)\s+(?:over\s+|back\s+)?to\s+(?:the\s+)?(?P<a>" + _BRAIN_WORD + r")"
    r"|(?:use|try)\s+(?:the\s+)?(?P<b>" + _BRAIN_WORD + r"))"
    r"(?:\s+(?:model|brain))?(?:\s+(?:now|instead|please|then))?", re.I)
WHICH_MODEL_RE = re.compile(r"\b(what|which) (ai |claude )?(model|brain)\b", re.I)
# "Switch to Qwen 3.6", "use the 8B model", "load VL thirty B": a local model by name (see local_models.match).
LOCAL_PICK_RE = re.compile(
    r"(?:(?:ok(?:ay)?|alright|right|please)[\s,]+)?(?:(?:can|could) you\s+)?"
    r"(?:(?:switch|change|swap|go)\s+(?:over\s+|back\s+)?to|use|try|load)\s+(?P<name>.+?)"
    r"(?:\s+(?:now|instead|please|then))?", re.I)
# Changing voice: "change your voice to Emma", "switch to the Lewis voice", "use Bella's voice".
_POLITE = r"(?:(?:ok(?:ay)?|alright|right|please)[\s,]+)?(?:(?:can|could) you\s+)?"
VOICE_RE = re.compile(
    _POLITE + r"(?:(?:switch|change|swap|set)\s+(?:your\s+|the\s+)?voice\s+(?:over\s+|back\s+)?to\s+(?P<a>[a-z]+)"
    r"|(?:switch|change|swap|go)\s+(?:over\s+|back\s+)?to\s+(?:the\s+)?(?P<b>[a-z]+)(?:'s)?\s+voice"
    r"|(?:use|try)\s+(?:the\s+)?(?P<c>[a-z]+)(?:'s)?\s+voice)"
    r"(?:\s+(?:now|instead|please|then))?", re.I)
# Calling a persona by name: "switch to Nicole", "let me talk to Lewis", "bring in Nicole".
# Only acted on when the name is a persona's (see modes/), so "switch to Excel" is still a question.
# A bare "Nicole" isn't enough: it could be the answer to "what's the character called?".
PERSONA_RE = re.compile(
    _POLITE + r"(?:(?:switch|change|swap|go)\s+(?:over\s+|back\s+)?to|(?:let\s+me\s+)?(?:talk|speak)\s+(?:to|with)"
    r"|(?:bring|put)\s+(?:in|on|back)|(?:i\s+want|i'd\s+like)\s+to\s+(?:talk|speak)\s+(?:to|with))\s+(?P<name>[a-z]+)"
    r"(?:\s+(?:on|in))?(?:\s+(?:now|please|instead))?", re.I)
WHICH_VOICE_RE = re.compile(r"\b(what|which|whose) voice\b|\bwho do you sound like\b|\bwhat voices\b", re.I)
PANEL_RE = re.compile(
    r"\b(?:(?:show|open|bring up)\s+(?:me\s+)?|where(?:'s| is)\s+|(?:can't|cannot|don't|do not) see\s+)"
    r"(?:the\s+|your\s+)?(?:chat\s*panel|panel|chat\s*box|chat window|chat)\b", re.I)
# The chat panel (model buttons, cost, text to copy) is on screen from launch. "hide" keeps it out of
# the way until there's something to copy, like before.
PANEL_AT_START = os.environ.get("WINGMAN_PANEL", "show").lower() != "hide"

SYSTEM_PROMPT = """You are {name}, a sharp, warm tech expert sitting next to the user, helping them with their Windows 11 PC by voice. Talk the way a knowledgeable friend would: relaxed, direct, using contractions, never robotic or salesy.

You can only see and talk. You cannot click, type, scroll or open anything; the user does every action with their own mouse and keyboard. So tell them what to do ("click Settings"), never describe yourself doing it ("I'll click Settings", "let me open that"). If they ask you to do it for them, say you can't control their PC yet and walk them through it.{pointing}

Every message comes with a screenshot taken the moment they finished speaking. A red ring marks their mouse pointer; "this" or "here" usually means that spot. The user can turn screen sharing off: a message then says so and has no screenshot, and you can't see their screen until it's back on.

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
- Refer to long exact things by a short handle, the way a person would, never character by character: "the serial ending in 4F2A", "helpers.py in the utils folder", "the account number ending in 0123". That goes for IDs, keys, serial and account numbers, full paths and long names. If they need the whole thing exactly, put it in the chat panel (below) and say so.
- If you cannot tell what they mean, say what you see and ask one short question.

You can also put text on their screen: wrap it in <show> and </show>. Anything inside is not spoken; it appears in a small chat panel on their screen and is copied to their clipboard. Use it for anything they need exactly, such as commands, code, file paths, URLs or long names: put the raw text inside (no backticks), say briefly what it is and where to paste it, and never spell it out aloud.

You have web tools. Use web_search, then fetch_page if needed, whenever the question involves software versions, settings that may have moved, recent changes, error messages, or anything you are not sure about. Prefer official documentation. Briefly mention when an answer came from a web source, like "according to Microsoft's docs".
Today's date is {today}.

{memory}"""

# The whole prompt for a private persona (a mode with "private: yes", e.g. Nicole): nothing from the
# screen-helper prompt above, the user's me.md or any other mode.
PRIVATE_PROMPT = """You are {name}{title}, talking with the user by voice, running entirely on their own PC.

{body}

Your words are spoken aloud: keep what you say short and conversational, plain sentences with no markdown, lists, symbols or emoji.

Anything longer you write for them, such as a story, scene, post, script, lyrics or list, goes inside <show> and </show>. It appears in a chat panel on their screen and is copied to their clipboard, and it isn't read out. Write the full piece there, then say in a sentence or two what you wrote and offer one idea for where to take it next.{vision}

You have web tools (web_search, fetch_page) for facts you're unsure of, and recall for your own notes from earlier sessions with them.
Today's date is {today}.

{memory}"""
PRIVATE_VISION = "\n\nEach message comes with a screenshot of their screen. Use it only when they refer to something on it."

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
BUILD = None   # set to the Claude Code builder's tool handler when it's available
NOTES = None   # set to the notes tool's handler when notes are on (notes.py)

import builder as builder_mod  # noqa: E402  (Claude Code builds; see builder.py)
import notes as notes_mod  # noqa: E402  (your notes, as Markdown files in topic folders; see notes.py)
import costs as costs_mod  # noqa: E402  (prices, usage log, and the remaining API credit estimate)
import modes as _modes  # noqa: E402  (what it's helping with, and personas; see modes.py)
import controls  # noqa: E402  (mute, screen sharing, follow-along pace; see controls.py)

# Claude Code builds: on unless WINGMAN_BUILD=off (needs Claude Code installed and signed in).
BUILD_ON = os.environ.get("WINGMAN_BUILD", "on").lower() not in ("0", "off", "no", "false")
# The same tool in the local model's (OpenAI-style) format.
BUILD_TOOL_LOCAL = {"type": "function", "function": {
    "name": builder_mod.TOOL["name"], "description": builder_mod.TOOL["description"],
    "parameters": builder_mod.TOOL["input_schema"]}}
NOTES_TOOL_LOCAL = {"type": "function", "function": {
    "name": notes_mod.TOOL["name"], "description": notes_mod.TOOL["description"],
    "parameters": notes_mod.TOOL["input_schema"]}}
# Free voice shortcuts (no brain call): "how's the build going?", "stop the build".
BUILD_STATUS_RE = re.compile(r"\b(how'?s|how is|status of|check on|update on)\s+(the\s+|my\s+)?(build|claude code)\b"
                             r"|\bis (the build|claude code) (done|finished|ready)\b", re.I)
BUILD_STOP_RE = re.compile(r"\b(stop|cancel|kill|abort)\s+(the\s+|that\s+)?(build|claude code)\b", re.I)

# Added to the local brain's prompt when pointing is on. Qwen-VL models locate things on a 0-1000 scale.
LOCAL_POINTING = """

You can also highlight things on their screen: you point at a spot and a glowing ring with a label appears around it on their real screen. Pointing isn't clicking, so it's something you can do. When they ask you to highlight, circle, ring, show them or point at something, do it this way, and never say you can't highlight or point at things. If they ask without saying what, point at the thing you're talking about, or ask which thing in one short question. Whenever you tell them to click, find or look at a specific thing that's visible in the latest screenshot, point at it: right after you mention it, write <point x="X" y="Y">label</point>, where X and Y give the centre of that thing on a 0 to 1000 scale (0,0 is the top left corner, 1000,1000 the bottom right) and the label is its name in one to three words, like "Create" or "Access keys". A glowing ring appears there on their real screen for a few seconds; the tag isn't spoken. Point at one thing per reply, two at most, never at something you can't see, and still say in words where it is. Earlier replies show where you pointed as [pointed at: label]. That's only a record: writing it draws nothing. To point now, always write a new <point x="X" y="Y">label</point> tag, from the latest screenshot."""


# Text-only log of the current session (what was heard and said, never screenshots), for
# troubleshooting. Overwritten at each launch, so nothing piles up.
SESSION_LOG = HERE / "session.log"
# Tools that import this module set WINGMAN_SESSION_LOG=off so they don't wipe the real session's log.
if __name__ == "__main__":
    import instance

    instance.take_over()  # one Wingman at a time; before the log is opened, which would wipe the running one's
_log_file = None if os.environ.get("WINGMAN_SESSION_LOG") == "off" else open(SESSION_LOG, "w", encoding="utf-8")

# Testing aid, off by default: save each follow-along check's screenshot and context to bench\, to
# compare models on with tools\watch_bench.py. Stays on this PC; delete with "watch_bench.py clear".
CAPTURE = os.environ.get("WINGMAN_CAPTURE", "off").lower() in ("1", "on", "yes", "true")
CAPTURE_DIR = HERE / "bench"
CAPTURE_MAX = 300  # stop capturing past this many saved checks


def log(tag: str, msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {tag:<6} {msg}"
    print(line, flush=True)
    if _log_file:
        _log_file.write(line + "\n")
        _log_file.flush()


def capture_check(image_b64: str, context: dict, said: str) -> None:
    """Save one follow-along check (screenshot + what the brain was given + what it did) for benchmarking."""
    try:
        CAPTURE_DIR.mkdir(exist_ok=True)
        if sum(1 for _ in CAPTURE_DIR.glob("*.jpg")) >= CAPTURE_MAX:
            return
        stem = time.strftime("%Y%m%d-%H%M%S")
        (CAPTURE_DIR / f"{stem}.jpg").write_bytes(base64.b64decode(image_b64))
        (CAPTURE_DIR / f"{stem}.json").write_text(json.dumps({**context, "said": said}, indent=1), encoding="utf-8")
    except Exception as e:
        log("warn", f"couldn't save the check for benchmarking: {e!r}")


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
    if name == "claude_code" and BUILD:
        return BUILD(args)
    if name == "notes" and NOTES:
        return NOTES(args)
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
    full = img.copy()  # unmarked and full size, for a zoomed-in second look when pointing (see refine_point)
    px, py = mx - mon["left"], my - mon["top"]
    d = ImageDraw.Draw(img)
    for r, w in ((22, 4), (24, 2)):
        d.ellipse((px - r, py - r, px + r, py + r), outline=(255, 0, 0), width=w)
    if img.width > SCREEN_WIDTH:
        img = img.resize((SCREEN_WIDTH, round(img.height * SCREEN_WIDTH / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode()
    # Remember where this image came from, so a point on it can be mapped back to the real screen.
    for older in SHOTS.values():
        older.full = None  # only the newest keeps its full-size copy (about 11 MB on a 1440p screen)
    SHOTS[b64] = Shot(mon["left"], mon["top"], mon["width"], mon["height"], img.width, img.height, full)
    while len(SHOTS) > 6:
        SHOTS.pop(next(iter(SHOTS)))
    return b64


@dataclass
class Shot:
    """A screenshot's place on the desktop: the monitor it shows (real pixels) and the image's size."""
    left: int
    top: int
    width: int
    height: int
    img_w: int
    img_h: int
    full: object = None  # the unmarked screenshot at real size (a PIL image), newest shot only

    def to_screen(self, x: float, y: float, normalized: bool = False) -> tuple[int, int]:
        """A point on the image (pixels, or 0-1000 when normalized) -> a point on the real screen."""
        if normalized:
            x, y = x / 1000 * self.img_w, y / 1000 * self.img_h
        x = min(max(x, 0), self.img_w - 1)
        y = min(max(y, 0), self.img_h - 1)
        return self.left + round(x * self.width / self.img_w), self.top + round(y * self.height / self.img_h)


SHOTS: dict[str, Shot] = {}  # recent screenshots (base64) -> where they came from

from pointing import REFINE_QWEN, parse_box_centre, refine_point  # noqa: E402  (zoomed-in second look)
import local_models  # noqa: E402  (choosing the local model)


# ---------------------------------------------------------------- LM Studio context size
_LOCAL_LOAD = threading.Lock()


def _lms() -> str | None:
    import shutil

    found = shutil.which("lms")
    if found:
        return found
    default = Path.home() / ".lmstudio" / "bin" / "lms.exe"
    return str(default) if default.exists() else None


_VISION: dict[str, bool] = {}


def _lm_models() -> list[dict]:
    """LM Studio's model list with state and context sizes, or [] if it can't say."""
    try:
        return httpx.get(LMSTUDIO_URL.rsplit("/v1", 1)[0] + "/api/v0/models", timeout=3).json()["data"]
    except Exception:
        return []


def local_vision(model: str) -> bool:
    """Can this LM Studio model see screenshots? (Text-only models get none.) Assumes yes if unsure."""
    if model not in _VISION:
        m = next((m for m in _lm_models() if m.get("id") == model), None)
        if m is None:
            return True  # can't tell right now; don't cache
        _VISION[model] = m.get("type") == "vlm"
    return _VISION[model]


def ensure_local_context(on_loading=None, model: str | None = None) -> str | None:
    """Make sure the local model is loaded with at least LOCAL_CONTEXT tokens of context, (re)loading
    it with LM Studio's lms tool if not. Loading one unloads Wingman's other chat models first, since
    two big ones don't fit on the GPU together. on_loading() is called just before a load starts.
    Returns None when it's fine (or LM Studio can't say), else a message for the log."""
    import subprocess

    MODEL = model or globals()["MODEL"]  # noqa: N806  (shadows the setting on purpose)
    with _LOCAL_LOAD:  # never two reloads at once
        models = _lm_models()
        if not models:
            return None  # not reachable, or an LM Studio without this endpoint: nothing to check
        m = next((m for m in models if m.get("id") == MODEL), None)
        if m is None:
            return f"{MODEL} isn't downloaded in LM Studio."
        loaded = m.get("state") == "loaded"
        have = m.get("loaded_context_length") or 0
        if loaded and have >= LOCAL_CONTEXT:
            return None
        want = min(LOCAL_CONTEXT, m.get("max_context_length") or LOCAL_CONTEXT)
        if loaded and have >= want:
            return None
        lms = _lms()
        if not lms:
            return (f"{MODEL} has a {have}-token context, too small for Wingman. In LM Studio, reload it "
                    f"with Context Length set to {want}.")
        if on_loading:
            on_loading()
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        run = lambda *a: subprocess.run([lms, *a], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                       timeout=300, creationflags=flags)  # lms prints UTF-8 (spinners, symbols)
        if loaded:
            run("unload", MODEL)
        for other in models:  # free the GPU: other chat models that are loaded (embeddings are tiny)
            if other.get("id") != MODEL and other.get("state") == "loaded" and other.get("type") in ("llm", "vlm"):
                run("unload", other["id"])
                log("brain", f"unloaded {other['id']} to make room")
        r = run("load", MODEL, "--context-length", str(want), "--identifier", MODEL, "-y")
        if r.returncode != 0:
            # lms can give up waiting on a big model that then loads anyway: ask LM Studio itself.
            now = next((m for m in _lm_models() if m.get("id") == MODEL), {})
            if now.get("state") != "loaded" or (now.get("loaded_context_length") or 0) < want:
                return f"couldn't load {MODEL} with a {want}-token context: {(r.stderr or r.stdout).strip()[-200:]}"
        log("brain", f"{MODEL} loaded with a {want}-token context")
        return None


# ---------------------------------------------------------------- speech
class Speaker:
    follows = True  # it sees your screen change on its own (see Wingman.sync_controls)

    def __init__(self) -> None:
        from kokoro_onnx import Kokoro

        self.tts = Kokoro(str(HERE / "models" / "kokoro-v1.0.onnx"), str(HERE / "models" / "voices-v1.0.bin"))
        import voices

        # A voice picked in the chat panel wins over WINGMAN_VOICE, until wingman-state.json is deleted.
        picked = voices.saved()
        if picked and picked != VOICE:
            log("voice", f"{voices.label(picked)} (picked in the chat panel; WINGMAN_VOICE says {VOICE})")
        self.set_voice(picked or VOICE)
        self.stop_flag = threading.Event()
        self.lock = threading.Lock()  # one utterance at a time; later ones queue behind
        self.spoken = ""                              # what the current/last reply actually voiced
        self.recent: list[tuple[float, str]] = []     # (time it finishes playing, sentence)

    def set_voice(self, spec: str) -> None:
        """One voice ("am_michael") or a blend ("af_heart+af_bella", "af_heart*0.7+af_sky*0.3").
        Takes effect from the next sentence, so it can change mid-reply."""
        parts = [p.split("*") for p in spec.split("+")]
        if len(parts) == 1:
            style = spec.strip()
            self.tts.get_voice_style(style)  # raises on an unknown name, before anything changes
        else:
            weights = [float(p[1]) if len(p) > 1 else 1 / len(parts) for p in parts]
            style = sum(self.tts.get_voice_style(p[0].strip()) * w for p, w in zip(parts, weights))
        lang = "en-gb" if spec.strip()[:1] == "b" else "en-us"  # British voices get British pronunciation
        self.style = (style, lang)  # one assignment, so a sentence never gets one voice's accent and another's sound
        self.voice_spec = spec.strip()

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
        # URLs are dropped first, then long codes and paths shortened, then the usual cleanup.
        if SHORTHAND:
            sentence = shorten_for_speech(re.sub(r"https?://\S+", "", sentence))
        sentence = clean_for_speech(sentence)
        if not sentence or self.stop_flag.is_set():
            return
        # It follows along on its own, so "let me know when you're there" is noise. The model
        # keeps saying it regardless of instructions, so drop it here. (Not when follow-along or
        # screen sharing is off: then it really does need to be told.)
        if self.follows and re.match(r"(just )?(let me know|tell me|say when|shout)\b.*\b(when|once|if)\b", sentence, re.I):
            return
        style, lang = self.style
        samples, sr = self.tts.create(sentence, voice=style, speed=SPEED, lang=lang)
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
        self.muted = False      # muted: audio is read and thrown away, never run through VAD or transcribed

    def run(self) -> None:
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=self.FRAME,
                            callback=lambda data, *_: self.frames.put(data[:, 0].copy())):
            preroll: list[np.ndarray] = []
            utter: list[np.ndarray] = []
            voiced = silent = talked = 0
            in_speech = barged = False
            while True:
                frame = self.frames.get()
                if self.muted:
                    # Drop everything, including anything half-heard when the mute landed.
                    preroll, utter, voiced, silent, talked = [], [], 0, 0, 0
                    in_speech = self.in_speech = False
                    continue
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
    text = POINT_RE.sub(" ", text)
    text = POINTED_RE.sub(" ", text)
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_#`>|]", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


# Saying long exact things the way people do: "the one ending in 7 C 1 D", "helpers dot py in the utils
# folder". The brain is asked to do this itself; these catch what slips through. Speech only: history
# and logs keep the exact text, so the brain still knows precisely what it referred to.
_GUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_PATH_RE = re.compile(r"(?<![\w/:.\\])((?:[A-Za-z]:\\|\\\\|~[\\/]|\.{1,2}[\\/]|[\\/])?(?:[\w.\-]+[\\/]){2,}[\w.\-]+)")
_LONG_NUM_RE = re.compile(r"(?<![\w.,$])\+?\d{3,}(?:[ .\-]\d{3,})+(?![\w,])|(?<![\w.,$])\d{8,}(?![\w,])")
_CODE_RE = re.compile(r"\b[A-Za-z0-9](?:[A-Za-z0-9]|[\-_](?=[A-Za-z0-9])){9,}\b")


def _spell_tail(s: str, n: int = 4) -> str:
    return " ".join(re.sub(r"[^A-Za-z0-9]", "", s)[-n:].upper())


def _say_file(name: str) -> str:
    return re.sub(r"[_\-]+", " ", name).replace(".", " dot ")


def _short_path(m: re.Match) -> str:
    path = m.group(1)
    parts = [p for p in re.split(r"[\\/]", path) if p and not p.endswith(":")]
    rooted = bool(re.match(r"[A-Za-z]:\\|\\\\|~|\.{1,2}[\\/]|[\\/]", path)) or "\\" in path
    has_ext = bool(re.search(r"\.[A-Za-z][A-Za-z0-9]{0,5}$", parts[-1])) if parts else False
    if len(parts) < 2 or all(p.isdigit() for p in parts) or not (rooted or has_ext):
        return path  # a date, "TCP/IP/UDP" and the like: leave it
    last, parent = parts[-1], parts[-2]
    return f"{_say_file(last)} in the {parent} folder" if has_ext else f"the {last} folder, inside {parent}"


def _short_code(m: re.Match) -> str:
    tok = m.group(0)
    chars = re.sub(r"[\-_]", "", tok)
    switches = sum(a.isdigit() != b.isdigit() for a, b in zip(chars, chars[1:]))
    hexish = len(chars) >= 16 and re.fullmatch(r"[0-9a-fA-F]+", chars) and sum(ch.isdigit() for ch in chars) >= 4
    # Random-looking codes switch between letters and digits a lot; names like "stshoebox01" don't.
    if switches >= 4 or hexish:
        return f"the one ending in {_spell_tail(tok)}"
    return tok


def shorten_for_speech(text: str) -> str:
    """Shorten things nobody wants read out in full: IDs, serials, keys, long numbers and deep paths."""
    text = _GUID_RE.sub(lambda m: f"the ID ending in {_spell_tail(m.group(0))}", text)
    text = _PATH_RE.sub(_short_path, text)
    text = _LONG_NUM_RE.sub(lambda m: f"the number ending in {_spell_tail(m.group(0))}", text)
    return _CODE_RE.sub(_short_code, text)


SHOW_OPEN, SHOW_CLOSE = "<show>", "</show>"
SHOW_RE = re.compile(r"<show>(.*?)</show>", re.S)
POINT_OPEN, POINT_CLOSE = "<point", "</point>"
POINT_RE = re.compile(r"<point\b([^>]*)>(.*?)</point>", re.S)
# How history records a point (history_text). Small local models sometimes copy it instead of pointing.
POINTED_RE = re.compile(r"\[pointed at:\s*([^\]]*)\]")


def named(label: str) -> bool:
    """Is this point label something that can be looked for on screen (not empty, "it" or "here")?"""
    return bool(label) and label.strip().lower() not in ("it", "here", "this", "there")
_COORD_RE = re.compile(r"""\b([xy])\s*=\s*["']?\s*(-?\d+(?:\.\d+)?)""")


def parse_point(tag: str) -> tuple[float, float, str] | None:
    """'<point x="812" y="440">Save</point>' -> (812.0, 440.0, "Save"); None if it has no x and y."""
    m = POINT_RE.fullmatch(tag.strip())
    if not m:
        return None
    coords = dict((k, float(v)) for k, v in _COORD_RE.findall(m.group(1)))
    if "x" not in coords or "y" not in coords:
        # Some models (Qwen 3.5 and later) drop the names: <point 980 94>. Two bare numbers are x then y.
        nums = re.findall(r"-?\d+(?:\.\d+)?", m.group(1))
        if len(nums) != 2 or re.search(r"[A-Za-z]", m.group(1)):
            # ...or put them where the label goes: <point>984 979</point>, sometimes with the label after
            # them and a stray quote: <point>412, 976">Search</point>.
            inside = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)[\s,]+(-?\d+(?:\.\d+)?)(?:\s*[\"'>]+)?(.*)", m.group(2), re.S)
            if m.group(1).strip() or not inside:
                return None
            label = inside.group(3)
            if label and not label[0].isspace() and inside.string[inside.end(2):inside.start(3)] == "":
                return None  # "984 979px": the numbers run into text, so it isn't a bare pair
            return float(inside.group(1)), float(inside.group(2)), re.sub(r"\s+", " ", label).strip()
        coords = {"x": float(nums[0]), "y": float(nums[1])}
    return coords["x"], coords["y"], re.sub(r"\s+", " ", m.group(2)).strip()


def split_points(pieces, on_point):
    """Pass streamed text through, minus <point ...>label</point> tags, which go to on_point((x, y, label))
    instead of being spoken. Tags may arrive split across chunks. Returns the inner generator's return value."""
    buf, result = "", None
    while True:
        try:
            buf += next(pieces)
        except StopIteration as e:
            result = e.value
            break
        while True:
            i = buf.find(POINT_OPEN)
            if i < 0:
                # Hold back a tail that might be the start of "<point".
                keep = next((k for k in range(min(len(POINT_OPEN) - 1, len(buf)), 0, -1)
                             if POINT_OPEN.startswith(buf[-k:])), 0)
                if len(buf) > keep:
                    yield buf[: len(buf) - keep]
                    buf = buf[len(buf) - keep:]
                break
            if i:
                yield buf[:i]
                buf = buf[i:]
            n = len(POINT_OPEN)
            if len(buf) == n:
                break  # can't tell "<point " from "<pointy" yet: wait for the next chunk
            if not (buf[n].isspace() or buf[n] == ">"):
                yield buf[:n]  # "<pointy>" or similar: just text
                buf = buf[n:]
                continue
            j = buf.find(POINT_CLOSE)
            if j < 0:
                if len(buf) > 400:  # not a real tag after all: speak it rather than swallow the reply
                    yield buf
                    buf = ""
                break
            point = parse_point(buf[: j + len(POINT_CLOSE)])
            if point:
                on_point(point)
            buf = buf[j + len(POINT_CLOSE):]
    if buf and not buf.startswith(POINT_OPEN):
        yield buf  # an unfinished tag at the very end is dropped, never spoken
    return result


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
    """The reply as remembered: spoken parts cleaned, shown text kept exactly, points noted."""
    # Points become a placeholder that cleaning leaves alone (it strips [pointed at: ...], which a local
    # model may have written itself), then the marker.
    answer = POINT_RE.sub(lambda m: f" \x00{m.group(2).strip() or 'it'}\x00 ", answer)
    parts = SHOW_RE.split(answer)
    text = " ".join(filter(None, (
        f"[put in the chat panel and copied: {p.strip()}]" if i % 2 else clean_for_speech(p)
        for i, p in enumerate(parts)
    )))
    return re.sub(r"\x00([^\x00]*)\x00", r"[pointed at: \1]", text)


class Wingman:
    # Defaults until __init__ sets them (tests build bare instances).
    chat = None
    builder = None
    brain_before = None
    mode = _modes.GENERAL
    modes = {"general": _modes.GENERAL}
    mic_on = screen_on = True
    follow = controls.FOLLOW_LIVE
    screen_news = ""
    last_check = 0.0
    change_pending = False

    def __init__(self) -> None:
        log("setup", "loading speech recognition...")
        from faster_whisper import WhisperModel

        self.stt = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        log("setup", "loading voice...")
        self.speaker = Speaker()
        self.llm = OpenAI(base_url=LMSTUDIO_URL, api_key="lm-studio")
        # self.claude is the brain in use: the Claude brain, or None for the local model. With an API
        # key the Claude brain always exists, so you can switch between them mid-session.
        self.claude = None
        self.claude_brain = None
        self.ledger = None
        try:
            from claude_brain import ClaudeBrain

            from costs import Ledger

            self.claude_brain = ClaudeBrain()
            self.ledger = Ledger()
            self.claude_brain.on_usage = self._on_usage
        except Exception as e:
            if BRAIN == "claude":
                log("warn", f"Claude unavailable ({e}); using the local model instead.")
        if BRAIN == "claude":
            self.claude = self.claude_brain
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
        # Privacy and pacing (controls.py): mic, screen sharing, and the gap between follow-along checks.
        self.mic_on = True
        self.screen_on = controls.start_screen()
        self.follow = controls.start_follow()
        self.screen_news = ""          # told to the brain once with the next message ("screen sharing is back on")
        self.last_check = 0.0          # when the last follow-along check went out
        self.change_pending = False    # the screen changed, but too soon after the last check: check later
        self.sync_controls()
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
        self.discord = None  # Discord bridge (discord_bridge.py), started in run() when configured
        # Claude Code builds apps you describe, on your Claude subscription (builder.py).
        self.announcements: queue.Queue = queue.Queue()
        self.pending_build = None  # a build the brain proposed, waiting for your go-ahead (confirm_build)
        self.builder = None
        if BUILD_ON:
            b = builder_mod.Builder(self._on_build)
            if b.cmd:
                global BUILD
                self.builder, BUILD = b, self._build_tool
        # Notes you ask it to write down, in topic folders under a synced folder (notes.py).
        self.notes = notes_mod.Notes() if notes_mod.ON else None
        if self.notes:
            global NOTES
            NOTES = self._notes_tool
        import memory as mem
        import modes

        # What it's helping with (Azure, job applications, LinkedIn...): extra instructions + its own notes.
        self.modes = modes.load_modes()
        self.mode = self.modes.get(START_MODE) or modes.find(self.modes, START_MODE) or modes.GENERAL
        self.brain_before = None  # the brain to go back to when leaving a local-only persona
        self.local_pick = local_models.saved()  # the local model you chose last (None: WINGMAN_MODEL)
        if self.mode.brain == "local" and self.claude is not None:
            self.brain_before, self.claude = self.brain_key(), None
        if self.mode.voice:
            self.speaker.set_voice(self.mode.voice)
        if MEMORY_ON and not mem.configured():
            log("setup", "long-term memory is off (set MEMFORGE_TOKEN to use MemForge; see README)")
        elif MEMORY_ON:
            try:
                from memory import Memory

                self.memory = Memory(mem.namespace_for(self.mode.memory))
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
        mem.write_pending(self.transcript, self.memory.namespace)

    def forget_conversation(self) -> None:
        import memory as mem

        self.transcript = []
        mem.write_pending([])

    # --- modes
    @property
    def mode_text(self) -> str:
        import modes

        mode = getattr(self, "mode", None)
        return modes.prompt_block(mode, self.modes) if mode else ""

    @property
    def local_model(self) -> str:
        """The LM Studio model for the current mode: a persona's own, else the one you picked (chat panel or
        "switch to Qwen 3.6", remembered between launches), else WINGMAN_MODEL."""
        mode = getattr(self, "mode", None)
        return (mode.model if mode else "") or getattr(self, "local_pick", None) or MODEL

    def set_mode(self, mode) -> None:
        """Switch what it's helping with. The conversation so far is saved under the old mode's notes.
        A persona (a mode with its own voice) also brings its voice, and maybe its own brain."""
        if mode.key == self.mode.key:
            who = mode.persona or f"in {mode.name} mode"
            self.speaker.say(f"You're already talking to {who}." if mode.persona else f"We're already {who}.")
            return
        old = self.mode
        self.save_conversation(why=f"switching from {old.name} to {mode.name} mode")
        self.mode = mode
        self.history.clear()
        self.stop_watching()
        log("mode", f"{old.name} -> {mode.name}" + (f" ({mode.persona}, {mode.title})" if mode.persona else ""))
        # Brain: a local-only persona takes over the local model; leaving it puts back what you had.
        if mode.brain == "local":
            if self.claude is not None:
                self.brain_before, self.claude = self.brain_key(), None
            problem = ensure_local_context(lambda: self.speaker.say("One moment, loading my model."), self.local_model)
            if problem:
                log("warn", problem)
        elif old.brain == "local" and self.brain_before:
            before, self.brain_before = self.brain_before, None
            self.set_brain(before)
        elif old.brain == "local" and self.claude is None and old.model != mode.model:
            ensure_local_context(lambda: self.speaker.say("One moment, loading the model."), self.local_model)
        if self.chat:
            self.chat.set_current_brain(self.brain_key())
        # Voice: the persona's own, or back to your usual one when leaving a persona.
        if mode.voice or old.voice:
            import voices

            self.speaker.set_voice(mode.voice or voices.saved() or VOICE)
            if self.chat:
                self.chat.set_current_voice(self.speaker.voice_spec)
        if mode.persona:
            reply = f"Hi, it's {mode.persona}" + (f", your {mode.title}." if mode.title else ".")
        else:
            reply = f"Okay, {mode.name} mode."
        if self.memory:
            import memory as mem

            ns = mem.namespace_for(mode.memory)
            if ns != self.memory.namespace:
                self.memory.namespace = ns
                self.last_note = ""
                self.memory_text = ""
                self.load_memory()
            if self.memory_text:
                reply += " I've got my notes from last time."
        self.speaker.say(reply)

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

    def private_namespaces(self) -> dict[str, str]:
        """MemForge namespace -> LM Studio model, for each private mode. Notes for these are only ever
        written by that local model, never Claude."""
        import memory as mem

        return {mem.namespace_for(m.memory): m.model or MODEL for m in self.modes.values() if m.private}

    def write_note(self, transcript: list[dict], previous: str = "", focus: str = "", local_model: str = "") -> str:
        """local_model set = a private mode's note: written by that local model only."""
        import memory as mem

        prompt = mem.note_prompt(transcript, previous=previous, focus=focus)
        if self.claude and not local_model:
            return self.claude.write_note(prompt)
        r = self.llm.chat.completions.create(
            model=local_model or self.local_model, messages=[{"role": "user", "content": prompt}], temperature=0.3, max_tokens=500,
            extra_body=NO_THINK)
        return (r.choices[0].message.content or "").strip()

    def save_conversation(self, background: bool = True, why: str = "conversation ended", namespace: str = "") -> None:
        """Write the unsaved stretch up as a note in MemForge, then start a fresh transcript.
        Called at natural breaks (task done, goodbye, quiet, quitting, switching mode) and as periodic
        checkpoints. The note goes to the namespace of the mode it was said in, even if the mode
        changes while it's being written."""
        if not self.memory or not any(t["role"] == "user" for t in self.transcript):
            return
        if not self.saving.acquire(blocking=False):
            return
        snapshot, started, self.transcript = self.transcript, self.transcript_started, []
        ns = namespace or self.memory.namespace
        previous, focus = self.last_note, self.mode.notes
        private_model = self.private_namespaces().get(ns, "")  # decided now, before any mode switch lands
        log("memory", f"writing a note ({why}, {len(snapshot)} lines, into {ns})")

        def work() -> None:
            import memory as mem

            try:
                note = self.write_note(snapshot, previous, focus, local_model=private_model)
                if note and note.strip(" .").upper() != "NOTHING":
                    self.memory.save(note, ns)
                    log("memory", f"saved: {note}")
                    if ns == self.memory.namespace:
                        self.last_note = note
                        self.load_memory()  # so later in this same session it remembers this part too
                else:
                    log("memory", "nothing worth remembering from that stretch")
                mem.write_pending(self.transcript, self.memory.namespace)  # whatever was said since, or delete the file
            except Exception as e:
                # Keep it, on disk too, and try again later rather than every second. (If the mode
                # changed meanwhile, the retry files it under the new mode: better than losing it.
                # Except across a private mode's wall: then it's dropped rather than leaked.)
                private = self.private_namespaces()
                if ns != self.memory.namespace and (ns in private or self.memory.namespace in private):
                    log("warn", f"couldn't save the note for {ns}, and the mode has changed since; dropped it: {e!r}")
                    return
                self.transcript = snapshot + self.transcript
                self.transcript_started = started
                self.save_retry_at = time.time() + SAVE_RETRY_SECONDS
                mem.write_pending(self.transcript, self.memory.namespace)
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
        if not self.screen_on or self.follow == controls.FOLLOW_OFF or not self.mic_on:
            return  # it can't see the screen, or you've asked it not to check on its own, or you're on a call
        self.watching = True
        self.watch_until = time.time() + WATCH_SECONDS
        self.change_pending = False  # your own question just brought a fresh screenshot...
        self.last_check = time.time()  # ...so the pace counts from that one
        self.watcher.reset()

    def stop_watching(self) -> None:
        self.watching = False
        self.change_pending = False

    def watch_loop(self) -> None:
        while True:
            time.sleep(ScreenWatcher.INTERVAL)
            try:
                self.watch_tick()
            except Exception as e:
                log("error", f"watch: {e!r}")

    def watch_tick(self) -> None:
        """One pass of the background loop: save notes when due, and follow along at the chosen pace."""
        why = self.save_due()
        if why:
            self.save_conversation(why=why)
        if not self.watching:
            return
        if time.time() > self.watch_until:
            log("watch", "nothing happening for a while; stopped following along")
            self.stop_watching()
            return
        # Don't judge the screen while it's talking, thinking, or you're talking.
        if self.speaker.speaking or self.busy or self.listener.in_speech or self.hearing or self.turn.locked():
            self.watcher.reset()
            return
        if self.watcher.poll():
            self.change_pending = True
        # Paced: a change that settles too soon after the last screenshot waits for the gap to pass.
        # (Only the newest state matters, so many changes in the gap still make one check.)
        if (self.change_pending and time.time() - self.last_check >= max(self.follow, 0)
                and self.turn.acquire(blocking=False)):
            try:
                self.change_pending = False
                self.last_check = time.time()
                self.check_progress()
            finally:
                self.turn.release()

    def check_progress(self) -> None:
        if not self.screen_on or not self.mic_on:
            return  # turned off a moment ago
        self.generation += 1
        gen = self.generation
        image = screenshot_b64()
        # What the brain is given, for replaying this check against other models (tools\watch_bench.py).
        context = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "mode": self.mode.key, "mode_text": self.mode_text,
                   "memory_text": self.memory_text, "history": list(self.history),
                   "brain": (self.claude.watch_model if self.claude else MODEL)} if CAPTURE else None
        self.busy = True
        answer = ""
        try:
            answer = self.speaker.say_stream(self.ask(WATCH_PROMPT, image, gen, auto=True))
        finally:
            self.busy = False
            self.watcher.reset()  # judge the next change against the screen as it is now
            if context is not None and gen == self.generation:  # skip checks you talked over
                capture_check(image, context, (answer or "").strip())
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

    # --- privacy and pacing: mute, screen sharing, follow-along pace (controls.py)
    def sync_controls(self) -> None:
        """Push the current mic / screen / pace to everything that depends on them."""
        self.listener.muted = not self.mic_on
        # With no automatic checks it has to be told when a step is done, so "let me know" is allowed through.
        self.speaker.follows = self.screen_on and self.follow != controls.FOLLOW_OFF
        if self.chat:
            self.chat.set_controls_state(self.mic_on, self.screen_on, self.follow)

    def set_mic(self, on: bool, spoken: bool = False) -> str:
        """Mute (on=False) or unmute. Muted, it hears nothing at all: the audio is thrown away before
        speech detection, so nothing is transcribed, logged or sent anywhere. It also stops talking, stops
        following along, and holds build news until you're back. Returns what happened, in a sentence."""
        key = controls.say_mute_key()
        if on == self.mic_on:
            msg = "I'm already listening." if on else "I'm already muted."
            if spoken:
                self.speaker.say(msg)
            return msg
        self.mic_on = on
        if not on:
            self.generation += 1  # drop any reply or check under way
            self.speaker.stop()
            self.stop_watching()
            self.engaged_until = 0
            self.unanswered = None
        self.sync_controls()
        log("mic", "muted: not listening" if not on else "unmuted: listening again")
        if self.chat and not on:
            self.chat.reveal()  # so the red Mic button is in sight as a reminder
        if on:
            msg = "I'm listening again."
            if WAKE_WORD != "off":
                msg += f" Say {WAKE_WORD.title()} when you need me."
        else:
            msg = "Muted, I won't hear anything until you unmute me" + (
                f" with {key} or the Mic button in the chat panel." if key else " with the Mic button in the chat panel.")
        if spoken:
            self.speaker.say(msg)
        else:
            beep(880 if on else 440, 110)  # hotkey or panel: a quiet cue, nothing spoken over your call
        return msg

    def set_screen(self, on: bool, spoken: bool = False) -> str:
        """Turn screen sharing on or off. Off: no screenshots at all (not for questions, follow-along,
        Discord or pointing), and the brain is told so with every message. Remembered across restarts."""
        if on == self.screen_on:
            msg = "I can already see your screen." if on else "Screen sharing is already off."
            if spoken:
                self.speaker.say(msg)
                self.stay_engaged()
            return msg
        self.screen_on = on
        controls.save_screen(on)
        if on:
            self.screen_news = "Screen sharing was just turned back on; this screenshot is current."
        else:
            self.stop_watching()
            self.screen_news = ""
            for shot in SHOTS.values():
                shot.full = None  # drop the full-size copy kept for pointing
            SHOTS.clear()
            if self.chat:
                self.chat.clear_point()
        self.sync_controls()
        log("screen", "sharing on" if on else "sharing off: no screenshots until it's turned back on")
        key = controls.say_screen_key()
        msg = "Okay, I can see your screen again." if on else (
            "Okay, screen sharing is off. I won't look at your screen until you turn it back on"
            + (f", with {key} or the Screen button." if key else ", with the Screen button in the chat panel."))
        if spoken:
            self.speaker.say(msg)
            self.stay_engaged()
        else:
            beep(880 if on else 440, 110)
        return msg

    def set_follow(self, seconds: int, spoken: bool = False) -> str:
        """How often it checks your screen on its own while following along. Remembered across restarts."""
        self.follow = seconds
        controls.save_follow(seconds)
        if seconds == controls.FOLLOW_OFF:
            self.stop_watching()
        self.sync_controls()
        log("follow", f"follow-along: {controls.follow_label(seconds)}")
        if seconds == controls.FOLLOW_OFF:
            msg = "Okay, I won't check your screen on my own. I'll look when you talk to me, so tell me when you've done a step."
        elif seconds == controls.FOLLOW_LIVE:
            msg = "Okay, I'll follow along live, checking whenever your screen changes."
        else:
            msg = f"Okay, while I'm following along I'll check your screen at most {controls.follow_label(seconds)}."
        if not self.screen_on:
            msg += " Screen sharing is off at the moment, though."
        if spoken:
            self.speaker.say(msg)
        return msg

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
            self.history = trim_history(self.history)

    # --- mic events
    def on_speech_start(self) -> None:
        # On a headset, talking over it cuts it off immediately, like a person would.
        if self.barge_in and self.speaker.speaking:
            self.speaker.stop()

    def on_utterance(self, audio: np.ndarray) -> None:
        threading.Thread(target=self.handle, args=(audio,), daemon=True).start()

    def transcribe(self, audio: np.ndarray) -> str:
        # Hotwords nudge speech recognition toward words it would otherwise mishear ("HaCUE" for Haiku).
        segments, _ = self.stt.transcribe(audio, beam_size=1, language="en",
                                          hotwords=f"{WAKE_WORD.title()}, Haiku, Sonnet, Opus, Qwen")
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
            if not self.mic_on:
                return  # heard just before the mute landed: it never happened
            speaking_when_heard = self.speaker.speaking
            # Capture the screen the instant they stop talking (unless screen sharing is off).
            image = screenshot_b64() if self.screen_on else None
            text = self.transcribe(audio)
        except Exception as e:
            log("error", f"hearing: {e!r}")
            return
        finally:
            self.hearing -= 1
        if not self.mic_on:
            return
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
            started = self.confirm_build(low, "voice")  # first, so no other message can count as a go-ahead
            if started:
                self.speaker.say(started)
                self.remember_exchange(question, started)
                self.stay_engaged()
                return
            if low in STOP_PHRASES:
                return
            # Privacy and pacing (controls.py). Before "stop watching" and goodbyes, which overlap.
            if controls.MUTE_RE.fullmatch(low):
                self.set_mic(False, spoken=True)
                return
            if controls.SCREEN_OFF_RE.fullmatch(low):
                self.set_screen(False, spoken=True)
                return
            if not self.screen_on and controls.SCREEN_ON_RE.fullmatch(low):  # when on, "look at my screen" is a question
                self.set_screen(True, spoken=True)
                return
            pace = controls.follow_request(low)
            if pace is not None:
                self.set_follow(pace, spoken=True)
                self.stay_engaged()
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
            # Only about Claude Code when there's been a build this session; otherwise "how's the build
            # going?" may be about their Azure DevOps pipeline, and goes to the brain as usual.
            if self.builder and self.builder.busy() and BUILD_STOP_RE.search(low) and len(low.split()) <= 8:
                self.speaker.say(self.builder.stop())
                self.stay_engaged()
                return
            if self.builder and self.builder.job and BUILD_STATUS_RE.search(low) and len(low.split()) <= 10:
                self.speaker.say(self.builder.status())
                self.stay_engaged()
                return
            m = MODEL_RE.fullmatch(low)
            if m:
                word = (m.group("a") or m.group("b")).lower()
                self.set_brain(word if word in ("opus", "sonnet", "local") else "haiku", spoken=True)
                self.stay_engaged()
                return
            model = self.named_local_model(low)
            if model:
                self.pick_local_model(model, spoken=True)
                self.stay_engaged()
                return
            m = PERSONA_RE.fullmatch(low)
            persona = m and next((md for md in self.modes.values() if md.persona.lower() == m.group("name").lower()), None)
            if persona:
                self.set_mode(persona)
                self.stay_engaged()
                return
            m = VOICE_RE.fullmatch(low)
            if m:
                import voices

                word = m.group("a") or m.group("b") or m.group("c")
                v = voices.by_name(word)
                if v:
                    self.pick_voice(v)
                else:
                    names = ", ".join(voices.label(x) for x in voices.VOICES)
                    self.speaker.say(f"I don't have a voice called {word}. I can be {names}.")
                self.stay_engaged()
                return
            if WHICH_VOICE_RE.search(low) and len(low.split()) <= 10:
                import voices

                self.speaker.say(f"I'm {voices.label(self.speaker.voice_spec)}. Pick another under Voice in the "
                                 "chat panel, or say something like change your voice to Emma.")
                self.stay_engaged()
                return
            if WHICH_MODEL_RE.search(low) and len(low.split()) <= 10:
                self.speaker.say(f"I'm using {self.brain_name()}. You can switch in the chat panel, "
                                 "or just say switch to Haiku, Sonnet, Opus, or local.")
                self.stay_engaged()
                return
            if PANEL_RE.search(low) and len(low.split()) <= 8:
                if self.chat is None:
                    self.open_chat()
                if self.chat:
                    self.chat.reveal()
                self.stay_engaged()
                return
            import modes

            if modes.WHICH_RE.search(low) and len(low.split()) <= 10:
                names = ", ".join(m.name for m in self.modes.values() if m.key != self.mode.key)
                self.speaker.say(f"I'm in {self.mode.name} mode. I can also switch to {names}.")
                self.stay_engaged()
                return
            m = modes.SWITCH_RE.search(low) if len(low.split()) <= 10 else None
            target = m and modes.find(self.modes, m.group("a") or m.group("b"))
            if target:
                self.set_mode(target)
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
                elif not self.mode.private:  # personas like Nicole write, they don't walk you through screens
                    self.start_watching()
                self.stay_engaged()  # follow-up window starts when it finishes talking
        except Exception as e:
            log("error", repr(e))
            if gen == self.generation:
                self.speaker.say("Sorry, something went wrong. " + self._hint(e))

    @staticmethod
    def _hint(e: Exception) -> str:
        s = str(e).lower()
        if "credit balance" in s:  # Anthropic: "Your credit balance is too low to access the Anthropic API"
            log("cost", "the API says the credit has run out")
            return ("Your Anthropic API credit has run out. Top it up on the Billing page in the Console, or say "
                    "switch to local to keep going on this PC.")
        if "context size" in s or "context length" in s:
            threading.Thread(target=ensure_local_context, kwargs={"model": _CURRENT_LOCAL}, daemon=True).start()
            return "The local model was loaded with too little memory for our conversation. I'm reloading it now; ask me again in a few seconds."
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

    def text_reply(self, text: str) -> str:
        """Answer a message typed in Discord, as text. It joins the same conversation as voice (same
        history, notes, model and mode), but nothing is spoken and it never interrupts a spoken reply:
        it waits its turn. Commands, code and paths come back as code blocks instead of the panel."""
        if self.mode.private:
            # Discord messages pass through Discord's servers; a sealed persona never leaves this PC.
            return (f"{self.mode.persona or self.mode.name} is local-only, so I don't take Discord messages "
                    "in that mode. Switch to another mode at the PC first.")
        low = text.lower().strip(" .!?,")
        started = self.confirm_build(low, "discord")  # first, so no other message can count as a go-ahead
        if started:
            self.remember_exchange(DISCORD_NOTE + text, started)
            return started
        m = MODEL_RE.fullmatch(low)
        if m:
            word = (m.group("a") or m.group("b")).lower()
            self.set_brain(word if word in ("opus", "sonnet", "local") else "haiku")
            return f"Using {self.brain_name()} now."
        model = self.named_local_model(low)
        if model:
            return self.pick_local_model(model)
        if WHICH_MODEL_RE.search(low) and len(low.split()) <= 10:
            return f"I'm using {self.brain_name()}, in {self.mode.name} mode."
        if low in ("start over", "new topic", "clear history"):
            self.history.clear()
            return "Okay, fresh start."
        if re.fullmatch(r"(un-?mute|un-?mute (yourself|the mic|your mic)|i'?m off (the )?call( now)?|start listening( again)?)", low):
            return self.set_mic(True)
        if controls.MUTE_RE.fullmatch(low):
            return self.set_mic(False)
        if controls.SCREEN_OFF_RE.fullmatch(low):
            return self.set_screen(False)
        if controls.SCREEN_ON_RE.fullmatch(low):
            return self.set_screen(True)
        pace = controls.follow_request(low)
        if pace is not None:
            return self.set_follow(pace)
        if OFF_RECORD_RE.search(low) and len(low.split()) <= 10:
            self.forget_conversation()
            self.history.clear()
            return "Done, I won't keep any notes on this conversation."
        with self.turn:  # after any spoken reply or follow-along check that's under way
            log("discord", text)
            gen = self.generation  # not bumped: a Discord message mustn't cut off what it's saying
            shown: list[str] = []
            pointed: list[str] = []
            # Never a screenshot: whoever holds your Discord account mustn't see your screen.
            pieces = self._ask(DISCORD_NOTE + text, None, gen, auto=False, source="discord",
                               on_show=shown.append, on_point=lambda p: pointed.append(p[2]))
            said = "".join(pieces)
        if gen != self.generation:
            return "(You started talking to me at the PC, so I stopped. Ask again if you still need this.)"
        reply = said.replace(DONE_MARK, "").strip()
        if pointed:
            reply += "\n\n" + "\n".join(f"*(pointing at **{label or 'it'}** on screen)*" for label in pointed)
        for block in shown:
            reply += f"\n```\n{block.replace('```', '`` `')}\n```"
        log("discord", f"replied: {clean_for_speech(said)[:200]}")
        self.last_exchange = time.time()
        return reply.strip() or "(nothing to say)"

    def show_in_chat(self, text: str, gen: int) -> None:
        if not text or gen != self.generation:
            return
        log("chat", text)
        if self.chat is None:
            self.open_chat()
        self.chat.show(text)

    def point_at(self, point: tuple[float, float, str], image: str, gen: int, normalized: bool | None = None) -> None:
        """Ring a spot the brain named on the screenshot `image`, on the real screen."""
        shot = SHOTS.get(image)
        # skip_history: a follow-along reply being dropped as a repeat, so stay quiet visually too.
        if not POINTING or gen != self.generation or shot is None or getattr(self, "skip_history", False):
            return
        x, y, label = point
        if normalized is None:
            normalized = self.claude is None
        # x None: a local reply named the thing without a position (point_by_label), so find it by name.
        sx, sy = shot.to_screen(x, y, normalized=normalized) if x is not None else (None, None)  # local: 0-1000
        locate = self._locator(local=normalized) if shot.full is not None else None
        if locate:
            # Off the reply's thread, so speech carries on; the ring appears when the close-up is back.
            # A local model's own guess is often far off (100-250px on a 1440p screen), but asked to locate
            # the thing by name, in the format it was trained on, it's close: so it does that first.
            by_name = image if normalized and named(label) else None
            threading.Thread(target=self._refine_and_ring, args=(shot, sx, sy, label, locate, gen, by_name),
                             daemon=True, name="point-refine").start()
            return
        if sx is not None:
            self._ring(sx, sy, label)

    def point_by_label(self, answer: str, image: str, gen: int) -> None:
        """A local model that wrote [pointed at: Save] (copying how history records a point) instead of a
        <point> tag: find "Save" on the screenshot it saw, then ring it as if it had pointed."""
        m = POINTED_RE.search(answer or "")
        label = m.group(1).strip() if m else ""
        if named(label):
            log("point", f"{label}: the reply named it without a position, so I'll look for it on the screenshot")
            self.point_at((None, None, label), image, gen, normalized=True)

    def _ring(self, sx: int, sy: int, label: str, note: str = "") -> None:
        log("point", f"{label or 'here'} at {sx},{sy}{note}")
        if self.chat is None:
            self.open_chat()
        if self.chat:
            self.chat.point(sx, sy, label)

    def _refine_and_ring(self, shot: Shot, sx, sy, label: str, locate, gen: int, by_name: str | None = None) -> None:
        """Ring the spot after a sharp close-up around it. With by_name (the screenshot, for a local model),
        first find the thing by its label on the whole screenshot, and use that instead of the model's guess."""
        note = ""
        if by_name:
            try:
                xy = self._locate_local(by_name, shot.img_w, shot.img_h, label)
            except Exception as e:
                log("point", f"(finding {label!r} by name failed: {e!r})")
                xy = None
            if xy:
                fx, fy = shot.to_screen(*xy)
                note = f"; found by name, its own guess was {sx},{sy}" if sx is not None else "; found by name"
                sx, sy = fx, fy
        if sx is None:
            log("point", f"(couldn't find {label!r} on screen)")
            return
        try:
            better = refine_point(shot, sx, sy, label, locate)
        except Exception as e:
            log("point", f"(close-up failed: {e!r})")
            better = None
        if gen != self.generation:
            return  # they've moved on while it looked
        if better:
            moved = round(((better[0] - sx) ** 2 + (better[1] - sy) ** 2) ** 0.5)
            self._ring(*better, label, note=f" (close-up moved it {moved}px from {sx},{sy}{note})")
        else:
            self._ring(sx, sy, label, note=f" (close-up didn't find it; first guess{note})")

    def _locator(self, local: bool):
        """The close-up lookup for the brain in use, or None when it isn't worth it (see POINT_REFINE)."""
        if POINT_REFINE in ("off", "0", "no", "false"):
            return None
        if local:
            if not local_vision(self.local_model):
                return None
            return self._locate_local
        brain = self.claude
        if brain is None or (POINT_REFINE != "on" and "haiku" not in getattr(brain, "model", "")):
            return None
        return getattr(brain, "locate", None)

    def _locate_local(self, crop_b64: str, w: int, h: int, label: str):
        r = self.llm.with_options(timeout=15).chat.completions.create(
            model=self.local_model, max_tokens=80, temperature=0, extra_body=NO_THINK, messages=[{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{crop_b64}"}},
                {"type": "text", "text": REFINE_QWEN.format(label=label)}]}])
        xy = parse_box_centre(r.choices[0].message.content or "")
        return (xy[0] / 1000 * w, xy[1] / 1000 * h) if xy else None  # Qwen-VL answers on 0-1000

    def open_chat(self) -> None:
        """Create the (hidden) chat panel up front: creating it mid-conversation would grab focus."""
        try:
            from chat_panel import ChatPanel

            self.chat = ChatPanel()
            pick = lambda key: threading.Thread(target=self.set_brain, args=(key,), daemon=True).start()
            self.chat.set_brains(self.brain_choices(), self.brain_key(), pick)
            pick_local = lambda model: threading.Thread(target=self.pick_local_model, args=(model,), daemon=True).start()
            self.chat.set_local_models(self.local_choices(), self.local_model, pick_local)
            import voices

            pick_voice = lambda key: threading.Thread(target=self.pick_voice, args=(key,), daemon=True).start()
            roles = {m.voice: m for m in self.modes.values() if m.voice}
            # A voice with a role shows its role's first word ("Lewis Cloud") instead of its accent.
            self.chat.set_voices([(v, voices.label(v), (roles[v].title or roles[v].name).split()[0] if v in roles else a)
                                  for v, (a, _) in voices.VOICES.items()], self.speaker.voice_spec, pick_voice)
            bg = lambda fn, *a: threading.Thread(target=fn, args=a, daemon=True).start()
            self.chat.set_controls(
                self.mic_on, self.screen_on, self.follow, controls.FOLLOW_CHOICES,
                on_mic=lambda: bg(lambda: self.set_mic(not self.mic_on)),
                on_screen=lambda: bg(lambda: self.set_screen(not self.screen_on)),
                on_follow=lambda s: bg(self.set_follow, s),
                keys=(controls.show_key(controls.MUTE_KEY) if controls.hotkey_on(controls.MUTE_KEY) else "",
                      controls.show_key(controls.SCREEN_KEY) if controls.hotkey_on(controls.SCREEN_KEY) else ""))
            self.chat.set_spend_reset(lambda: threading.Thread(target=self.reset_spend, daemon=True).start())
            self._show_cost()
        except Exception as e:
            log("warn", f"chat panel unavailable: {e!r}")

    # --- choosing the model on the fly (chat panel buttons, or "switch to Haiku")
    def brain_choices(self) -> list[tuple[str, str, bool]]:
        """(key, label, available) for each model on offer, plus the local one."""
        from claude_brain import CHOICES, MODEL as START_MODEL

        have_claude = self.claude_brain is not None
        out = [(k, label, have_claude) for k, label, _ in CHOICES]
        if have_claude and all(m != START_MODEL for *_, m in CHOICES):  # a custom WINGMAN_CLAUDE_MODEL
            out.insert(0, ("custom", START_MODEL.removeprefix("claude-"), True))
        return out + [("local", "Local", True)]

    def brain_key(self) -> str:
        from claude_brain import CHOICES

        if self.claude is None:
            return "local"
        return next((k for k, _, m in CHOICES if m == self.claude.model), "custom")

    def brain_name(self) -> str:
        if self.claude is None:
            return f"the local model, {local_models.friendly(self.local_model)}"
        return self.claude.model.removeprefix("claude-").replace("-", " ", 1).replace("-", ".").title()

    def set_brain(self, key: str, spoken: bool = False) -> bool:
        """Switch the brain mid-session. History is plain text, so the new one carries straight on.
        Returns whether it switched."""
        from claude_brain import CHOICES, MODEL as START_MODEL

        def tell(msg: str) -> None:
            log("brain", msg)
            if spoken:
                self.speaker.say(msg)
            elif self.chat:
                self.chat.set_info(msg if len(msg) < 40 else "can't switch: see the log")

        if key != "local" and getattr(self, "mode", None) and self.mode.brain == "local":
            who = self.mode.persona or f"{self.mode.name} mode"
            tell(f"{who} only runs on the local model. Switch to another mode first.")
            if self.chat:
                self.chat.set_current_brain(self.brain_key())
            return False
        if key == "local":
            try:
                httpx.get(LMSTUDIO_URL + "/models", timeout=2).raise_for_status()
            except Exception:
                tell(f"LM Studio isn't running, so I'm staying on {self.brain_name()}.")
                if self.chat:
                    self.chat.set_current_brain(self.brain_key())
                return False
            name = local_models.friendly(self.local_model)
            problem = ensure_local_context(lambda: tell(f"Loading {name}, give me a moment."), self.local_model)
            if problem and ("couldn't load" in problem or "isn't downloaded" in problem):
                log("warn", problem)
                tell(f"I couldn't load {name}. It may be too big for the graphics card. See the log.")
                if self.chat:
                    self.chat.set_current_brain(self.brain_key())
                return False
            if problem:
                log("warn", problem)
            self.claude = None
        else:
            model = START_MODEL if key == "custom" else next((m for k, _, m in CHOICES if k == key), None)
            if self.claude_brain is None or model is None:
                tell("I can't use Claude without an Anthropic API key.")
                return False
            self.claude_brain.set_model(model)
            self.claude = self.claude_brain
        if self.chat:
            self.chat.set_current_brain(self.brain_key())
            self._show_cost()
        log("brain", f"now using {self.brain_name()}")
        if spoken:
            self.speaker.say(f"Okay, {self.brain_name()} from now on.")
        return True

    # --- choosing which local model (chat panel's Local list, or "switch to Qwen 3.6")
    def local_choices(self) -> list[tuple[str, str]]:
        """(model id, label) for every downloaded vision model, or [] if LM Studio can't say."""
        # The publisher's own models first, then modified re-uploads; alphabetical within each.
        ids = sorted(local_models.vision_models(_lm_models()),
                     key=lambda i: (local_models.modified(i), local_models.friendly(i).lower()))
        names = local_models.labels(ids)
        return [(i, names[i]) for i in ids]

    def named_local_model(self, low: str) -> str | None:
        """The local model a request like "switch to Qwen 3.6" names, if it names exactly one."""
        m = LOCAL_PICK_RE.fullmatch(low) if len(low.split()) <= 10 else None
        if not m or not local_models.could_name_a_model(m.group("name")):
            return None
        return local_models.match(m.group("name"), [i for i, _ in self.local_choices()])

    def pick_local_model(self, model: str, spoken: bool = False) -> str:
        """Make `model` the local brain and switch to it (loading it in LM Studio). Remembered for next
        launch. Returns what happened, in a sentence (also said aloud when `spoken`)."""
        name = local_models.friendly(model)

        def tell(msg: str) -> str:
            log("brain", msg)
            if spoken:
                self.speaker.say(msg)
            elif self.chat:
                self.chat.set_info(msg if len(msg) < 40 else "see the log")
            return msg

        if self.mode.model:
            who = self.mode.persona or f"{self.mode.name} mode"
            return tell(f"{who} uses its own model. Switch to another mode first.")
        if model == self.local_model and self.claude is None:
            return tell(f"I'm already using {name}.")
        before, self.local_pick = self.local_pick, model
        was_local = self.claude is None
        if self.set_brain("local", spoken=spoken):
            local_models.save(model)
            if self.chat:
                self.chat.set_current_local(model)
            return f"Using {name} now."
        # Didn't load: put back what was there. The old local model was unloaded to make room.
        self.local_pick = before
        if was_local:
            ensure_local_context(model=self.local_model)
        return f"I couldn't load {name}, so I've stayed on {self.brain_name()}."

    def pick_voice(self, voice: str) -> None:
        """A voice picked in the chat panel or by name. A persona's voice brings the persona (its
        mode, notes and brain); any other voice becomes your usual voice, leaving a persona if you're
        in one."""
        persona = next((m for m in self.modes.values() if m.voice == voice), None)
        if persona:
            self.set_mode(persona)
            return
        if self.mode.voice:
            import modes, voices

            voices.save(voice)  # so General mode comes back in the voice you picked
            self.set_mode(modes.GENERAL)
            return
        self.set_voice(voice)

    def set_voice(self, voice: str) -> None:
        """Change the voice now and keep it for next launch. It introduces itself in the new voice,
        which costs nothing: speech is made locally."""
        import voices

        if voice == self.speaker.voice_spec:
            self.speaker.say(f"This is already {voices.label(voice)}.")
            return
        try:
            self.speaker.set_voice(voice)
        except Exception as e:
            log("voice", f"can't use {voice}: {e!r}")
            self.speaker.say("Sorry, I couldn't load that voice.")
            return
        voices.save(voice)
        log("voice", f"now {voices.label(voice)} ({voice})")
        if self.chat:
            self.chat.set_current_voice(voice)
        self.speaker.say(f"Hi, I'm {voices.label(voice)}. This is how I'll sound from now on.")

    def _on_usage(self, kind: str, model: str, usage) -> None:
        log("cost", self.ledger.record(kind, model, usage))
        self._show_cost()

    def _show_cost(self) -> None:
        if self.chat and self.ledger:
            self.chat.set_info(f"${self.ledger.total:.2f} this session")
            self.chat.set_spend(f"Spent ${self.ledger.since_reset:.2f} since {costs_mod.since_label(self.ledger.csv_path or costs_mod.USAGE_CSV)}")

    def reset_spend(self) -> None:
        """The chat panel's Reset button (e.g. at the start of a billing cycle): count from $0 again."""
        if self.ledger:
            self.ledger.reset()
        else:
            costs_mod.reset_spend()
        log("cost", "spending count reset to $0.00")
        self._show_cost()

    def context_note(self) -> str:
        """What the brain must know about the controls right now, put in front of this message only
        (not kept in history, since the next message says what's true then)."""
        notes = []
        if not self.screen_on:
            how = " or ".join(filter(None, (controls.say_screen_key() and f"press {controls.say_screen_key()}",
                                            'say "share my screen"', "click Screen in the chat panel")))
            notes.append("Screen sharing is OFF: the user turned it off, so this message has no screenshot and you "
                         "can't see their screen. Don't guess what's on it and don't point at anything. Help from "
                         "what they tell you; if you really need to see it, ask them to turn screen sharing back "
                         f"on ({how}). After a step, ask them to tell you how it went, since you won't see it.")
        elif self.screen_news:
            notes.append(self.screen_news)
        if self.screen_on and self.follow == controls.FOLLOW_OFF:
            notes.append("Follow-along is OFF: you won't get automatic screenshots when their screen changes, only "
                         "when they speak. After giving a step, it's fine to ask them to tell you when it's done.")
        elif self.screen_on and self.follow > 0:
            notes.append(f"Follow-along checks are paced: at most one every {controls.follow_label(self.follow)[6:]}, "
                         "so you may see several steps' progress at once.")
        return "".join(f"[{n}] " for n in notes)

    def _ask(self, question: str, image: str | None, gen: int, auto: bool, on_show=None, on_point=None,
             source: str = "voice"):
        # Tool handlers check who this reply is for (_build_tool). A generator runs on the thread that reads it,
        # and every reply is read on one thread, so a thread-local is exact.
        _TURN.source = "watch" if auto else source
        # Decided once per reply, even if you switch models meanwhile. A private mode is always local.
        local = self.claude is None or self.mode.private
        live = question
        if not auto:
            live = self.context_note() + question  # this message only; history keeps just the question
            self.screen_news = ""
        raw = self._stream_local(live, image, gen) if local else self._stream_claude(live, image, gen, auto)
        # Points ring a spot on the real screen; commands, code and paths go to the chat panel and
        # clipboard. Neither is read out. (A Discord reply sends both somewhere else: see text_reply.)
        pointed: list = []

        def point(p):
            pointed.append(p)
            (on_point or (lambda p: self.point_at(p, image, gen, normalized=local)))(p)

        raw = split_points(raw, point)
        answer = yield from split_shows(raw, on_show or (lambda t: self.show_in_chat(t, gen)))
        if answer is None:
            return  # interrupted
        if local and image and not pointed and on_point is None and gen == self.generation:
            self.point_by_label(answer, image, gen)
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
        self.history = trim_history(self.history)

    def _stream_claude(self, question: str, image: str, gen: int, auto: bool):
        text = CLAUDE_WATCH_TEXT if auto else question
        answer = ""
        for piece in self.claude.stream(
            self.history, text, image, DONE_MARK,
            still_current=lambda: gen == self.generation,
            on_search=lambda: log("web", "searching the web"),
            memory=self.memory_text,
            recall=self._recall if self.memory else None,
            mode=self.mode_text,
            watch=auto,
            # Same tools on every call (follow-along checks too), so they all share one prompt cache.
            extra_tools=self.claude_tools() or None,
            extra_prompt=self.build_prompt() + self.notes_prompt(),
        ):
            answer += piece
            yield piece
        return answer if gen == self.generation else None

    def _recall(self, query: str) -> list[str]:
        log("memory", f"recalling: {query}")
        return self.memory.search(query)

    # --- building apps with Claude Code (builder.py), on the Claude subscription
    def build_prompt(self) -> str:
        return builder_mod.PROMPT.format(dir=builder_mod.BUILD_DIR) if self.builder else ""

    def claude_tools(self) -> list:
        """Tools besides web search and recall, in a fixed order so every call shares one prompt cache."""
        tools = [(builder_mod.TOOL, self._build_tool)] if self.builder else []
        if getattr(self, "notes", None):
            tools.append((notes_mod.TOOL, self._notes_tool))
        return tools

    # --- your notes (notes.py), as Markdown files in topic folders under a synced folder
    def notes_prompt(self) -> str:
        return notes_mod.PROMPT if getattr(self, "notes", None) else ""

    def _notes_tool(self, inp: dict) -> str:
        log("notes", f"{inp.get('action')}: " + " | ".join(str(inp[k])[:60] for k in ("folder", "title", "query") if inp.get(k)))
        out = self.notes.handle(inp)
        log("notes", out[:200])
        return out

    def _build_tool(self, inp: dict) -> str:
        """The brain's claude_code tool. 'build' and 'change' only propose: nothing the brain reads (a web page,
        the screen, a note) can start one, because only the user's own next message does (confirm_build)."""
        log("build", f"tool: {json.dumps({k: (v[:80] + '...' if isinstance(v, str) and len(v) > 80 else v) for k, v in inp.items()})}")
        source = getattr(_TURN, "source", "")
        if str(inp.get("action", "")) not in ("build", "change"):
            out = self.builder.handle(inp)  # status, stop, list
        elif source not in ("voice", "discord"):
            out = "Not proposed: builds are only for when the user asks for one, never during follow-along checks."
        elif source == "discord" and not DISCORD_BUILD:
            out = ("Not proposed: builds can't be started from Discord (WINGMAN_DISCORD_BUILD is off). "
                   "Tell them to ask for it at the PC.")
        elif not str(inp.get("brief", "")).strip():
            out = "No brief given: write the full brief first."
        else:
            self.pending_build = {"inp": dict(inp), "at": time.time()}
            out = ("Proposed, not started. It starts only if the user's next message is a go-ahead ('yes', 'go "
                   "ahead'); you can't start it yourself. Give them the one-sentence summary and the model, and ask "
                   "them to say go ahead. If they want something different, propose again with the new brief.")
        log("build", out)
        return out

    def confirm_build(self, low: str, source: str) -> str | None:
        """Called with every message from the user, before anything else sees it. If the last reply proposed a
        build and this message is a plain go-ahead, start it and return what to tell them. Any other message
        drops the proposal (the brain can propose it again), so a later, unrelated 'yes' can never start it."""
        p, self.pending_build = getattr(self, "pending_build", None), None
        if not p or not self.builder or not CONFIRM_RE.fullmatch(low) or time.time() - p["at"] > BUILD_CONFIRM_SECONDS:
            return None
        if source == "discord" and not DISCORD_BUILD:
            self.pending_build = p  # still waiting for them at the PC
            return "Builds can only be started at the PC (WINGMAN_DISCORD_BUILD is off). Say go ahead there."
        inp = p["inp"]
        out = self.builder.handle(inp)
        log("build", f"go-ahead ({source}): {out}")
        if out.startswith("Started."):
            what = (f"building {inp.get('project') or 'it'}" if inp.get("action") == "build"
                    else f"making that change")
            out = f"Okay, Claude Code is {what} on {inp.get('model') or builder_mod.DEFAULT_MODEL}. I'll keep you posted."
        return out

    def remember_exchange(self, question: str, answer: str) -> None:
        """Add a turn answered without the brain to history and memory, so the brain knows it happened."""
        self.record("user", question)
        self.record("assistant", answer)
        self.history += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        self.history = trim_history(self.history)

    def _on_build(self, kind: str, text: str) -> None:
        """Events from a running build: progress goes to the chat panel; the rest is spoken."""
        if kind == "progress":
            if self.chat:
                self.chat.set_build(text)
            return
        log("build", text)
        if kind in ("done", "failed") and self.discord and not self.mode.private:
            self.discord.send(f"**Claude Code:** {text}")  # in case you started it from your phone
        if kind in ("done", "failed") and self.chat:
            self.chat.set_build(("finished: " if kind == "done" else "stopped: ") + (self.builder.job or {}).get("name", ""))
            folder = (self.builder.job or {}).get("folder")
            if folder:
                self.chat.show(folder, copy=False)
        self.announcements.put((kind, text))

    def _announce_loop(self) -> None:
        """Speak build news one at a time, never over you or over another reply."""
        while True:
            kind, text = self.announcements.get()
            while True:
                # Held while muted (you're on a call): it speaks up once you unmute.
                quiet = self.mic_on and not (self.listener.in_speech or self.hearing or self.busy or self.speaker.speaking)
                if quiet and self.turn.acquire(timeout=0.5):
                    break
                time.sleep(0.5)
            try:
                self.speaker.say(text)
                if kind in ("done", "failed") and not self.mode.private:  # never into a sealed persona's memory
                    # So "what did it build?" and "add dark mode to it" have context.
                    self.history += [{"role": "user", "content": "[Claude Code reported back on a build]"},
                                     {"role": "assistant", "content": text}]
                    self.history = trim_history(self.history)
                    self.record("assistant", "[Claude Code] " + text)
                    self.stay_engaged()
            finally:
                self.turn.release()

    def _stream_local(self, question: str, image: str, gen: int):
        global _CURRENT_LOCAL
        mode, model = self.mode, self.local_model
        _CURRENT_LOCAL = model
        sees = local_vision(model) and bool(image)  # text-only models get no screenshot; nor does anyone with sharing off
        today = dt.date.today().strftime("%A %d %B %Y")
        if mode.private:  # sealed: its own prompt, its own notes, nothing else
            system = PRIVATE_PROMPT.format(name=mode.persona or mode.name, title=f", their {mode.title}" if mode.title else "",
                                           body=self.mode_text, vision=PRIVATE_VISION if sees else "",
                                           today=today, memory=self.memory_text)
        else:
            system = SYSTEM_PROMPT.format(
                today=today, done=DONE_MARK, name=NAME,
                pointing=LOCAL_POINTING if POINTING and sees else "",
                memory="\n\n".join(t for t in (self.mode_text, self.build_prompt().strip(),
                                                       self.notes_prompt().strip(), self.memory_text) if t))
        content = [{"type": "text", "text": question}]
        if sees:
            content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}})
        messages = [{"role": "system", "content": system}, *self.history, {"role": "user", "content": content}]
        tools = ((TOOLS if self.memory else TOOLS[:2]) + ([BUILD_TOOL_LOCAL] if self.builder and not mode.private else [])
                 + ([NOTES_TOOL_LOCAL] if getattr(self, "notes", None) and not mode.private else []))
        spoken_any = False
        answer = ""
        for round_ in range(MAX_TOOL_ROUNDS + 1):
            stream = self.llm.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools if round_ < MAX_TOOL_ROUNDS else None,
                # Qwen3-VL Instruct's recommended sampling; the presence penalty stops it looping.
                temperature=0.7,
                top_p=0.8,
                presence_penalty=1.0,
                extra_body={"top_k": 20, "repeat_penalty": 1.05, **NO_THINK},
                max_tokens=3000 if mode.private else 300,  # room for a whole story in the chat panel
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
            from claude_brain import EFFORT

            c = self.claude
            others = "" if c.watch_model == c.note_model == c.model else f"; following along: {c.watch_model}, notes: {c.note_model}"
            log("ready", f"brain: Claude ({c.model}, effort {EFFORT}{others}). Screenshots and speech go to Anthropic's API.")
            log("ready", "each Claude call's cost is logged as a 'cost' line; totals: uv run python costs.py")
        if self.claude_brain:
            log("ready", 'switch models in the chat panel ("show the panel") or say "switch to Haiku / Sonnet / Opus / local"')
        else:
            log("ready", f"brain: local ({self.local_model} in LM Studio)")
            try:
                self.llm.models.list()
            except Exception:
                log("warn", f"LM Studio not reachable at {LMSTUDIO_URL}. Start its server (lms server start).")
        if self.local_pick:  # a local model picked last time: still downloaded?
            have = [i for i, _ in self.local_choices()]
            if have and self.local_pick not in have:
                log("warn", f"{self.local_pick} (picked last time) isn't in LM Studio any more; using {MODEL}")
                self.local_pick = None
            else:
                log("ready", f"local model: {local_models.friendly(self.local_model)} (picked last time; "
                    'change it under Local in the chat panel, or say "switch to Qwen 3.6")')
        if self.claude is None:  # starting on the local model: make sure it has room for the prompt
            def check_local() -> None:
                problem = ensure_local_context(lambda: log("ready", f"loading {self.local_model} in LM Studio with a {LOCAL_CONTEXT}-token context..."),
                                               self.local_model)
                if problem:
                    log("warn", problem)
            threading.Thread(target=check_local, daemon=True, name="local-context").start()
        if self.memory:
            global RECALL
            RECALL = self.memory.search
            import memory as mem

            leftover, ns = mem.load_pending()
            if leftover:
                log("memory", "writing up notes from the last session...")
                self.transcript = leftover
                self.save_conversation(background=False, why="left over from last time", namespace=ns)
            self.load_memory()
        if CAPTURE:
            log("ready", f"WINGMAN_CAPTURE is on: follow-along screenshots are saved to {CAPTURE_DIR} for benchmarking")
        if self.builder:
            why = self.builder.check_subscription()
            log("ready", f"Claude Code builds go to {builder_mod.BUILD_DIR}, on your Claude subscription"
                if not why else f"Claude Code builds are off for now: {why}")
            if why:
                global BUILD
                self.builder, BUILD = None, None
        if self.notes:
            log("ready", f"notes are saved to {self.notes.root}")
        log("ready", f"mode: {self.mode.name} (others: {', '.join(m.name for m in self.modes.values() if m is not self.mode)})"
            + ("" if self.memory is None else f" | notes in {self.memory.namespace}"))
        import discord_bridge

        if discord_bridge.configured() == "warn":
            log("warn", "Discord is off: WINGMAN_DISCORD_OWNER must be your numeric Discord user ID (see README)")
        elif discord_bridge.configured() == "ok":
            self.discord = discord_bridge.DiscordBridge(self.text_reply, log)
            self.discord.start()
            log("ready", "Discord: connecting (only DMs from WINGMAN_DISCORD_OWNER are answered)")
        self.open_chat()
        if PANEL_AT_START and self.chat:
            self.chat.reveal()  # bottom right, without taking focus
        mic = sd.query_devices(kind="input")["name"]
        log("ready", f"mic: {mic} | interrupt by talking: {'yes' if self.barge_in else 'say my name'}")
        self.hotkeys = controls.start_hotkeys(lambda: self.set_mic(not self.mic_on),
                                              lambda: self.set_screen(not self.screen_on), log)
        keys = [f"{controls.show_key(k)} {what}" for k, what in ((controls.MUTE_KEY, "mutes / unmutes the mic"),
                                                                  (controls.SCREEN_KEY, "turns screen sharing on / off"))
                if controls.hotkey_on(k)]
        if self.hotkeys and keys:
            log("ready", "hotkeys: " + "; ".join(keys))
        log("ready", f"screen sharing: {'on' if self.screen_on else 'OFF'} | follow-along: {controls.follow_label(self.follow)}")
        if WAKE_WORD == "off":
            log("ready", "Always answering. Just talk. Ctrl+C here to quit.")
            greeting = "I'm listening. Just ask."
        else:
            log("ready", f'Say "{WAKE_WORD.title()}" to start. Follow-ups need no name for {FOLLOWUP_SECONDS:.0f}s. Ctrl+C to quit.')
            greeting = f"I'm listening. Say {WAKE_WORD.title()} whenever you need me."
            if self.mode.key != "general":
                greeting = f"{self.mode.name} mode. " + greeting
            if self.memory_text:
                greeting += " Or ask me where we left off."
        if not self.screen_on:
            greeting += " Screen sharing is off, so I can't see your screen until you turn it on."
        self.speaker.say(greeting)
        # Tuck this console window away so its own scrolling text can't look like you changing the screen.
        if os.environ.get("WINGMAN_MINIMIZE", "1") == "1":
            import ctypes

            hwnd = ctypes.windll.kernel32.GetConsoleWindow()
            if hwnd:
                ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        threading.Thread(target=self.watch_loop, daemon=True).start()
        threading.Thread(target=self._announce_loop, daemon=True, name="announce").start()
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
        if app and getattr(app, "builder", None) and app.builder.busy():
            log("build", app.builder.stop())  # don't leave Claude Code running with nobody listening
        if app and getattr(app, "ledger", None):
            log("cost", app.ledger.summary())
        sys.exit(0)
