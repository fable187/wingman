"""Silent test of cost logging, the per-call model choice, and benchmark capture. No API calls:
a fake Anthropic client stands in for the real one."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
import base64
import csv
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import costs
from claude_brain import ClaudeBrain

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# 1. Prices
u = costs.Usage(input=1_000_000)
check("opus input $4/M", costs.price("claude-opus-5-5", u) == 4.0)
check("opus-5-5 not priced as opus-5", costs.price("claude-opus-5-5", costs.Usage(output=1_000_000)) == 20.0)
check("haiku", abs(costs.price("claude-haiku-5-5", costs.Usage(input=2000, output=200)) - 0.0003) < 1e-9)
check("cache read + search", abs(costs.price("claude-opus-5-5", costs.Usage(cache_read=1_000_000, searches=2)) - 0.22) < 1e-9)
check("unknown model has no price", costs.price("claude-something-else", u) is None)
api_usage = NS(input_tokens=10, output_tokens=5, cache_read_input_tokens=None, cache_creation_input_tokens=3,
               server_tool_use=NS(web_search_requests=1))
acc = costs.Usage(); acc.add(api_usage); acc.add(NS(input_tokens=1, output_tokens=1))
check("Usage.add sums and tolerates missing fields", (acc.input, acc.output, acc.cache_write, acc.searches) == (11, 6, 3, 1))

# 2. Ledger
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "usage.csv"
    ledger = costs.Ledger(path)
    line = ledger.record("watch", "claude-haiku-5-5", costs.Usage(input=1500, cache_read=3000, output=40))
    ledger.record("ask", "claude-opus-5-5", costs.Usage(input=2000, output=300, searches=1))
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    check("ledger line", "haiku-5-5" in line and "3,000 cached" in line and "session $" in line, line)
    check("usage.csv rows", len(rows) == 2 and rows[1]["kind"] == "ask" and float(rows[1]["dollars"]) > 0.01)
    check("summary", "ask $" in ledger.summary() and "watch $" in ledger.summary(), ledger.summary())


# 3. ClaudeBrain with a fake client
class FakeStream:
    def __init__(self, kw, text, model):
        self.kw, self.text, self.model = kw, text, model
        self.current_message_snapshot = NS(usage=NS(input_tokens=900, output_tokens=7))

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def __iter__(self):
        for word in self.text.split(" "):
            yield NS(type="text", text=word + " ")

    def get_final_message(self):
        return NS(stop_reason="end_turn", content=[], model=self.model,
                  usage=NS(input_tokens=1000, output_tokens=50, cache_read_input_tokens=2000))


calls = []


def fake_stream(**kw):
    calls.append(kw)
    return FakeStream(kw, "Nice, now click Save. Then you're done.", kw["model"])


brain = ClaudeBrain(model="claude-opus-5-5", watch_model="claude-haiku-5-5", note_model="claude-haiku-5-5")
brain.client = NS(beta=NS(messages=NS(stream=fake_stream)),
                  messages=NS(create=lambda **kw: (calls.append(kw), NS(
                      model=kw["model"], content=[NS(type="text", text="A note.")],
                      usage=NS(input_tokens=400, output_tokens=60)))[1]))
reports = []
brain.on_usage = lambda kind, model, u: reports.append((kind, model, u))

args = ([], "question", base64.b64encode(b"x").decode(), "<done>")
text = "".join(brain.stream(*args, still_current=lambda: True))
check("ask uses the main model with fallbacks", calls[-1]["model"] == "claude-opus-5-5" and calls[-1].get("fallbacks") == "default")
check("ask reported", reports[-1][0] == "ask" and reports[-1][2].input == 1000 and reports[-1][2].cache_read == 2000)

"".join(brain.stream(*args, still_current=lambda: True, watch=True))
kw = calls[-1]
check("watch uses the watch model", kw["model"] == "claude-haiku-5-5")
check("haiku: no fallbacks, basic web search", "fallbacks" not in kw and "betas" not in kw
      and kw["tools"][0]["type"] == "web_search_20250305", str({k: kw[k] for k in kw if k != "messages"})[:200])
check("watch reported", reports[-1][:2] == ("watch", "claude-haiku-5-5"))

n = 0
def still():
    global n
    n += 1
    return n < 3
"".join(brain.stream(*args, still_current=still))
check("interrupted reply still reported", reports[-1][0] == "ask" and reports[-1][2].input == 900, str(reports[-1]))

check("note uses the note model", brain.write_note("transcript") == "A note." and calls[-1]["model"] == "claude-haiku-5-5"
      and reports[-1][:2] == ("note", "claude-haiku-5-5"))

# 4. Benchmark capture and replay logic
import wingman as w  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import watch_bench as bench  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    w.CAPTURE_DIR = bench.BENCH = Path(tmp) / "bench"
    img = base64.b64encode(open(Path(w.__file__).with_name("chat_panel_check.png"), "rb").read()).decode() \
        if Path(w.__file__).with_name("chat_panel_check.png").exists() else base64.b64encode(b"jpeg").decode()
    ctx = {"time": "t", "mode": "azure", "mode_text": "m", "memory_text": "", "brain": "claude-haiku-5-5",
           "history": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "Click the Overview tab."}]}
    w.capture_check(img, ctx, "")
    saved = bench.samples()
    check("capture saves screenshot + context", len(saved) == 1 and saved[0][1]["said"] == "" and saved[0][0].with_suffix(".jpg").exists())
    js, data = saved[0]
    data["label"] = "wait"; js.write_text(json.dumps(data), encoding="utf-8")
    check("labelled samples", len(bench.samples(labelled_only=True)) == 1)
    check("last step", bench.last_step(data) == "Click the Overview tab.")

check("decide: WAIT is quiet", bench.decide(iter(["WA", "IT"]), "")[0] is True)
check("decide: empty is quiet", bench.decide(iter([]), "")[0] is True)
quiet, said, _ = bench.decide(iter(["Nice, you're in. ", "Now click <show>az group list</show> Save."]), "")
check("decide: a real step speaks, show text not spoken", not quiet and "az group" not in said, said)
check("decide: a repeat of the last step is quiet", bench.decide(iter(["Click the Overview tab."]), "Click the Overview tab.")[0] is True)

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
