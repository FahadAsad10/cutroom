"""The edit: which parts of the source are kept, and how the result looks.

Edits never touch the source file. The timeline is a list of kept source ranges plus a few
settings (speed, aspect, captions, title, music, fades); the renderer turns it into one ffmpeg
command at the end. Every change snapshots the previous state, so any edit can be undone.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Word:
    text: str
    start: float
    end: float


@dataclass
class Sentence:
    start: float
    end: float
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


def load_words(path: str | Path) -> tuple[list[Word], float]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    items = data["words"] if isinstance(data, dict) else data
    words = [Word(str(w.get("word", w.get("text", ""))).strip(), float(w["start"]), float(w["end"])) for w in items]
    duration = float(data.get("duration", words[-1].end + 1.0)) if isinstance(data, dict) else words[-1].end + 1.0
    return words, duration


def split_sentences(words: list[Word]) -> list[Sentence]:
    out, cur = [], []
    for k, w in enumerate(words):
        cur.append(w)
        if re.search(r"[.?!]$", w.text) or k == len(words) - 1:
            out.append(Sentence(cur[0].start, cur[-1].end, cur))
            cur = []
    return out


def plain(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9' ]+", " ", text.lower()).split())


@dataclass
class Timeline:
    duration: float
    words: list[Word]
    keep: list[list[float]] = field(default_factory=list)
    speed: float = 1.0
    aspect: str = "16:9"
    focus: float = 0.5
    captions: str = "off"
    title: dict | None = None
    music: dict | None = None
    fades: float = 0.0
    log: list[str] = field(default_factory=list)
    _undo: list[dict] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if not self.keep:
            self.keep = [[0.0, round(self.duration, 3)]]

    # ------------------------------------------------------------ state
    def state(self) -> dict:
        return {
            "keep": copy.deepcopy(self.keep),
            "speed": self.speed,
            "aspect": self.aspect,
            "focus": self.focus,
            "captions": self.captions,
            "title": copy.deepcopy(self.title),
            "music": copy.deepcopy(self.music),
            "fades": self.fades,
        }

    def checkpoint(self, note: str) -> None:
        self._undo.append({**self.state(), "log": list(self.log)})
        self.log.append(note)

    def undo(self) -> str | None:
        if not self._undo:
            return None
        prev = self._undo.pop()
        undone = self.log[-1] if self.log else "the last edit"
        self.log = prev.pop("log")
        for k, v in prev.items():
            setattr(self, k, v)
        return undone

    # ------------------------------------------------------------ ranges
    def remove(self, a: float, b: float) -> float:
        """Drop source range [a, b] from the kept ranges. Returns seconds removed."""
        out, removed = [], 0.0
        for s, e in self.keep:
            if e <= a or s >= b:
                out.append([s, e])
                continue
            removed += min(e, b) - max(s, a)
            if s < a:
                out.append([s, round(a, 3)])
            if e > b:
                out.append([round(b, 3), e])
        self.keep = [r for r in out if r[1] - r[0] > 0.02]
        return removed

    def keep_only(self, a: float, b: float) -> None:
        self.keep = [[max(s, a), min(e, b)] for s, e in self.keep if min(e, b) - max(s, a) > 0.02]

    def kept(self, t: float) -> bool:
        return any(s <= t < e for s, e in self.keep)

    @property
    def source_seconds(self) -> float:
        return sum(e - s for s, e in self.keep)

    @property
    def output_seconds(self) -> float:
        return self.source_seconds / self.speed

    def to_output(self, t: float) -> float | None:
        """Where a source time lands in the edited video (None if it was cut)."""
        acc = 0.0
        for s, e in self.keep:
            if s <= t < e:
                return (acc + t - s) / self.speed
            acc += e - s
        return None

    def kept_words(self) -> list[Word]:
        return [w for w in self.words if self.kept((w.start + w.end) / 2)]

    def transcript(self) -> str:
        return " ".join(w.text for w in self.kept_words())

    def pauses(self, min_seconds: float = 0.7) -> list[dict]:
        """Silences in the edited video, found from the gaps between kept words (and the head and tail)."""
        words = self.kept_words()
        found = []
        if not words:
            return found
        marks = [(self.keep[0][0], self.keep[0][0])] + [(w.start, w.end) for w in words] + [(self.keep[-1][1],) * 2]
        for (_, prev_end), (nxt_start, _) in zip(marks, marks[1:], strict=False):
            span = self._kept_between(prev_end, nxt_start)
            if span >= min_seconds:
                found.append({"start": round(prev_end, 3), "end": round(nxt_start, 3), "seconds": round(span, 2)})
        return found

    def _kept_between(self, a: float, b: float) -> float:
        return sum(max(0.0, min(e, b) - max(s, a)) for s, e in self.keep)

    def summary(self) -> dict:
        return {
            "source_seconds": round(self.duration, 2),
            "output_seconds": round(self.output_seconds, 2),
            "kept_ranges": [[round(s, 2), round(e, 2)] for s, e in self.keep],
            "speed": self.speed,
            "aspect": self.aspect,
            "captions": self.captions,
            "title": self.title,
            "music": self.music,
            "fades": self.fades,
            "edits": list(self.log),
            "transcript": self.transcript(),
        }
