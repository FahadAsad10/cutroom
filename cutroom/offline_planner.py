"""A rule-based planner: reads the request with patterns and calls the same tools Claude would.

It exists so the demo and CI run without an API key. It understands the common edits
(pauses, false starts, retakes, sign-offs, target length, speed, shape, captions, title,
music, fades, undo) and plans them in a sensible order. It does not understand open-ended
requests the way Claude does; for anything it can't parse it says what it can do.
"""

from __future__ import annotations

import re

from .agent import Decision, ToolCall
from .timeline import Timeline, plain, split_sentences
from .tools import FILLERS


def _content_sentences(tl: Timeline):
    out = []
    for s in split_sentences(tl.words):
        if not tl.kept((s.start + s.end) / 2):
            continue
        t = plain(s.text)
        setup = re.search(r"is this recording|can you hear me|are we recording|let me say that again", t)
        if all(w in FILLERS for w in t.split()) or setup:
            continue
        out.append(s)
    return out


def parse(request: str) -> list[tuple[str, dict]]:
    """Request text → ordered list of intents."""
    r = request.lower()
    intents: list[tuple[str, dict]] = []
    has = lambda *pats: any(re.search(p, r) for p in pats)  # noqa: E731
    full = has(r"full edit", r"clean (it|this) up", r"polish", r"make it ready", r"tidy (it|this) up")

    if has(r"\bundo\b", r"go back", r"revert", r"take that back"):
        intents.append(("undo", {}))
    if has(
        r"(delete|remove|cut) (the )?(whole|entire|all of the) (video|thing|clip)", r"(delete|remove|cut) everything"
    ):
        intents.append(("delete_all", {}))
    if full or has(
        r"false start",
        r"is this recording",
        r"chatter",
        r"before (i|she|he|they) (start|introduce)",
        r"(cut|trim|remove) the (start|beginning|intro)",
        r"start where",
    ):
        intents.append(("false_start", {}))
    if full or has(r"retake", r"say that again", r"flub", r"mistake", r"second take", r"repeat"):
        intents.append(("retake", {}))
    if full or has(r"sign.?off", r"outro", r"that's it", r"(cut|trim|remove) the end(ing)?"):
        intents.append(("sign_off", {}))
    if full or has(r"pause", r"silence", r"dead air", r"gaps?\b", r"tighten", r"jump.?cut"):
        tight = has(r"jump.?cut", r"tight", r"snappy", r"fast.?paced")
        intents.append(("pauses", {"min_seconds": 0.5 if tight else 0.7, "keep_seconds": 0.2 if tight else 0.3}))
    m = re.search(r"(\d+)\s*(?:-|\s)?(?:s\b|sec|second)", r)
    if m and has(
        r"under",
        r"teaser",
        r"short",
        r"max",
        r"less than",
        r"at most",
        r"into an?",
        r"\bcut (it )?to",
        r"no (more|longer) than",
        r"trailer",
        r"clip",
    ):
        intents.append(("shorten", {"max_seconds": float(m.group(1))}))
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\b", r)
    if m and has(r"speed", r"faster", r"slow", r"\dx"):
        intents.append(("speed", {"factor": float(m.group(1))}))
    elif has(r"speed (it |this )?up", r"faster", r"quicker", r"pick up the pace"):
        intents.append(("speed", {"factor": 1.15 if has(r"little|bit|slightly|touch") else 1.25}))
    elif has(r"slow (it |this )?down", r"slower"):
        intents.append(("speed", {"factor": 0.9}))
    if has(r"vertical", r"9:16", r"reels?\b", r"shorts\b", r"tiktok", r"stories", r"portrait"):
        intents.append(("aspect", {"aspect": "9:16", "focus": 0.5}))
    elif has(r"square", r"1:1"):
        intents.append(("aspect", {"aspect": "1:1", "focus": 0.5}))
    elif has(r"4:5", r"\bfeed\b"):
        intents.append(("aspect", {"aspect": "4:5", "focus": 0.5}))
    elif has(r"landscape", r"16:9", r"youtube", r"horizontal"):
        intents.append(("aspect", {"aspect": "16:9", "focus": 0.5}))
    if has(r"(no|remove|turn off|without) (the )?(captions|subtitles)"):
        intents.append(("captions", {"style": "off"}))
    elif full or has(r"caption", r"subtitle", r"\bsubs\b", r"text on screen", r"karaoke"):
        style = (
            "karaoke"
            if has(r"karaoke", r"word.by.word", r"highlight", r"animated")
            else ("boxed" if has(r"box", r"background") else "clean")
        )
        intents.append(("captions", {"style": style}))
    m = re.search(r"title[^\"'“‘]{0,20}[\"'“‘](.+?)[\"'”’](?:\s|$|[,.!])", request, re.IGNORECASE)
    if m:
        intents.append(("title", {"text": m.group(1).strip(), "seconds": 3.0}))
    if has(r"(no|remove|turn off|without) (the )?music"):
        intents.append(("music", {"volume": 0, "duck": True}))
    elif has(r"music", r"soundtrack", r"background track", r"\bbeat\b"):
        quiet = has(r"quiet", r"soft", r"subtle", r"low", r"gentle", r"background")
        intents.append(("music", {"volume": 0.12 if quiet else 0.2, "duck": True}))
    if has(r"fade"):
        intents.append(("fades", {"seconds": 0.5}))
    return intents


