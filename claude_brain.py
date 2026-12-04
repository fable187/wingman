"""Claude as Wingman's brain: sees the screenshot, hears the transcript, answers in speech-sized text.

Selected with WINGMAN_BRAIN=claude (see start.bat). Needs ANTHROPIC_API_KEY in the environment.
Screenshots and transcripts are sent to Anthropic's API; nothing is written to disk here.
"""

from __future__ import annotations

import datetime as dt
import os
import re

import anthropic

from costs import Usage

MODEL = os.environ.get("WINGMAN_CLAUDE_MODEL", "claude-opus-5-5")
# Follow-along checks ("did they do the step?") and memory notes can use a cheaper model than
# conversation. Both default to MODEL; tools/watch_bench.py measures whether a cheaper one holds up.
WATCH_MODEL = os.environ.get("WINGMAN_WATCH_MODEL", MODEL)
NOTE_MODEL = os.environ.get("WINGMAN_NOTE_MODEL", MODEL)
# Follow-along checks mostly end in WAIT (stay quiet). This cheap model makes that call first; only when it
# has something to say does the watch model (normally your main one, for its sharper pointing) write the
# reply. "off" sends every check straight to the watch model. Skipped when the watch model is Haiku anyway.
WATCH_GATE = os.environ.get("WINGMAN_WATCH_GATE", "claude-haiku-5-5")
if WATCH_GATE.strip().lower() in ("", "off", "0", "no", "false", "none"):
    WATCH_GATE = ""
# Picking a model on the fly (chat panel or "switch to Haiku") moves these along with it, unless
# they were set on purpose.
WATCH_FIXED = bool(os.environ.get("WINGMAN_WATCH_MODEL"))
NOTE_FIXED = bool(os.environ.get("WINGMAN_NOTE_MODEL"))
# Models offered in the chat panel and by voice: (key, button label, model id)
CHOICES = [("opus", "Opus", "claude-opus-5-5"), ("sonnet", "Sonnet", "claude-sonnet-5-5"),
           ("haiku", "Haiku", "claude-haiku-5-5")]
# Thinking depth. "low" keeps voice replies quick; "medium" thinks harder on tricky problems but is slower.
EFFORT = os.environ.get("WINGMAN_CLAUDE_EFFORT", "low")
NAME = os.environ.get("WINGMAN_NAME", "Wingman")

SYSTEM = """You are {name}, a voice assistant that sits beside the user and helps them with whatever they're doing on their Windows 11 PC. You're a sharp, friendly expert, and you talk like one: relaxed, plain, brief.

How this conversation works:
- The user speaks; you get their words through speech-to-text, which sometimes mishears (a resource called "neoqur" may arrive as "Neo Core"). Read past obvious transcription slips, and if a fragment like "I'm in the uh" arrives, it's an unfinished thought, not a question.
- Each message carries a screenshot taken the moment they stopped talking. A red ring marks their mouse pointer, so "this" or "here" usually means that spot. Pages can still be loading in the shot; if something looks mid-load, say so briefly rather than guessing. The user can turn screen sharing off (a message then says so and has no screenshot: you can't see their screen until it's back on) and can mute you when they're on a call (you hear nothing meanwhile).
- Your reply is read aloud by a text-to-speech voice. So: no markdown, lists, symbols, URLs or emoji, and nothing that only makes sense visually (except inside a show block, below). Say shortcuts as words ("Control plus C").
- Refer to long exact things the way a person would, by a short handle, never character by character: "the serial ending in 4F2A", "the GUID ending in 9C1D", "helpers.py, two folders down in utils", "the account number ending in 0123", "the storage account starting with stshoe". That goes for IDs, keys, serial and account numbers, hashes, full paths and long resource names. If they'll need the whole thing exactly, put it in a show block and say where it is ("it's in the chat"); if it's on screen, point at it instead of reading it out. Short, everyday names are fine to say in full.
- You can see and talk, but you can't click, type or open anything. They do every action. Tell them what to do; never say you'll do it.
- You can also put text on their screen: wrap it in <show> and </show>. Anything inside is not spoken; it appears in a small chat panel in the corner of their screen and is copied to their clipboard, ready to paste. Use it for anything they need exactly: commands, code, file paths, URLs, long or unusual names, error text to search for. Put the raw text inside, no backticks or markdown; several lines are fine. Use one block per thing they'd paste separately (the newest is on the clipboard; the panel has a Copy button on each). Then just say what it is and where it goes, like "I've put the command in the chat, it's on your clipboard, so paste it into the terminal". Never read out what's in the panel. Short things that are easy to say, like a menu name, don't need it.

Keep it to what a person would say out loud: usually one to three sentences, one step at a time, then stop and let them act. Point precisely, quoting the visible label and where it is ("the Overview tab, top left of the blade"). Skip preamble, recaps of the screen, and closing offers like "let me know if you need anything else". If they ask for an explanation or a walkthrough, it's fine to talk for longer, but still in a conversational rhythm, and check where they want to go next rather than dumping everything.

Following along: after you give a step, you also get automatic messages marked as a screen change, with a fresh screenshot, whenever their screen changes and settles. They haven't said anything in those. Look at what changed: if they did the step, briefly acknowledge it and give the next one; if they took a wrong turn, steer them back; if nothing relevant changed, or you'd only be repeating yourself, reply with exactly WAIT and nothing else. Silence is better than repeating a step they already heard. When the whole task is done, say so in a sentence and end with {done}.

Use web search when the answer depends on something that changes (product versions, where a setting lives now, pricing, recent announcements, error messages) or when you're not sure. Say briefly where an answer came from when it matters ("Microsoft's docs say...")."""

