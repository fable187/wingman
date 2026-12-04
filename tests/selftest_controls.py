"""Silent test of the privacy and pacing controls: muting, screen sharing on/off, follow-along pace.
Voice phrases, remembered settings, what the brain is told, no screenshot when sharing is off, the
paced follow-along loop, and the listener throwing audio away while muted. No API calls, no mic."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import tempfile
import threading
import time
from types import SimpleNamespace

import numpy as np

import controls
import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


def low(s: str) -> str:
    return s.lower().strip(" .!?,")


# 1. Voice phrases
for said in ["Mute.", "mute yourself", "Okay, mute the mic", "go on mute", "I'm jumping on a call",
             "I'm on a call now", "can you mute yourself please", "stop listening to me for a bit", "I'm about to get on a call"]:
    check(f"mute: {said!r}", bool(controls.MUTE_RE.fullmatch(low(said))))
for said in ["how do I mute myself in Teams", "mute the video", "I'm on a call with Microsoft support, what do I ask",
             "stop listening"]:  # plain "stop listening" stays a goodbye: you can still wake it by name
    check(f"not mute: {said!r}", not controls.MUTE_RE.fullmatch(low(said)))
for said in ["stop looking at my screen", "Turn off screen sharing.", "screen sharing off", "don't look at my screen",
             "stop sharing my screen", "screen off", "switch the screen share off", "hide my screen for now"]:
    check(f"screen off: {said!r}", bool(controls.SCREEN_OFF_RE.fullmatch(low(said))))
for said in ["how do I stop sharing my screen in Teams", "turn off the screen saver", "my screen is off"]:
    check(f"not screen off: {said!r}", not controls.SCREEN_OFF_RE.fullmatch(low(said)))
for said in ["you can look at my screen again", "share my screen", "turn screen sharing back on", "screen sharing on",
             "start screen sharing", "okay, you can see my screen"]:
    check(f"screen on: {said!r}", bool(controls.SCREEN_ON_RE.fullmatch(low(said))))
for said in ["can you see my screen", "how do I share my screen in Zoom"]:
    check(f"not screen on: {said!r}", not controls.SCREEN_ON_RE.fullmatch(low(said)))

for said, want in [("check my screen every 30 seconds", 30), ("only look at my screen every two minutes", 120),
                   ("follow along every minute", 60), ("take screenshots every 45 seconds", 45),
                   ("check every 2 seconds", controls.MIN_GAP), ("follow along live", 0),
                   ("check my screen whenever it changes", 0), ("turn off follow along", -1),
                   ("don't follow along", -1), ("only look when I ask", -1),
                   ("how do I run a backup every 30 minutes", None), ("what's on my screen", None),
                   ("watch every five minutes of the video", 300)]:
    got = controls.follow_request(low(said))
    check(f"pace: {said!r} -> {want}", got == want, str(got))

# 2. Settings: parsing, labels, remembered across launches
for s, want in [("live", 0), ("off", -1), ("30", 30), ("45s", 45), ("2m", 120), ("1", controls.MIN_GAP), ("soon", None)]:
    check(f"parse_follow {s!r}", controls.parse_follow(s) == want, str(controls.parse_follow(s)))
check("labels", [controls.follow_label(x) for x in (-1, 0, 30, 60, 120)]
      == ["off", "live", "every 30 seconds", "every minute", "every 2 minutes"])
check("key names", controls.show_key("<ctrl>+<alt>+m") == "Ctrl+Alt+M" and controls._say_key("<ctrl>+<alt>+m") == "Control Alt M")
tmp = pathlib.Path(tempfile.mkdtemp()) / "state.json"
controls.STATE = tmp
os.environ.pop("WINGMAN_FOLLOW", None); os.environ.pop("WINGMAN_SCREEN", None)
check("defaults: live, screen on", controls.start_follow() == 0 and controls.start_screen())
os.environ["WINGMAN_FOLLOW"] = "1m"
check("WINGMAN_FOLLOW=1m", controls.start_follow() == 60)
controls.save_follow(30); controls.save_screen(False)
check("remembered: 30 s, screen off", controls.start_follow() == 30 and not controls.start_screen())
controls.save_screen(True)
os.environ["WINGMAN_SCREEN"] = "off"
check("WINGMAN_SCREEN=off wins", not controls.start_screen())
os.environ.pop("WINGMAN_SCREEN"); os.environ.pop("WINGMAN_FOLLOW")
controls.save_follow(0)

# 3. A bare Wingman with a fake speaker, listener, brain and panel
said: list[str] = []
beeps: list[int] = []
c.beep = lambda f, ms=70: beeps.append(f)
panel: dict = {}
app = c.Wingman.__new__(c.Wingman)
app.speaker = SimpleNamespace(say=said.append, stop=lambda: None, speaking=False, follows=True)
app.listener = SimpleNamespace(muted=False, in_speech=False)
app.chat = SimpleNamespace(set_controls_state=lambda m, s, f: panel.update(mic=m, screen=s, follow=f),
                           reveal=lambda: panel.update(revealed=True), clear_point=lambda: panel.update(cleared=True))
app.mic_on, app.screen_on, app.follow = True, True, 0
app.screen_news, app.last_check, app.change_pending = "", 0.0, False
app.watching, app.watch_until, app.generation, app.engaged_until, app.unanswered = False, 0.0, 0, 0.0, None
app.watcher = c.ScreenWatcher()
app.history, app.claude, app.memory, app.memory_text = [], None, None, ""
app.mode = c._modes.GENERAL
app.turn, app.barge_in = threading.Lock(), False

# Mute / unmute
gen = app.generation
msg = app.set_mic(False)
check("mute: listener drops audio", app.listener.muted and not app.mic_on)
check("mute: reply under way dropped", app.generation == gen + 1)
check("mute: panel shows it, and pops up", panel.get("mic") is False and panel.get("revealed"))
check("mute by hotkey/panel: a beep, nothing spoken", beeps[-1] == 440 and not said, f"{beeps} {said}")
check("mute: says how to unmute", "Ctrl" in msg or "Control" in msg or "Mic button" in msg, msg)
app.start_watching()
check("muted: no following along", not app.watching)
fed = []
app.on_utterance = lambda a: fed.append(a)
app.hearing = 0
app.transcribe = lambda a: fed.append("transcribed") or "hello"
app.handle(np.zeros(16000, np.float32))
check("muted: audio caught at the mute is never transcribed", "transcribed" not in fed)
app.set_mic(True)
check("unmute", app.mic_on and not app.listener.muted and panel["mic"] is True and beeps[-1] == 880)
app.set_mic(False, spoken=True)
check("mute by voice: spoken confirmation", said and said[-1].startswith("Muted"), str(said[-1:]))
app.set_mic(True)

# Screen sharing off
c.SHOTS["x"] = c.Shot(0, 0, 10, 10, 10, 10, full=object())
app.start_watching()
check("watching before", app.watching)
app.set_screen(False)
check("screen off: stops following, drops kept screenshots, clears the ring",
      not app.watching and not c.SHOTS and panel.get("cleared") and panel["screen"] is False)
check("screen off: remembered", not controls.start_screen())
check("screen off: speaker may ask 'let me know when'", app.speaker.follows is False)
note = app.context_note()
check("brain told: sharing is off", "Screen sharing is OFF" in note and "no screenshot" in note, note)
shots = []
real_shot = c.screenshot_b64
c.screenshot_b64 = lambda: shots.append(1) or "img"
seen = {}
app._respond = lambda text, woke, image, gen: seen.update(image=image)
app.transcribe = lambda a: "Wingman what's this"
app.handle(np.zeros(16000, np.float32))
check("screen off: no screenshot taken for a question", not shots and seen.get("image") is None, str(seen))
app.set_screen(True)
check("screen back on", app.screen_on and controls.start_screen() and app.speaker.follows)
check("brain told once it's back", "back on" in app.context_note())
app.handle(np.zeros(16000, np.float32))
check("screen on: screenshot taken", shots and seen.get("image") == "img")
c.screenshot_b64 = real_shot

# What actually goes to the brain: the note on this message only, history keeps the bare question
sent = {}


def fake_local(question, image, gen):
    sent.update(question=question, image=image)
    yield "Sure."
    return "Sure."


app._stream_local = fake_local
app.record = lambda *a: None
app.set_screen(False)
"".join(app._ask("what should I click", None, app.generation, auto=False))
check("brain gets the note + question, no image", sent["question"].startswith("[Screen sharing is OFF")
      and sent["question"].endswith("what should I click") and sent["image"] is None)
check("history keeps just the question", app.history[-2]["content"].endswith("] what should I click")
      and "OFF" not in app.history[-2]["content"], app.history[-2]["content"])
app.set_screen(True)
"".join(app._ask("and now", "img", app.generation, auto=False))
check("first message back on says so", "back on" in sent["question"])
"".join(app._ask("next", "img", app.generation, auto=False))
check("...only once", not sent["question"].startswith("["), sent["question"])

# Claude brain: no image block when sharing is off
from claude_brain import ClaudeBrain

cb = ClaudeBrain.__new__(ClaudeBrain)
captured = {}


class Stop(Exception):
    pass


def fake_stream(**kw):
    captured.update(kw)
    raise Stop


cb.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=fake_stream)))
cb.system_prompt = lambda *a: []
for image, want in [(None, ["text"]), ("abc", ["image", "text"])]:
    try:
        list(cb._stream("claude-haiku-5-5", [], "hi", image, "<done>", lambda: True, None, "", {}, "", c.__dict__.get("Usage", None), []))
    except Stop:
        pass
    types = [b["type"] for b in captured["messages"][-1]["content"]]
    check(f"Claude message with image={image!r}: {want}", types == want, str(types))

# 4. Follow-along pace
checks = []
app.check_progress = lambda: checks.append(time.time())
app.save_due = lambda: ""
app.busy, app.hearing = False, 0
app.turn = threading.Lock()
polls = iter([True, False, True, False, False])
app.watcher.poll = lambda: next(polls, False)
app.set_follow(30)
check("pace 30 s: remembered", controls.start_follow() == 30)
app.start_watching()
app.watch_tick()  # a change settles 0 s after the question's screenshot
check("paced: change too soon waits", not checks and app.change_pending)
app.last_check -= 31
app.watch_tick()
check("paced: checked once the gap passed", len(checks) == 1 and not app.change_pending)
app.watch_tick()  # another change right away
check("paced: the next change waits again", len(checks) == 1 and app.change_pending)
app.set_follow(0)
app.start_watching()
app.watcher.poll = lambda: True
app.watch_tick()
check("live: checks straight away", len(checks) == 2)
app.set_follow(-1)
check("off: stops following, and won't start", not app.watching and (app.start_watching() or not app.watching))
check("off: brain told to ask", "Follow-along is OFF" in app.context_note())
check("off: speaker allows 'let me know when'", app.speaker.follows is False)
app.set_follow(120)
check("paced: brain told", "every 2 minutes" in app.context_note(), app.context_note())
app.set_follow(0)

# 5. Listener: muted frames never reach speech detection or the callbacks
lst = c.Listener.__new__(c.Listener)
lst.frames = __import__("queue").Queue()
lst.muted, lst.in_speech = True, False
vad_calls = []
lst.vad = SimpleNamespace(process=lambda f: vad_calls.append(1) or 0.9)
lst.on_speech_start = lambda: vad_calls.append("start")
lst.on_utterance = lambda a: vad_calls.append("utter")
for _ in range(50):
    lst.frames.put(np.zeros(512, np.float32))


class Done(Exception):
    pass


orig_get = lst.frames.get
lst.frames.get = lambda: orig_get(block=False) if not lst.frames.empty() else (_ for _ in ()).throw(Done)
real_stream = c.sd.InputStream
c.sd.InputStream = lambda **kw: SimpleNamespace(__enter__=lambda s=None: None, __exit__=lambda *a: None)


class FakeStream:
    def __init__(self, **kw): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


c.sd.InputStream = FakeStream
try:
    lst.run()
except Done:
    pass
c.sd.InputStream = real_stream
check("listener muted: 50 frames, no speech detection, no callbacks", not vad_calls, str(vad_calls[:5]))

print("\nall OK" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
