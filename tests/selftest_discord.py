"""Silent test of chatting over Discord: message splitting, and Wingman's text replies (shared history,
show blocks as code, points described, private modes refused, never interrupting a spoken reply).
No Discord connection and no API calls: the brain is faked."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import threading
from types import SimpleNamespace

import discord_bridge as db
import wingman as c

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# 1. Splitting into Discord-sized messages
check("short stays whole", db.chunks("hello") == ["hello"])
check("empty gets a placeholder", db.chunks("") == ["(no reply)"])
long = "\n".join(f"line {i} " + "x" * 80 for i in range(100))
parts = db.chunks(long)
check("long split under the limit", len(parts) > 1 and all(len(p) <= db.LIMIT for p in parts), str([len(p) for p in parts]))
check("nothing lost", "\n".join(parts).count("line ") == 100)
code = "Here you go:\n```\n" + "\n".join("echo " + "y" * 90 for _ in range(60)) + "\n```\nDone."
parts = db.chunks(code)
check("code fence closed and reopened across messages",
      len(parts) > 1 and all(p.count("```") % 2 == 0 for p in parts), str([p.count("```") for p in parts]))
huge = db.chunks("z" * 5000)
check("one enormous line hard-split", len(huge) == 3 and all(len(p) <= db.LIMIT for p in huge), str([len(p) for p in huge]))

# 2. Config
for env, want in [({}, ""), ({"WINGMAN_DISCORD_TOKEN": "t"}, "warn"),
                  ({"WINGMAN_DISCORD_TOKEN": "t", "WINGMAN_DISCORD_OWNER": "@me"}, "warn"),
                  ({"WINGMAN_DISCORD_TOKEN": "t", "WINGMAN_DISCORD_OWNER": "123456789012345678"}, "ok")]:
    for k in ("WINGMAN_DISCORD_TOKEN", "WINGMAN_DISCORD_OWNER"):
        os.environ.pop(k, None)
    os.environ.update(env)
    check(f"configured {env}", db.configured() == want, db.configured())

# 3. Text replies
seen = []  # what the fake brain was asked


def fake_stream(self, question, image, gen, auto):
    seen.append((question, image))
    if "storage" in question:
        yield "Run this in the terminal: <sh"
        yield "ow>az storage account list</show> then pick yours"
        yield ' <point x="10" y="20">Create</point>.'
    elif "slow" in question:
        self.generation += 1  # they spoke at the PC mid-reply
        yield "Half an ans"
    else:
        yield "Sure thing. <done>"
    return "done"


c.Wingman._stream_claude = fake_stream
c.screenshot_b64 = lambda: "SHOT"
app = c.Wingman.__new__(c.Wingman)  # no mic, voice or models
app.claude = app.claude_brain = SimpleNamespace()
app.history, app.generation, app.turn = [], 0, threading.Lock()
app.memory, app.chat, app.transcript = None, None, []
app.last_exchange = 0.0
app.mode = c._modes.GENERAL
app.point_at = lambda *a, **k: check("points don't ring the real screen", False)
app.show_in_chat = lambda *a, **k: check("shows don't go to the panel", False)

r = app.text_reply("how do I list my storage accounts")
check("asked with the Discord note", seen[-1][0].startswith(c.DISCORD_NOTE) and seen[-1][1] == "SHOT")
check("show block becomes a code block", "```\naz storage account list\n```" in r, r)
check("point described", "**Create**" in r, r)
check("no raw tags", "<show>" not in r and "<point" not in r, r)
check("joins the shared history", len(app.history) == 2 and "storage" in app.history[0]["content"], str(app.history))

r = app.text_reply("thanks")
check("done mark stripped", r == "Sure thing.", r)

c.screenshot_b64 = lambda: (_ for _ in ()).throw(OSError("locked"))
app.text_reply("hello again")
check("locked PC: blank screenshot stands in", seen[-1][1] == c.BLANK_SHOT)

before = len(app.history)
r = app.text_reply("a slow one")
check("interrupted by voice: says so, no history", "talking to me at the PC" in r and len(app.history) == before, r)

said_before = len(seen)
r = app.text_reply("start over")
check("start over clears history without asking the brain", app.history == [] and len(seen) == said_before, r)

app.set_brain = lambda key, spoken=False: setattr(app, "picked", key)
app.brain_name = lambda: "Haiku 5.5"
r = app.text_reply("switch to Haiku")
check("model switch", getattr(app, "picked", None) == "haiku" and "Haiku" in r, r)

# Waits for a spoken reply in progress rather than cutting it off
app.turn.acquire()
out = []
t = threading.Thread(target=lambda: out.append(app.text_reply("hi")))
t.start()
t.join(0.3)
check("waits for the reply under way", t.is_alive() and not out)
app.turn.release()
t.join(2)
check("then answers", out == ["Sure thing."], str(out))

app.mode = SimpleNamespace(private=True, persona="Nicole", name="Creative Studio")
n = len(seen)
r = app.text_reply("write me something")
check("private persona refuses Discord, brain never asked", "local-only" in r and len(seen) == n, r)

print("\nall good" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