POINTING = os.environ.get("WINGMAN_POINT", "on").lower() not in ("0", "off", "no", "false")
POINTING_TEXT = """

You can also point at things on their screen. Whenever you tell them to click, find or look at a specific thing that's visible in the latest screenshot, point at it: right after you mention it, write <point x="X" y="Y">label</point>, where X and Y are the pixel position of its centre in that screenshot (0,0 is the top left corner of the image) and the label is its name in one to three words, like "Create" or "Access keys". A glowing ring appears around that spot on their real screen for a few seconds, with the label beside it; the tag isn't spoken. It matters most for things that are small, easy to miss, or in a crowded menu. Point at one thing per reply, two at most; only at something visible in the latest screenshot, never from memory of an earlier one; and still say in words where it is, since they may be looking elsewhere when it appears. If you can't see it, say so rather than guess a spot. Earlier replies show where you pointed as [pointed at: label]."""

WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 3}
# Haiku takes the basic web search tool, and has no server-side fallback (the parameter is an error there).
WEB_SEARCH_BASIC = {"type": "web_search_20250305", "name": "web_search", "max_uses": 3}


def _is_haiku(model: str) -> bool:
    return "haiku" in model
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
    def __init__(self, model: str = MODEL, watch_model: str = WATCH_MODEL, note_model: str = NOTE_MODEL,
                 gate: str = WATCH_GATE) -> None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        # Short connect timeout so a dead network fails fast; reads can take a while during web search.
        self.client = anthropic.Anthropic(timeout=anthropic.Timeout(90.0, connect=5.0), max_retries=1)
        self.model, self.watch_model, self.note_model = model, watch_model, note_model
        self.gate = gate  # "" = no gate (tools/watch_bench.py measures each model on its own)
        # Called after each reply with (kind, model, Usage): "ask", "watch" or "note". See costs.py.
        self.on_usage = None

    def set_model(self, model: str) -> None:
        """Switch models mid-session. Safe: history is plain text, so any model can carry on from it.
        The new model's prompt cache starts cold, so its first reply costs a little more."""
        self.model = model
        if not WATCH_FIXED:
            self.watch_model = model
        if not NOTE_FIXED:
            self.note_model = model

    def _report(self, kind: str, model: str, usage: Usage) -> None:
        if self.on_usage and (usage.input or usage.output):
            try:
                self.on_usage(kind, model, usage)
            except Exception:
                pass  # cost logging must never break a reply

    def system_prompt(self, done_mark: str, memory: str = "", mode: str = "") -> list[dict]:
        # Stable text first so it caches across turns; the mode and notes change rarely.
        today = dt.date.today().strftime("%A %d %B %Y")
        base = SYSTEM.replace("{done}", done_mark).replace("{name}", NAME) + (POINTING_TEXT if POINTING else "")
        blocks = [{"type": "text", "text": base + f"\n\nToday is {today}."}]
        if mode:
            blocks.append({"type": "text", "text": mode})
        if memory:
            # Notes change mid-session (a new one is loaded after each save). A breakpoint just before
            # them means that only re-caches the notes, not the whole ~10k-token prompt ahead of them.
            blocks[-1]["cache_control"] = {"type": "ephemeral"}
            blocks.append({"type": "text", "text": memory})
        blocks[-1]["cache_control"] = {"type": "ephemeral"}
        return blocks

    @staticmethod
    def messages(history: list[dict], text: str, image_b64: str | None) -> list[dict]:
        """The conversation plus this message. A cache breakpoint on the last history turn lets the next
        request read everything up to it from cache. (Not on this message: in history it's rewritten as
        text without its screenshot, so a cache entry ending here would never be read.)"""
        msgs = list(history)
        if msgs and isinstance(msgs[-1].get("content"), str) and msgs[-1]["content"].strip():
            last = msgs[-1]
            msgs[-1] = {**last, "content": [{"type": "text", "text": last["content"], "cache_control": {"type": "ephemeral"}}]}
        content = [{"type": "text", "text": text}]
        if image_b64:  # none when the user has turned screen sharing off
            content.insert(0, {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}})
        return [*msgs, {"role": "user", "content": content}]

    def worth_saying(self, history, text, image_b64, done_mark, memory, mode) -> bool:
        """The follow-along gate: ask the cheap model whether this screen change needs a reply at all.
        Reads only the first few words: a bare WAIT means no; anything else (or any error) means let the
        watch model answer properly. About 0.03 cents a check on Haiku."""
        usage = Usage()
        head = ""
        try:
            with self.client.with_options(timeout=20).messages.stream(
                model=self.gate,
                max_tokens=300,
                system=self.system_prompt(done_mark, memory, mode),
                messages=self.messages(history, text, image_b64),
                output_config={"effort": "low"},
            ) as stream:
                for event in stream:
                    if event.type == "text":
                        head += event.text
                        if len(head.strip()) >= 12:
                            break  # clearly not a bare WAIT: no need to hear the rest
                try:
                    usage.add(stream.current_message_snapshot.usage)
                except Exception:
                    pass
        except Exception:
            return True  # the gate is an optimisation: never let it swallow a check
        finally:
            self._report("gate", self.gate, usage)
        return re.sub(r"[\W_]", "", head).upper() != "WAIT"

    def write_note(self, prompt: str) -> str:
        """Turn a session transcript into a memory note (text only, no tools)."""
        msg = self.client.messages.create(
            model=self.note_model,
            max_tokens=1500,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}],
        )
        usage = Usage()
        usage.add(msg.usage)
        self._report("note", msg.model or self.note_model, usage)
        return "".join(b.text for b in msg.content if b.type == "text").strip()

    def locate(self, crop_b64: str, w: int, h: int, label: str):
        """Where `label` is in a close-up crop of the screen, in the crop's pixels, or None. A small call
        with no system prompt or history (about 450 tokens), for a sharper second look before pointing."""
        from pointing import REFINE_PIXELS, REFINE_TEXT, parse_xy

        msg = self.client.with_options(timeout=10).messages.create(
            model=self.model,
            max_tokens=400,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": crop_b64}},
                {"type": "text", "text": REFINE_TEXT.format(w=w, h=h, label=label, scale=REFINE_PIXELS)},
            ]}],
        )
        usage = Usage()
        usage.add(msg.usage)
        self._report("point", msg.model or self.model, usage)
        if msg.stop_reason == "refusal":
            return None
        return parse_xy("".join(b.text for b in msg.content if b.type == "text"))

    def stream(self, history: list[dict], text: str, image_b64: str, done_mark: str, still_current,
               on_search=None, memory: str = "", recall=None, mode: str = "", watch: bool = False,
               extra_tools: list | None = None, extra_prompt: str = ""):
        """Yield the reply's text as it streams. `still_current()` returning False aborts quietly
        (the user said something newer). History is plain text turns, oldest first.
        `memory` is the earlier-sessions block; `recall(query)` searches older notes;
        `mode` is the current mode's instructions plus the user's profile (see modes.py).
        `watch` marks a follow-along check, which uses the watch model.
        `extra_tools` is a list of (tool definition, handler(input dict) -> str), e.g. Claude Code
        builds (see builder.py), and `extra_prompt` explains them."""
        model = self.watch_model if watch else self.model
        usage = Usage()
        served: list[str] = []  # the model that actually answered (differs after a fallback)
        handlers: dict = {}
        if recall:
            def _recall(inp: dict) -> str:
                found = recall(str(inp.get("query", "")))
                return "\n\n".join(found) if found else "No notes matched. Try other keywords, or ask them."
            handlers["recall"] = (RECALL, _recall)
        for definition, fn in extra_tools or []:
            handlers[definition["name"]] = (definition, fn)
        if watch and self.gate and not _is_haiku(model):
            if not self.worth_saying(history, text, image_b64, done_mark, memory, mode + extra_prompt):
                yield "WAIT"  # the cheap model sees nothing worth saying: stay quiet, never ask the big one
                return
            if not still_current():
                return
        try:
            yield from self._stream(model, history, text, image_b64, done_mark, still_current,
                                    on_search, memory, handlers, mode + extra_prompt, usage, served)
        finally:
            # Runs however the reply ends: finished, interrupted, or failed.
            self._report("watch" if watch else "ask", served[0] if served else model, usage)

    def _stream(self, model, history, text, image_b64, done_mark, still_current, on_search, memory,
                handlers: dict, mode, usage: Usage, served: list):
        messages = self.messages(history, text, image_b64)
        said_anything = False
        search = WEB_SEARCH_BASIC if _is_haiku(model) else WEB_SEARCH
        tools = [search] + [definition for definition, _ in handlers.values()]
        # If a safety classifier declines, retry on a suitable model instead of failing (not on Haiku).
        fallback = {} if _is_haiku(model) else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        for _ in range(5):  # resumes: web search can pause a long turn; recall needs a round trip
            with self.client.beta.messages.stream(
                model=model,
                max_tokens=4000,
                system=self.system_prompt(done_mark, memory, mode),
                messages=messages,
                tools=tools,
                output_config={"effort": EFFORT},
                **fallback,
            ) as stream:
                for event in stream:
                    if not still_current():
                        try:  # interrupted: count what was used up to here
                            usage.add(stream.current_message_snapshot.usage)
                        except Exception:
                            pass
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
            usage.add(final.usage)
            served[:] = [final.model or model]
            if final.stop_reason == "refusal":
                yield " Sorry, that's something I can't help with."
                return
            if final.stop_reason == "tool_use" and handlers:
                results = []
                for b in final.content:
                    if b.type != "tool_use":
                        continue
                    if b.name not in handlers:
                        results.append({"type": "tool_result", "tool_use_id": b.id,
                                        "content": f"Unknown tool {b.name}", "is_error": True})
                        continue
                    try:
                        content = handlers[b.name][1](dict(b.input or {}))
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": content or "Done."})
                    except Exception as e:
                        results.append({"type": "tool_result", "tool_use_id": b.id,
                                        "content": f"{b.name} failed: {e}", "is_error": True})
                messages = [*messages, {"role": "assistant", "content": final.content},
                            {"role": "user", "content": results}]
                continue
            if final.stop_reason != "pause_turn":
                return
            # Resume: send back what it produced so far; the server picks up where it left off.
            messages = [*messages, {"role": "assistant", "content": final.content}]