class OfflinePlanner:
    name = "offline rules"

    def begin(self, request: str, tl: Timeline) -> None:
        self.request = request
        self.tl = tl
        self.intents = parse(request)
        self.waiting: str | None = None
        self.done: list[str] = []
        self.notes: list[str] = []
        self.n = 0

    def _id(self) -> str:
        self.n += 1
        return f"call_{self.n}"

    def _call(self, name: str, args: dict) -> ToolCall:
        return ToolCall(self._id(), name, args)

    def decide(self, results: list) -> Decision:
        for call, out, ok in results:
            if not ok:
                self.notes.append(out["error"])
            elif call.name == "search_transcript" and self.waiting == "retake":
                self.waiting = None
                cuts = []
                for m in out["matches"]:
                    a = (m["previous"] or m)["start"] - 0.1
                    cuts.append(
                        self._call(
                            "cut",
                            {
                                "start": round(a, 3),
                                "end": round(m["end"] + 0.1, 3),
                                "reason": "flubbed take and 'let me say that again'",
                            },
                        )
                    )
                if not cuts:
                    self.notes.append("I couldn't find a retake in the transcript, so nothing was cut there.")
                    return self.decide([])
                self.done.append("cut the flubbed take and the restart")
                return Decision(
                    thought="Found the restart. Cutting the flubbed sentence and the restart line.", calls=cuts
                )
            elif not (call.name == "cut" and "flubbed" in call.input.get("reason", "")):
                self.done.append(self._describe(call.name, out))

        if not self.intents:
            return Decision(final_text=self._reply())
        kind, args = self.intents.pop(0)
        tl = self.tl
        if kind == "undo":
            return Decision(thought="Undoing the last edit.", calls=[self._call("undo", {})])
        if kind == "delete_all":
            return Decision(
                thought="That would remove the whole video. Trying, the tools decide.",
                calls=[self._call("cut", {"start": 0, "end": tl.duration, "reason": "user asked"})],
            )
        if kind == "false_start":
            first = _content_sentences(tl)
            if not first:
                return self.decide([])
            start = round(max(0.0, first[0].start - 0.15), 3)
            if start <= tl.keep[0][0] + 0.05:
                self.notes.append("There's no false start before the first real sentence.")
                return self.decide([])
            return Decision(
                thought=f'The talk really starts at "{first[0].text}". Trimming everything before it.',
                calls=[self._call("trim", {"start": start, "end": tl.keep[-1][1]})],
            )
        if kind == "sign_off":
            content = _content_sentences(tl)
            last = [
                s for s in content if not re.search(r"i think that's it|that's all|thanks for watching", plain(s.text))
            ]
            if not last or last[-1].end + 0.3 >= tl.keep[-1][1] - 0.05:
                return self.decide([])
            return Decision(
                thought=f'Ending on "{last[-1].text}" and dropping the sign-off after it.',
                calls=[self._call("trim", {"start": tl.keep[0][0], "end": round(last[-1].end + 0.3, 3)})],
            )
        if kind == "retake":
            self.waiting = "retake"
            return Decision(
                thought="Looking for the spot where the speaker restarts.",
                calls=[self._call("search_transcript", {"phrase": "let me say that again"})],
            )
        if kind == "pauses":
            return Decision(thought="Tightening the pauses.", calls=[self._call("remove_pauses", args)])
        if kind == "shorten":
            return Decision(
                thought=f"Picking the strongest sentences to fit {args['max_seconds']:g} seconds.",
                calls=[self._call("keep_best", args)],
            )
        if kind == "speed":
            return Decision(calls=[self._call("set_speed", args)])
        if kind == "aspect":
            return Decision(calls=[self._call("set_aspect", args)])
        if kind == "captions":
            return Decision(calls=[self._call("set_captions", args)])
        if kind == "title":
            return Decision(calls=[self._call("add_title", args)])
        if kind == "music":
            return Decision(calls=[self._call("add_music", args)])
        if kind == "fades":
            return Decision(calls=[self._call("set_fades", args)])
        return self.decide([])

    @staticmethod
    def _describe(name: str, out: dict) -> str:
        if name == "remove_pauses":
            return f"removed {out.get('removed', 0)} pauses ({out.get('removed_seconds', 0)}s)"
        if name == "trim":
            return "trimmed the false start or sign-off"
        if name == "cut":
            return f"cut {out.get('removed_seconds')}s"
        if name == "keep_best":
            return f"kept the {len(out['kept'])} strongest sentences"
        if name == "set_speed":
            return f"set the speed to {out['speed']:g}x"
        if name == "set_aspect":
            return f"reframed to {out['aspect']}"
        if name == "set_captions":
            return "turned captions off" if out["captions"] == "off" else f"added {out['captions']} captions"
        if name == "add_title":
            return f'added the title "{out["title"]["text"]}"'
        if name == "add_music":
            return "removed the music" if not out["music"] else "added a music bed that ducks under the voice"
        if name == "set_fades":
            return "added fades"
        if name == "undo":
            return f"undid: {out['undone']}"
        return name

    def _reply(self) -> str:
        parts = []
        for d in self.done:
            if d not in parts:
                parts.append(d)
        if not parts and not self.notes:
            return (
                "I can cut pauses, false starts, retakes and sign-offs, shorten to a length, change speed, "
                "reframe to 9:16 / 1:1 / 4:5, add captions, a title, music or fades, and undo. "
                'Try: "remove the pauses and make it vertical with captions".'
            )
        text = ""
        if parts:
            text = "Done: " + "; ".join(parts) + f". The edit is now {self.tl.output_seconds:.1f}s."
        if self.notes:
            text += (" " if text else "") + " ".join(self.notes)
        return text
