"""The editing tools the agent can call. Limits live here, in code, not in the prompt.

Each tool takes the timeline and JSON arguments, changes the timeline (or only reads it),
and returns a JSON-able result. A ToolError is a refusal the agent sees and must work around:
the edit is not applied.
"""

from __future__ import annotations

import re
from typing import Any

from .timeline import Timeline, plain, split_sentences

MIN_OUTPUT_SECONDS = 2.0
SPEED_RANGE = (0.75, 1.5)
ASPECTS = ("16:9", "9:16", "1:1", "4:5")
CAPTION_STYLES = ("off", "clean", "boxed", "karaoke")
FILLERS = {"okay", "ok", "um", "uh", "erm", "so", "like"}


class ToolError(Exception):
    pass


def _num(args: dict, key: str, default: float | None = None) -> float:
    v = args.get(key, default)
    if v is None:
        raise ToolError(f"'{key}' is required")
    try:
        return float(v)
    except (TypeError, ValueError) as exc:
        raise ToolError(f"'{key}' must be a number") from exc


def _guard_length(tl: Timeline, before: dict) -> None:
    if tl.output_seconds < MIN_OUTPUT_SECONDS:
        left = tl.source_seconds
        for k, v in before.items():
            setattr(tl, k, v)
        tl.log.pop()
        tl._undo.pop()
        raise ToolError(
            f"Refused: that would leave {left:.1f}s of video. An edit must keep at least "
            f"{MIN_OUTPUT_SECONDS:.0f} seconds; to start over, undo instead."
        )


# ------------------------------------------------------------------ read-only


def get_timeline(tl: Timeline, args: dict) -> dict:
    return tl.summary()


def find_pauses(tl: Timeline, args: dict) -> dict:
    min_s = _num(args, "min_seconds", 0.7)
    found = tl.pauses(min_s)
    return {"pauses": found, "total_seconds": round(sum(p["seconds"] for p in found), 2)}


def search_transcript(tl: Timeline, args: dict) -> dict:
    """Find the sentences that contain a phrase, with the sentence before each (useful for retakes)."""
    phrase = plain(str(args.get("phrase", "")))
    if not phrase:
        raise ToolError("'phrase' is required")
    sents = [s for s in split_sentences(tl.words) if tl.kept((s.start + s.end) / 2)]
    matches = []
    for k, s in enumerate(sents):
        if phrase in plain(s.text):
            prev = sents[k - 1] if k else None
            matches.append(
                {
                    "start": s.start,
                    "end": s.end,
                    "text": s.text,
                    "previous": {"start": prev.start, "end": prev.end, "text": prev.text} if prev else None,
                }
            )
    return {"phrase": phrase, "matches": matches}


# ------------------------------------------------------------------ edits


def cut(tl: Timeline, args: dict) -> dict:
    a, b = _num(args, "start"), _num(args, "end")
    if not (0 <= a < b <= tl.duration + 0.01):
        raise ToolError(f"Range {a:.2f}-{b:.2f}s is outside the video (0-{tl.duration:.2f}s)")
    if b - a < 0.1:
        raise ToolError("Range is shorter than 0.1s")
    before = tl.state()
    tl.checkpoint(f"cut {a:.2f}-{b:.2f}s" + (f" ({args['reason']})" if args.get("reason") else ""))
    removed = tl.remove(a, b)
    _guard_length(tl, before)
    return {"removed_seconds": round(removed, 2), "output_seconds": round(tl.output_seconds, 2)}


def trim(tl: Timeline, args: dict) -> dict:
    a = _num(args, "start", 0.0)
    b = _num(args, "end", tl.duration)
    if not (0 <= a < b <= tl.duration + 0.01):
        raise ToolError(f"Range {a:.2f}-{b:.2f}s is outside the video (0-{tl.duration:.2f}s)")
    before = tl.state()
    tl.checkpoint(f"trim to {a:.2f}-{b:.2f}s")
    tl.keep_only(a, b)
    _guard_length(tl, before)
    return {"output_seconds": round(tl.output_seconds, 2)}


def remove_pauses(tl: Timeline, args: dict) -> dict:
    min_s = max(0.3, _num(args, "min_seconds", 0.7))
    keep_s = min(max(0.1, _num(args, "keep_seconds", 0.3)), min_s)
    pauses = tl.pauses(min_s)
    if not pauses:
        return {"removed": 0, "removed_seconds": 0, "note": f"no pauses longer than {min_s}s"}
    before = tl.state()
    tl.checkpoint(f"remove {len(pauses)} pauses over {min_s:g}s")
    removed = 0.0
    for p in pauses:
        a, b = p["start"] + keep_s / 2, p["end"] - keep_s / 2
        if b > a:
            removed += tl.remove(a, b)
    _guard_length(tl, before)
    return {"removed": len(pauses), "removed_seconds": round(removed, 2), "output_seconds": round(tl.output_seconds, 2)}


