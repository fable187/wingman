"""Silent test of shorthand speech: long IDs, serials, numbers and paths are said briefly, ordinary
words and names are left alone, and history keeps the exact text. No API calls, no audio."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"

import wingman as c

failures = 0


def check(said: str, want: str) -> None:
    global failures
    got = c.shorten_for_speech(said)
    ok = got == want
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {said!r}" + ("" if ok else f"\n       got  {got!r}\n       want {want!r}"))


# Shortened
check("The subscription is 3f2b9c1d-8e4a-4b6c-9d2e-1a7f5c3b9c1d.", "The subscription is the ID ending in 9 C 1 D.")
check("Its serial is SN4F2A9B7C1D on the label.", "Its serial is the one ending in 7 C 1 D on the label.")
check("The key starts with sk-ant-a1b2c3d4e5f6g7h8.", "The key starts with the one ending in G 7 H 8.")
check(r"Open C:\Users\Gaelan\projects\wingman\tools\watch_bench.py next.", "Open watch bench dot py in the tools folder next.")
check("It's src/utils/helpers.py that matters.", "It's helpers dot py in the utils folder that matters.")
check(r"Go to D:\tools\memforge\server and run it.", "Go to the server folder, inside memforge and run it.")
check("Call 504-555-0123 about it.", "Call the number ending in 0 1 2 3 about it.")
check("The account is 004417829933.", "The account is the number ending in 9 9 3 3.")
check("Card 4111 1111 1111 1234 expired.", "Card the number ending in 1 2 3 4 expired.")
# Left alone
for same in ["Click stshoebox01 in the list.", "Pick Standard_LRS as the redundancy.", "It's on AZ-104 and AZ-305.",
             "That's 1,201 customers on feeder F-07.", "It costs $1200000 a year.", "Use TCP/IP/UDP settings.",
             "The date was 24/11/2026.", "Version 2.12.0 of the SDK.", "rg-shoebox-dev-eastus is the resource group.",
             "Go to https://portal.azure.com/#home now.", "Copilot, the meeting is at 9:00 tomorrow.",
             "and/or both work", "the guardrail dpjhotmmfkpw is ready"]:
    check(same, same)

# What the voice actually gets (Speaker._voice): URL dropped, path shortened, cleanup applied
voiced = []
spk = c.Speaker.__new__(c.Speaker)
spk.stop_flag = c.threading.Event()
from types import SimpleNamespace
spk.tts = SimpleNamespace(create=lambda s, **k: (voiced.append(s), ([0.0], 24000))[1])  # no real voice
spk.style, spk.spoken, spk.recent = ("v", "en-us"), "", []
c.sd.wait = lambda: None
c.sd.play = lambda *a, **k: None
spk._voice(r"Open C:\code\wingman\tools\watch_bench.py, see https://example.com/a1b2c3d4e5f6g7 too.")
ok = voiced == ["Open watch bench dot py in the tools folder, see too."]
failures += not ok
print(("OK  " if ok else "FAIL") + f" voiced: {voiced}")

# History keeps the exact text; only speech is shortened
check_hist = c.history_text("Its serial is SN4F2A9B7C1D.") == "Its serial is SN4F2A9B7C1D."
print(("OK  " if check_hist else "FAIL") + " history keeps the exact serial")
failures += not check_hist

print("\nall passed" if not failures else f"\n{failures} FAILED")
sys.exit(1 if failures else 0)
