"""Silent test of the spending counter: "Spent $X since <date>" in the chat panel, carried across restarts,
and the two-click Reset button. Uses a temporary state file and usage log: your real ones are never touched."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
import datetime as dt
import tempfile
import time
from types import SimpleNamespace as NS

import costs
import wingman as w

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


tmp = pathlib.Path(tempfile.mkdtemp())
costs.STATE = tmp / "state.json"
csv_path = tmp / "usage.csv"
u = costs.Usage(input=2000, cache_read=10000, output=100)  # an Opus question, about 1.2 cents
one = costs.price("claude-opus-5-5", u)

# 1. Counting
ledger = costs.Ledger(csv_path)
check("starts at zero", ledger.since_reset == 0)
ledger.record("ask", "claude-opus-5-5", u)
ledger.record("ask", "claude-opus-5-5", u)
check("adds each call", abs(ledger.since_reset - 2 * one) < 1e-9)
check("never reset: counts all of usage.csv, from its first day",
      costs.since_label(csv_path) == f"{dt.date.today().day} {dt.date.today():%b}")
check("carries across a restart", abs(costs.Ledger(csv_path).since_reset - 2 * one) < 1e-6)

# 2. Reset (a call in the same second, before the reset, isn't counted after it)
ledger.reset()
check("reset: back to zero", ledger.since_reset == 0 and costs.spent_since(costs.get_reset(), csv_path) == 0)
ledger.record("ask", "claude-opus-5-5", u)
check("counts from the reset", abs(ledger.since_reset - one) < 1e-9)
check("...after a restart too", abs(costs.Ledger(csv_path).since_reset - one) < 1e-6)
check("usage.csv kept in full", len(costs._rows(csv_path)) == 3)
csv_path.unlink()
check("usage.csv deleted: no crash", costs.Ledger(csv_path).since_reset == 0)

# 3. Wingman shows it, and the panel's Reset resets it
panel = {}
app = w.Wingman.__new__(w.Wingman)
app.ledger = costs.Ledger(csv_path)
app.chat = NS(set_info=lambda t: panel.update(info=t), set_spend=lambda t: panel.update(spend=t))
app.ledger.record("ask", "claude-opus-5-5", u)
app._show_cost()
check("panel: session cost and spent since reset", panel["info"] == "$0.01 this session"
      and panel["spend"].startswith("Spent $0.01 since "), str(panel))
app.reset_spend()
check("Reset: panel shows $0.00", panel["spend"].startswith("Spent $0.00 since "), panel["spend"])

# 4. The real panel: Reset needs two clicks
from chat_panel import ChatPanel

p = ChatPanel()
resets = []
p.set_spend("Spent $3.21 since 1 Dec")
p.set_spend_reset(lambda: resets.append(1))
time.sleep(0.3)
p.root.after(0, lambda: p._click_reset(p.on_reset))  # what a click on Reset runs
time.sleep(0.2)
check("one click: asks to confirm, nothing reset", not resets and "again" in p.spend_reset.cget("text"))
time.sleep(4.3)
check("unconfirmed: goes back to Reset", p.spend_reset.cget("text") == "Reset" and not resets)
p.root.after(0, lambda: p._click_reset(p.on_reset))  # what a click on Reset runs
time.sleep(0.2)
p.root.after(0, lambda: p._click_reset(p.on_reset))  # what a click on Reset runs
time.sleep(0.3)
check("two clicks: resets", resets == [1] and p.spend_reset.cget("text") == "Reset")
check("label shown", p.spend_label.cget("text") == "Spent $3.21 since 1 Dec")

print("\nall OK" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
