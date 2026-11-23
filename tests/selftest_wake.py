"""Checks for the 'Thanks for watching' / ignored-after-goodbye fixes. Silent, no API calls."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
import os; os.environ.setdefault("WINGMAN_MEMORY", "off")  # never write test chatter into real memory
import time

import wingman as c

for s in ["Thanks for watching!", "Thank you so much for watching.", "Please subscribe", "Subtitles by the Amara.org community"]:
    assert c.HALLUCINATION_RE.search(s.lower().strip(" .!?")), s
for s in ["Thanks, that helped", "Thank you!", "watching the logs now"]:
    assert not c.HALLUCINATION_RE.search(s.lower()), s
print("speech-to-text noise filter: OK")

for s in ["You still there?", "Are you there?", "Hello?", "Can you hear me?", "Okay, stop being ignored."]:
    assert c.ADDRESSED_RE.search(s), s
assert not c.ADDRESSED_RE.search("Here we go, let's look at pipelines.")
print("talking-to-me detection: OK")

for s in ["Wingman, are you there", "wing man what now", "Hey Wingmen", "Wing-man, hello"]:
    assert c.WAKE_RE.search(s), s
cop = c.wake_regex("copilot")
for s in ["Co-pilot, are you there", "copilot what now", "Hey Copilots", "copy lot, hello"]:
    assert cop.search(s), s
assert c.wake_regex("jeeves").search("Hey Jeeves, what's this?")
assert not c.WAKE_RE.search("the wing of the plane")
print("wake word variants: OK")

# Run the real handler with transcription stubbed out.
cp = c.Wingman()
said: list[str] = []
cp.speaker.say = lambda t: said.append(t)
cp.speaker.say_stream = lambda p: (lambda s: (said.append(s), s)[1])("".join(p))
cp.ask = lambda q, img, g, auto=False: iter([f"ANSWER: {q}"])
c.screenshot_b64 = lambda: ""


def hear(text):
    said.clear()
    cp.transcribe = lambda audio: text
    cp.handle(None)
    return said[:]


hear("Hey Wingman, where are pipelines?")
assert cp.engaged
assert hear("Thank you!") == ["ANSWER: Thank you!"] and cp.engaged, "plain thanks must not end the chat"
print("'thank you' keeps the conversation going: OK")
assert hear("Thanks for watching!") == [] and cp.engaged, "hallucination must be dropped"
print("'Thanks for watching!' dropped, still engaged: OK")
hear("Okay, that's all.")
assert not cp.engaged
print("'that's all' ends it: OK")
assert hear("Here we go, let's look at pipelines.") == []
r = hear("You still there?")
assert r == ["ANSWER: You still there"] and cp.engaged, r
print("'you still there?' after a goodbye brings it back: OK")
