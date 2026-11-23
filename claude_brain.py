"""Claude as Wingman's brain: sees the screenshot, hears the transcript, answers in speech-sized text.

Selected with WINGMAN_BRAIN=claude (see start.bat). Needs ANTHROPIC_API_KEY in the environment.
Screenshots and transcripts are sent to Anthropic's API; nothing is written to disk here.
"""

from __future__ import annotations

import datetime as dt
import os

import anthropic

MODEL = os.environ.get("WINGMAN_CLAUDE_MODEL", "claude-opus-5-5")
# Thinking depth. "low" keeps voice replies quick; "medium" thinks harder on tricky problems but is slower.
EFFORT = os.environ.get("WINGMAN_CLAUDE_EFFORT", "low")
NAME = os.environ.get("WINGMAN_NAME", "Wingman")

SYSTEM = """You are {name}, a voice assistant that sits beside the user and helps them use their Windows 11 PC. You're a sharp, friendly expert, and you talk like one: relaxed, plain, brief.

How this conversation works:
- The user speaks; you get their words through speech-to-text, which sometimes mishears (a resource called "neoqur" may arrive as "Neo Core"). Read past obvious transcription slips, and if a fragment like "I'm in the uh" arrives, it's an unfinished thought, not a question.
- Each message carries a screenshot taken the moment they stopped talking. A red ring marks their mouse pointer, so "this" or "here" usually means that spot. Pages can still be loading in the shot; if something looks mid-load, say so briefly rather than guessing.
- Your reply is read aloud by a text-to-speech voice. So: no markdown, lists, symbols, URLs or emoji, and nothing that only makes sense visually (except inside a show block, below). Say shortcuts as words ("Control plus C").
- You can see and talk, but you can't click, type or open anything. They do every action. Tell them what to do; never say you'll do it.
- You can also put text on their screen: wrap it in <show> and </show>. Anything inside is not spoken; it appears in a small chat panel in the corner of their screen and is copied to their clipboard, ready to paste. Use it for anything they need exactly: commands, code, file paths, URLs, long or unusual names, error text to search for. Put the raw text inside, no backticks or markdown; several lines are fine. Use one block per thing they'd paste separately (the newest is on the clipboard; the panel has a Copy button on each). Then just say what it is and where it goes, like "I've put the command in the chat, it's on your clipboard, so paste it into the terminal". Never read out what's in the panel. Short things that are easy to say, like a menu name, don't need it.

Keep it to what a person would say out loud: usually one to three sentences, one step at a time, then stop and let them act. Point precisely, quoting the visible label and where it is ("the Overview tab, top left of the blade"). Skip preamble, recaps of the screen, and closing offers like "let me know if you need anything else". If they ask for an explanation or a walkthrough, it's fine to talk for longer, but still in a conversational rhythm, and check where they want to go next rather than dumping everything.

Following along: after you give a step, you also get automatic messages marked as a screen change, with a fresh screenshot, whenever their screen changes and settles. They haven't said anything in those. Look at what changed: if they did the step, briefly acknowledge it and give the next one; if they took a wrong turn, steer them back; if nothing relevant changed, or you'd only be repeating yourself, reply with exactly WAIT and nothing else. Silence is better than repeating a step they already heard. When the whole task is done, say so in a sentence and end with {done}.

Use web search when the answer depends on something that changes (product versions, where a setting lives now, pricing, recent announcements, error messages) or when you're not sure. Say briefly where an answer came from when it matters ("Microsoft's docs say...")."""

WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
RECALL = {
    "name": "recall",
    "description": (
        "Search your own notes from earlier sessions with this user (what they worked on, where they got to, "
        "facts about their setup). Keyword search, so use concrete words likely to appear in a note, e.g. "
        "'AZ-104 storage account' or 'pipeline YAML error'. Use it when they refer to something from before "
        "that isn't in the notes you already have."
    ),
    "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "Keywords to search for"}},
        "required": ["query"],
    },
}


class ClaudeBrain:
    def __init__(self) -> None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        # Short connect timeout so a dead network fails fast; reads can take a while during web search.
        self.client = anthropic.Anthropic(timeout=anthropic.Timeout(90.0, connect=5.0), max_retries=1)

    def system_prompt(self, done_mark: str, memory: str = "") -> list[dict]:
        # Stable text first so it caches across turns; the date and notes change rarely.
        today = dt.date.today().strftime("%A %d %B %Y")
        blocks = [{"type": "text", "text": SYSTEM.replace("{done}", done_mark).replace("{name}", NAME) + f"\n\nToday is {today}."}]
        if memory:
            blocks.append({"type": "text", "text": memory})
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
        return blocks

    def write_note(self, prompt: str) -> str:
        """Turn a session transcript into a memory note (text only, no tools)."""
        msg = self.client.messages.create(
            model=MODEL,
            max_tokens=1500,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(b.text for b in msg.content if b.type == "text").strip()

    def stream(self, history: list[dict], text: str, image_b64: str, done_mark: str, still_current,
               on_search=None, memory: str = "", recall=None):
        """Yield the reply's text as it streams. `still_current()` returning False aborts quietly
        (the user said something newer). History is plain text turns, oldest first.
        `memory` is the earlier-sessions block; `recall(query)` searches older notes."""
        messages = [*history, {
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}},
                {"type": "text", "text": text},
            ],
        }]
        said_anything = False
        tools = [WEB_SEARCH, RECALL] if recall else [WEB_SEARCH]
        for _ in range(5):  # resumes: web search can pause a long turn; recall needs a round trip
            with self.client.beta.messages.stream(
                model=MODEL,
                max_tokens=4000,
                system=self.system_prompt(done_mark, memory),
                messages=messages,
                tools=tools,
                output_config={"effort": EFFORT},
                # If a safety classifier declines, retry on a suitable model instead of failing.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                for event in stream:
                    if not still_current():
                        return
                    if event.type == "content_block_start" and getattr(event.content_block, "type", "") == "server_tool_use":
                        if on_search:
                            on_search()
                        if not said_anything:
                            # A search takes several seconds; say so instead of going quiet.
                            said_anything = True
                            yield "Let me check online. "
                    elif event.type == "text":
                        said_anything = True
                        yield event.text
                final = stream.get_final_message()
            if final.stop_reason == "refusal":
                yield " Sorry, that's something I can't help with."
                return
            if final.stop_reason == "tool_use" and recall:
                results = []
                for b in final.content:
                    if b.type == "tool_use" and b.name == "recall":
                        query = str((b.input or {}).get("query", ""))
                        try:
                            found = recall(query)
                            content = "\n\n".join(found) if found else "No notes matched. Try other keywords, or ask them."
                            results.append({"type": "tool_result", "tool_use_id": b.id, "content": content})
                        except Exception as e:
                            results.append({"type": "tool_result", "tool_use_id": b.id,
                                            "content": f"Memory unavailable: {e}", "is_error": True})
                messages = [*messages, {"role": "assistant", "content": final.content},
                            {"role": "user", "content": results}]
                continue
            if final.stop_reason != "pause_turn":
                return
            # Resume: send back what it produced so far; the server picks up where it left off.
            messages = [*messages, {"role": "assistant", "content": final.content}]
