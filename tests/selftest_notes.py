"""Silent test of notes (notes.py): saving into topic folders, matching near-duplicate folder names, the
round trip before a new folder is made, appending, finding, listing, and the wiring into both brains.
Writes only to a temporary folder; no API calls."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off"); os.environ["WINGMAN_SESSION_LOG"] = "off"
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
import datetime as dt
import tempfile
from types import SimpleNamespace as NS

import notes as n

failures = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failures
    failures += not ok
    print(f"{'OK  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


tmp = pathlib.Path(tempfile.mkdtemp(prefix="wingman-notes-"))
clock = [dt.datetime(2026, 12, 4, 14, 3)]
notes = n.Notes(tmp, now=lambda: clock[0])

# 1. Names
check("clean: lowercase words capitalised", n.clean_name("company ideas") == "Company Ideas", n.clean_name("company ideas"))
check("clean: LinkedIn and AZ-104 kept", n.clean_name("LinkedIn posts for AZ-104") == "LinkedIn Posts For AZ-104",
      n.clean_name("LinkedIn posts for AZ-104"))
check("clean: no path tricks", "/" not in n.clean_name("../../etc/passwd") and "\\" not in n.clean_name("a\\b")
      and not n.clean_name("..").startswith("."), n.clean_name("../../etc/passwd"))

# 2. First note: no folders yet, so the folder is made straight away
out = notes.save("company ideas", "dog-walking marketplace", "Uber for dog walkers, vetted by reviews.")
f = tmp / "Company Ideas" / "2026-12-04 Dog-walking Marketplace.md"
check("first save creates the folder", f.is_file() and "new folder" in out, out)
check("note has title, time and text", f.read_text(encoding="utf-8").startswith("# Dog-walking Marketplace\n\n*2026-12-04 14:03*")
      and "Uber for dog walkers" in f.read_text(encoding="utf-8"))

# 3. Near-duplicates go into the existing folder
for said in ["Company Ideas", "company-ideas", "Company Idea", "COMPANY IDEAS", "Compnay Ideas"]:
    check(f"matches existing: {said!r}", notes.match_folder(n.clean_name(said)) == "Company Ideas", str(notes.match_folder(said)))
out = notes.save("company idea", "Meal kits", "Meal kits for students.")
check("near-duplicate saved in existing folder", (tmp / "Company Ideas" / "2026-12-04 Meal Kits.md").is_file()
      and "new folder" not in out and notes.folders() == ["Company Ideas"], out)

# 4. A new name isn't created until the brain confirms it
out = notes.save("LinkedIn Posts", "Hiring lessons", "Three things I learned hiring.")
check("unknown folder: nothing saved, folders listed", "Company Ideas" in out and "Nothing was saved" in out
      and notes.folders() == ["Company Ideas"], out)
out = notes.save("LinkedIn Posts", "Hiring lessons", "Three things I learned hiring.", new_folder=True)
check("new_folder creates it", notes.folders() == ["Company Ideas", "LinkedIn Posts"] and "new folder" in out, out)
check("not merged with an unrelated folder", notes.match_folder("Linked Lists") is None, str(notes.match_folder("Linked Lists")))
out = notes.save("Startup Ideas", "Pet insurance", "Cheaper pet insurance.", new_folder=True)
check("new_folder on the first try still shows the existing folders", "Nothing was saved" in out
      and "Startup Ideas" not in notes.folders(), out)
out = notes.save("Company Ideas", "Pet insurance", "Cheaper pet insurance.")
check("so the brain can pick the folder that fits", "new folder" not in out and "Startup Ideas" not in notes.folders(), out)

# 5. Same title twice the same day: a second file, not an overwrite
notes.save("LinkedIn Posts", "Hiring lessons", "A different draft.")
check("same title: numbered copy", (tmp / "LinkedIn Posts" / "2026-12-04 Hiring Lessons (2).md").is_file())

# 6. Append
clock[0] = dt.datetime(2026, 12, 5, 9, 0)
out = notes.append("dog walking marketplace", "Could charge walkers a subscription.")
body = f.read_text(encoding="utf-8")
check("append finds the note by title", "Could charge walkers" in body and "*Added 2026-12-05 09:00*" in body, out)
out = notes.append("hiring lessons", "More.")
check("append: ambiguous title asks which", "Several notes" in out, out)
out = notes.append("quantum toaster", "x")
check("append: no match saves nothing", "No note" in out, out)

# 7. Find and list
out = notes.find("walkers subscription")
check("find returns the note with its folder", out.startswith("[Company Ideas/2026-12-04 Dog-walking Marketplace]"), out[:80])
check("find: no match", "No notes matched" in notes.find("zebra"))
check("list folders with counts", notes.overview() == "Folders: Company Ideas (3), LinkedIn Posts (2)", notes.overview())
check("list one folder", notes.overview("company ideas").startswith("Company Ideas (3 notes"), notes.overview("company ideas"))

# 8. The tool entry point
check("handle: save", "Saved" in notes.handle({"action": "save", "folder": "Company Ideas", "title": "X", "text": "y"}))
check("handle: empty text", "Nothing to save" in notes.handle({"action": "save", "folder": "Company Ideas", "text": " "}))
check("handle: unknown action", "Unknown action" in notes.handle({"action": "delete"}))
check("everything stayed inside the notes folder", all(tmp in p.resolve().parents for p in tmp.rglob("*")))

# 9. Wiring into Wingman
os.environ["WINGMAN_NOTES_PATH"] = str(tmp)
import wingman as w

app = w.Wingman.__new__(w.Wingman)
app.builder, app.notes = None, notes
names = [d["name"] for d, _ in app.claude_tools()]
check("Claude gets the notes tool", names == ["notes"], str(names))
check("tool definition doesn't change as folders appear (prompt cache)",
      app.claude_tools()[0][0] is n.TOOL and "Hiring" not in str(n.TOOL))
check("Claude is told about notes", "notes tool" in app.notes_prompt())
w.NOTES = app._notes_tool
check("local brain dispatches the notes tool", "Folders:" in w.run_tool("notes", {"action": "list"}))
app.notes = None
check("notes off: no tool, no prompt", app.claude_tools() == [] and app.notes_prompt() == "")
check("default path honours WINGMAN_NOTES_PATH", n.default_dir() == tmp)

print(f"\n{'all passed' if not failures else f'{failures} failed'}  (notes in {tmp})")
sys.exit(1 if failures else 0)
