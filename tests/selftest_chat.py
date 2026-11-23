"""Chat panel checks: <show> text is split from speech, shown, copied, and doesn't steal focus.
Leaves a screenshot of the panel in chat_panel_check.png."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import ctypes
import time

import mss
import mss.tools

import wingman as c
from chat_panel import ChatPanel

# --- splitting a streamed reply, with tags broken across chunks
shown = []
pieces = ["Run this in the terminal. <sh", "ow>az group create ", "--name rg-a --location eastus</sh", "ow> That makes the group. ",
          "Then <show>az storage account create -n sta -g rg-a</show>"]
spoken = "".join(c.split_shows(iter(pieces), shown.append))
assert shown == ["az group create --name rg-a --location eastus", "az storage account create -n sta -g rg-a"], shown
assert "<" not in spoken and "az group" not in spoken, spoken
print("split from speech:", repr(spoken))
assert c.history_text("Paste <show>ls | grep *.py</show> now.") == "Paste [put in the chat panel and copied: ls | grep *.py] now."
print("tag splitting and history text: OK")

# --- the real panel
user32 = ctypes.windll.user32
before = user32.GetForegroundWindow()
p = ChatPanel()
p.show("az group create --name rg-shoebox --location eastus")
p.show("Get-ChildItem $env:USERPROFILE\\Downloads | Sort-Object Length -Descending | Select-Object -First 10")
time.sleep(1.5)
assert user32.GetForegroundWindow() == before, "panel stole focus"
print("appears without stealing focus: OK")
clip = p.root.clipboard_get()
assert clip.startswith("Get-ChildItem"), clip
print("newest item is on the clipboard: OK")
with mss.mss() as s:
    mon = s.monitors[1]
    w, h = 700, 560
    box = {"left": mon["left"] + mon["width"] - w, "top": mon["top"] + mon["height"] - h, "width": w, "height": h}
    shot = s.grab(box)
    mss.tools.to_png(shot.rgb, shot.size, output="chat_panel_check.png")
print("screenshot: chat_panel_check.png")
