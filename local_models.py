"""Choosing which LM Studio model is the local brain: the chat panel list, "switch to Qwen 3.6" by voice,
and remembering the pick between launches (in wingman-state.json, next to the picked voice).

Pure helpers; wingman.py does the switching (Wingman.pick_local_model).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

STATE = Path(__file__).parent / "wingman-state.json"  # gitignored; shared with voices.py

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "twenty": 20, "thirty": 30, "forty": 40,
}
# How speech-to-text tends to hear model family names.
_FAMILY = [(r"\b(qwen|quinn|queen|kwen|quen|qwin|gwen|twin)\b", "qwen"), (r"\b(gemma|jemma|gemmer)\b", "gemma")]
# Words in a request that say nothing about which model.
_FILLER = {"the", "a", "model", "local", "one", "version", "brain", "use", "switch", "to", "please", "now",
           "instead", "b", "billion", "vision", "point", "dot"}


def friendly(model_id: str) -> str:
    """'qwen/qwen3.6-35b-a3b' -> 'Qwen3.6 35B'; 'qwen/qwen3-vl-8b' -> 'Qwen3 VL 8B'. Short enough to say and to fit a button."""
    name = model_id.split("/")[-1]
    name = re.sub(r"(?i)^huihui-", "", name)  # the uploader's tag
    name = re.sub(r"(?i)-(abliterated|obliterated|uncensored)\b", r" (\1)", name)
    name = re.sub(r"-a\d+b\b", "", name)  # active-parameter tag on mixture-of-experts models
    name = re.sub(r"(?i)\bqwen", "Qwen", name)
    name = re.sub(r"(?i)\bgemma", "Gemma", name)
    name = re.sub(r"-vl\b", " VL", name)
    name = re.sub(r"-(\d+(?:\.\d+)?)b\b", r" \1B", name)
    return name.replace("-", " ").strip()


def vision_models(lm_models: list[dict]) -> list[str]:
    """Downloaded models that can see screenshots, from LM Studio's model list (type "vlm")."""
    return [m["id"] for m in lm_models if m.get("type") == "vlm"]


def _tokens(model_id: str) -> set[str]:
    name = model_id.split("/")[-1].lower()
    out = set()
    for part in re.split(r"[-_\s]+", name):
        out.add(part)
        m = re.fullmatch(r"([a-z]+)(\d+(?:\.\d+)?)", part)  # qwen3.6 -> qwen, 3.6
        if m:
            out.update(m.groups())
    return out


def _spoken_tokens(text: str) -> set[str]:
    t = " " + text.lower().replace("-", " ") + " "
    for pattern, family in _FAMILY:
        t = re.sub(pattern, family, t)
    # "thirty five" -> 35, "three point six" -> 3.6, "eight b" -> 8b
    words = t.split()
    nums: list[str] = []
    i = 0
    while i < len(words):
        w = words[i].strip(".,!?")
        if w in _NUMBER_WORDS:
            n = _NUMBER_WORDS[w]
            if n >= 20 and i + 1 < len(words) and words[i + 1].strip(".,!?") in _NUMBER_WORDS \
                    and _NUMBER_WORDS[words[i + 1].strip(".,!?")] < 10:
                n += _NUMBER_WORDS[words[i + 1].strip(".,!?")]
                i += 1
            nums.append(str(n))
        else:
            nums.append(w)
        i += 1
    t = " ".join(nums)
    t = re.sub(r"(\d+)\s+(?:point|dot)\s+(\d+)", r"\1.\2", t)
    t = re.sub(r"(\d+(?:\.\d+)?)\s*(?:b|billion)\b", r"\1b", t)
    t = re.sub(r"\b(qwen|gemma)\s*(\d+(?:\.\d+)?)\b", r"\1 \2", t)
    t = re.sub(r"\bv\s?l\b", "vl", t)
    return {w for w in t.split() if w not in _FILLER}


def could_name_a_model(spoken: str) -> bool:
    """Cheap first check, before asking LM Studio for its list: does this mention a version, a size or VL?"""
    return any(re.search(r"\d", w) or w == "vl" for w in _spoken_tokens(spoken))


def match(spoken: str, model_ids: list[str]) -> str | None:
    """Which local model a request names ("Qwen 3.6", "the 8B one", "VL thirty b"), or None when it names
    none or several equally. Needs something specific (a version, a size or "VL"), so "switch to job mode"
    never matches."""
    said = _spoken_tokens(spoken)
    specific = {w for w in said if re.search(r"\d", w) or w == "vl"}
    if not specific:
        return None
    scored = []
    for mid in model_ids:
        tokens = _tokens(mid)
        # Everything they said has to fit the model's name: "use the 8B model to summarise this" is a
        # request for the brain, not a model switch.
        if not said <= tokens:
            continue
        # Prefer the publisher's own upload over re-uploads and modified copies.
        modified = bool(re.search(r"huihui|abliterated|obliterated|uncensored", mid))
        scored.append((len(said & tokens), not modified, -len(mid), mid))
    if not scored:
        return None
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][:2] == scored[1][:2]:
        return None  # fits two equally ("Qwen 3" with two Qwen3 models): ask rather than guess
    return scored[0][3]


def labels(model_ids: list[str]) -> dict[str, str]:
    """Button labels, made unique where two uploads of the same model would look alike."""
    out: dict[str, str] = {}
    seen: dict[str, int] = {}
    for mid in model_ids:
        name = friendly(mid).replace(" (abliterated)", " abl.").replace(" (obliterated)", " obl.")
        seen[name] = seen.get(name, 0) + 1
        out[mid] = name if seen[name] == 1 else f"{name} #{seen[name]}"
    return out


def modified(model_id: str) -> bool:
    """A re-upload with its safety training removed or similar, rather than the publisher's own model."""
    return bool(re.search(r"(?i)huihui|abliterated|obliterated|uncensored", model_id))


def saved() -> str | None:
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get("local_model")
    except (OSError, ValueError):
        return None


def save(model_id: str) -> None:
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state["local_model"] = model_id
    try:
        STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass  # not worth failing a model change over
