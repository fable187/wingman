"""Silent test of the cost savers: prompt-cache breakpoints (system prompt, notes, history), history trimmed
in steps so the cache survives, and the cheap follow-along gate (Haiku decides WAIT; the main model only
writes a reply when there's something to say). The API is faked: nothing is billed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
for k in ("WINGMAN_WATCH_MODEL", "WINGMAN_NOTE_MODEL", "WINGMAN_WATCH_GATE"):
    os.environ.pop(k, None)
from types import SimpleNamespace as NS

import wingman as w
from claude_brain import ClaudeBrain

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


def marks(blocks) -> list[int]:
    return [i for i, b in enumerate(blocks) if isinstance(b, dict) and "cache_control" in b]


brain = ClaudeBrain(model="claude-opus-5-5")

# 1. System prompt: a breakpoint before the notes, so a new note doesn't re-cache the whole prompt
sp = brain.system_prompt("<done>", memory="notes", mode="mode text")
check("with notes: breakpoints before and after them", marks(sp) == [1, 2], str(marks(sp)))
sp = brain.system_prompt("<done>", mode="mode text")
check("no notes: one breakpoint at the end", marks(sp) == [1], str(marks(sp)))

# 2. Messages: a breakpoint on the last history turn, not on this message; history itself untouched
history = [{"role": "user", "content": "[earlier] open settings"}, {"role": "assistant", "content": "Click Start."}]
msgs = ClaudeBrain.messages(history, "next?", "img")
check("last history turn is a cache point", msgs[1]["content"][0].get("cache_control") == {"type": "ephemeral"})
check("earlier turns untouched", msgs[0] is history[0])
check("history list not modified", history[1]["content"] == "Click Start.")
check("this message: image then text, no cache point", [b["type"] for b in msgs[-1]["content"]] == ["image", "text"]
      and not marks(msgs[-1]["content"]))
check("no history: just this message", len(ClaudeBrain.messages([], "hi", None)) == 1)
check("empty last turn: no cache point (the API rejects empty text blocks)",
      not isinstance(ClaudeBrain.messages([{"role": "assistant", "content": ""}], "hi", None)[0]["content"], list))
check("at most 4 breakpoints in a request", len(marks(brain.system_prompt("<done>", memory="n", mode="m")))
      + sum(len(marks(m["content"])) for m in msgs if isinstance(m["content"], list)) <= 4)

# The next request's history ends with the same turns, so its prefix matches what this one cached
history2 = history + [{"role": "user", "content": "[earlier] next?"}, {"role": "assistant", "content": "Now Display."}]
msgs2 = ClaudeBrain.messages(history2, "and then?", "img2")
check("next request: same text up to the previous cache point",
      msgs2[1]["content"] == msgs[1]["content"][0]["text"] and msgs2[0] == msgs[0])

# 3. History trimmed in steps
h = [{"role": "user" if i % 2 == 0 else "assistant", "content": str(i)} for i in range(w.HISTORY_TURNS * 4)]
check("grows to 2x without trimming", w.trim_history(h) is h)
h2 = h + [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}]
t = w.trim_history(h2)
check("then drops back to HISTORY_TURNS exchanges", len(t) == w.HISTORY_TURNS * 2 and t[0]["role"] == "user", str(len(t)))

# 4. The follow-along gate
calls: list[tuple[str, str]] = []
reports = []


class GateStream:
    def __init__(self, reply):
        self.reply = reply
        self.current_message_snapshot = NS(usage=NS(input_tokens=1500, output_tokens=3, cache_read_input_tokens=9000))

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def __iter__(self):
        if isinstance(self.reply, Exception):
            raise self.reply
        for word in self.reply.split(" "):
            yield NS(type="text", text=word + " ")


class BigStream:
    def __init__(self, kw): self.kw = kw
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def __iter__(self):
        yield NS(type="text", text="Nice, now click Create.")

    def get_final_message(self):
        return NS(stop_reason="end_turn", content=[], model=self.kw["model"],
                  usage=NS(input_tokens=2000, output_tokens=20, cache_read_input_tokens=10000))


gate_reply = ["WAIT"]


def gate_stream(**kw):
    calls.append(("gate", kw["model"]))
    return GateStream(gate_reply[0])


def big_stream(**kw):
    calls.append(("watch", kw["model"]))
    return BigStream(kw)


def wire(b):
    b.client = NS(messages=NS(stream=gate_stream), beta=NS(messages=NS(stream=big_stream)),
                  with_options=lambda **kw: NS(messages=NS(stream=gate_stream)))
    b.on_usage = lambda kind, model, u: reports.append((kind, model))


wire(brain)


def check_once(b):
    calls.clear(); reports.clear()
    return "".join(b.stream(history, w.CLAUDE_WATCH_TEXT, "img", "<done>", still_current=lambda: True, watch=True))


out = check_once(brain)
check("gate says WAIT: quiet, Opus never asked", w.is_wait(out) and calls == [("gate", "claude-haiku-5-5")], str(calls))
check("gate call logged as 'gate'", reports == [("gate", "claude-haiku-5-5")], str(reports))
gate_reply[0] = "Nice, you're in Display settings now, so click Scale."
out = check_once(brain)
check("gate has something to say: Opus writes the reply (and points)",
      calls == [("gate", "claude-haiku-5-5"), ("watch", "claude-opus-5-5")] and "Create" in out, str(calls))
gate_reply[0] = "Wait, that opened Sound instead."
check_once(brain)
check("'Wait, that opened...' isn't a WAIT", calls[-1] == ("watch", "claude-opus-5-5"))
gate_reply[0] = RuntimeError("network")
check_once(brain)
check("gate fails: Opus answers anyway", calls[-1] == ("watch", "claude-opus-5-5"))
gate_reply[0] = "WAIT"
calls.clear()
"".join(brain.stream(history, "what's this?", "img", "<done>", still_current=lambda: True))
check("your own questions skip the gate", calls == [("watch", "claude-opus-5-5")], str(calls))
haiku = ClaudeBrain(model="claude-opus-5-5"); haiku.set_model("claude-haiku-5-5"); wire(haiku)  # as "switch to Haiku" does
check_once(haiku)
check("watch model is Haiku already: no gate", calls == [("watch", "claude-haiku-5-5")], str(calls))
nogate = ClaudeBrain(model="claude-opus-5-5", gate=""); wire(nogate)
check_once(nogate)
check("gate off (watch_bench): straight to the model", calls == [("watch", "claude-opus-5-5")], str(calls))
check("costs.py prices a gate call", __import__("costs").price("claude-haiku-5-5", __import__("costs").Usage()) is not None)

print("\nall OK" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