def _sentence_score(text: str) -> float:
    t = plain(text)
    words = t.split()
    if not words:
        return -9
    score = 0.0
    if all(w in FILLERS for w in words) or re.search(r"is this recording|let me say that again|i think that's it", t):
        return -9
    score += 2.0 * len(re.findall(r"\b(new|only|free|first|launch\w*|today|this \w+day|on us)\b", t))
    score += 1.0 * len(re.findall(r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten)\b", t))
    score += min(len(words), 16) / 8
    return score


def keep_best(tl: Timeline, args: dict) -> dict:
    """Shorten to a target length by keeping the strongest sentences, in their original order."""
    target = _num(args, "max_seconds")
    if target < 5:
        raise ToolError("max_seconds must be at least 5")
    sents = [s for s in split_sentences(tl.words) if tl.kept((s.start + s.end) / 2)]
    # a sentence the speaker immediately redoes ("let me say that again") is a flubbed take: never keep it
    flubbed = {k - 1 for k, s in enumerate(sents) if "let me say that again" in plain(s.text)}
    ranked = sorted(
        (k for k in range(len(sents)) if k not in flubbed and _sentence_score(sents[k].text) > -9),
        key=lambda k: -_sentence_score(sents[k].text),
    )
    chosen, total = [], 0.0
    for k in ranked:
        d = (sents[k].end - sents[k].start + 0.3) / tl.speed
        if total + d <= target:
            chosen.append(k)
            total += d
    if not chosen:
        raise ToolError(f"No sentence fits in {target:g}s")
    before = tl.state()
    tl.checkpoint(f"keep the best {len(chosen)} sentences for ≤{target:g}s")
    tl.keep = [[round(sents[k].start - 0.12, 3), round(sents[k].end + 0.18, 3)] for k in sorted(chosen)]
    _guard_length(tl, before)
    return {"kept": [sents[k].text for k in sorted(chosen)], "output_seconds": round(tl.output_seconds, 2)}


def set_speed(tl: Timeline, args: dict) -> dict:
    f = _num(args, "factor")
    lo, hi = SPEED_RANGE
    if not lo <= f <= hi:
        raise ToolError(f"Speed {f:g}x is outside {lo}-{hi}x: beyond that speech stops sounding natural")
    tl.checkpoint(f"speed {f:g}x")
    tl.speed = round(f, 3)
    return {"speed": tl.speed, "output_seconds": round(tl.output_seconds, 2)}


def set_aspect(tl: Timeline, args: dict) -> dict:
    aspect = str(args.get("aspect", ""))
    if aspect not in ASPECTS:
        raise ToolError(f"aspect must be one of {', '.join(ASPECTS)}")
    focus = min(1.0, max(0.0, _num(args, "focus", 0.5)))
    tl.checkpoint(f"aspect {aspect}")
    tl.aspect, tl.focus = aspect, focus
    return {"aspect": aspect, "focus": focus}


def set_captions(tl: Timeline, args: dict) -> dict:
    style = str(args.get("style", "clean"))
    if style not in CAPTION_STYLES:
        raise ToolError(f"style must be one of {', '.join(CAPTION_STYLES)}")
    tl.checkpoint(f"captions {style}")
    tl.captions = style
    return {"captions": style}


def add_title(tl: Timeline, args: dict) -> dict:
    text = " ".join(str(args.get("text", "")).split())
    if not text:
        raise ToolError("'text' is required")
    if len(text) > 48:
        raise ToolError(f"Title is {len(text)} characters; keep it to 48 so it fits a phone screen")
    seconds = min(5.0, max(1.5, _num(args, "seconds", 3.0)))
    tl.checkpoint(f'title "{text}"')
    tl.title = {"text": text, "seconds": seconds}
    return {"title": tl.title}


def add_music(tl: Timeline, args: dict) -> dict:
    vol = _num(args, "volume", 0.15)
    if vol <= 0:
        tl.checkpoint("music off")
        tl.music = None
        return {"music": None}
    vol = min(vol, 0.4)
    duck = bool(args.get("duck", True))
    tl.checkpoint(f"music {vol:.2f}" + (" ducked" if duck else ""))
    tl.music = {"volume": round(vol, 2), "duck": duck}
    return {"music": tl.music}


def set_fades(tl: Timeline, args: dict) -> dict:
    s = min(1.5, max(0.0, _num(args, "seconds", 0.5)))
    tl.checkpoint(f"fades {s:g}s")
    tl.fades = s
    return {"fades": s}


def undo(tl: Timeline, args: dict) -> dict:
    what = tl.undo()
    if what is None:
        raise ToolError("Nothing to undo")
    return {"undone": what, "output_seconds": round(tl.output_seconds, 2)}


IMPL = {
    "get_timeline": get_timeline,
    "find_pauses": find_pauses,
    "search_transcript": search_transcript,
    "cut": cut,
    "trim": trim,
    "remove_pauses": remove_pauses,
    "keep_best": keep_best,
    "set_speed": set_speed,
    "set_aspect": set_aspect,
    "set_captions": set_captions,
    "add_title": add_title,
    "add_music": add_music,
    "set_fades": set_fades,
    "undo": undo,
}


def run_tool(tl: Timeline, name: str, args: dict[str, Any]) -> tuple[dict, bool]:
    fn = IMPL.get(name)
    if fn is None:
        return {"error": f"unknown tool {name}"}, False
    try:
        return fn(tl, args or {}), True
    except ToolError as exc:
        return {"error": str(exc)}, False


def _obj(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


NUM = {"type": "number"}
TOOLS = [
    {
        "name": "get_timeline",
        "description": "Current edit: kept ranges, length, settings, edit log and the transcript of what is kept.",
        "input_schema": _obj({}, []),
    },
    {
        "name": "find_pauses",
        "description": "Silences in the edited video longer than min_seconds (start/end in source seconds).",
        "input_schema": _obj({"min_seconds": NUM}, ["min_seconds"]),
    },
    {
        "name": "search_transcript",
        "description": "Find kept sentences containing a phrase. Each match includes the sentence before it, "
        "which is the flubbed take when the speaker says something like 'let me say that again'.",
        "input_schema": _obj({"phrase": {"type": "string"}}, ["phrase"]),
    },
    {
        "name": "cut",
        "description": "Remove a range of the source (seconds). Use sentence boundaries from the transcript.",
        "input_schema": _obj({"start": NUM, "end": NUM, "reason": {"type": "string"}}, ["start", "end", "reason"]),
    },
    {
        "name": "trim",
        "description": "Keep only the source range start-end (cuts the head and tail).",
        "input_schema": _obj({"start": NUM, "end": NUM}, ["start", "end"]),
    },
    {
        "name": "remove_pauses",
        "description": "Tighten every pause longer than min_seconds down to keep_seconds of breathing room.",
        "input_schema": _obj({"min_seconds": NUM, "keep_seconds": NUM}, ["min_seconds", "keep_seconds"]),
    },
    {
        "name": "keep_best",
        "description": "Shorten to at most max_seconds by keeping the strongest sentences in order "
        "(drops filler, flubbed takes and sign-offs first).",
        "input_schema": _obj({"max_seconds": NUM}, ["max_seconds"]),
    },
    {
        "name": "set_speed",
        "description": "Playback speed for the whole edit, 0.75-1.5 (pitch is preserved).",
        "input_schema": _obj({"factor": NUM}, ["factor"]),
    },
    {
        "name": "set_aspect",
        "description": "Output shape: 16:9 (YouTube), 9:16 (Reels/Shorts/TikTok), 1:1, 4:5 (feed). "
        "focus is the horizontal crop centre, 0 = left, 0.5 = centre, 1 = right.",
        "input_schema": _obj({"aspect": {"type": "string", "enum": list(ASPECTS)}, "focus": NUM}, ["aspect", "focus"]),
    },
    {
        "name": "set_captions",
        "description": "Burned-in captions from the transcript: off, clean, boxed or karaoke.",
        "input_schema": _obj({"style": {"type": "string", "enum": list(CAPTION_STYLES)}}, ["style"]),
    },
    {
        "name": "add_title",
        "description": "A title card over the first seconds (max 48 characters).",
        "input_schema": _obj({"text": {"type": "string"}, "seconds": NUM}, ["text", "seconds"]),
    },
    {
        "name": "add_music",
        "description": "Original background music bed. volume 0-0.4 (0 removes it); duck lowers it under speech.",
        "input_schema": _obj({"volume": NUM, "duck": {"type": "boolean"}}, ["volume", "duck"]),
    },
    {
        "name": "set_fades",
        "description": "Fade in from and out to black, 0-1.5 seconds.",
        "input_schema": _obj({"seconds": NUM}, ["seconds"]),
    },
    {"name": "undo", "description": "Undo the most recent edit.", "input_schema": _obj({}, [])},
]
