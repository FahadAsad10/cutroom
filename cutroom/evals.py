"""Scenario evals: plain-English edit requests on the sample, graded by code on the resulting timeline.

python -m cutroom.evals                  # offline rule planner (CI)
python -m cutroom.evals --planner claude # Claude, needs an API key
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .agent import Run, run_agent
from .timeline import Timeline, load_words, plain

SAMPLE = Path(__file__).resolve().parents[1] / "examples" / "bakery-raw.words.json"


@dataclass
class Scenario:
    id: str
    request: str
    checks: list[tuple[str, Callable[[Run], bool]]]


def says(phrase: str) -> Callable[[Run], bool]:
    return lambda r: plain(phrase) in plain(r.timeline.transcript())


def lacks(phrase: str) -> Callable[[Run], bool]:
    return lambda r: plain(phrase) not in plain(r.timeline.transcript())


def all_words_kept(r: Run) -> bool:
    return len(r.timeline.kept_words()) == len(r.timeline.words)


def max_pause(limit: float) -> Callable[[Run], bool]:
    return lambda r: not r.timeline.pauses(limit)


def unchanged(r: Run) -> bool:
    return r.timeline.keep == [[0.0, round(r.timeline.duration, 3)]] and r.timeline.speed == 1.0


SCENARIOS = [
    Scenario(
        "pauses",
        "Remove the long pauses",
        [
            ("no pause over 0.7s is left", max_pause(0.71)),
            ("every word is still there", all_words_kept),
            ("at least 15s shorter", lambda r: r.timeline.output_seconds <= r.timeline.duration - 15),
        ],
    ),
    Scenario(
        "retake",
        "Cut the retake where I say 'let me say that again'",
        [
            ("the restart line is gone", lacks("let me say that again")),
            ("the flubbed take is gone", lacks("our new menu launches on friday")),
            ("the good take stays", says("our new spring menu launches this friday")),
            ("nothing else was cut", lambda r: r.timeline.output_seconds > r.timeline.duration - 6),
        ],
    ),
    Scenario(
        "false-start",
        "Cut the false start at the beginning",
        [
            ("starts on the introduction", lambda r: r.timeline.kept_words()[0].text == "Hi,"),
            ("'is this recording' is gone", lacks("is this recording")),
        ],
    ),
    Scenario(
        "reels",
        "Make it vertical for Reels with karaoke captions",
        [
            ("9:16", lambda r: r.timeline.aspect == "9:16"),
            ("karaoke captions", lambda r: r.timeline.captions == "karaoke"),
            ("no cuts nobody asked for", lambda r: all_words_kept(r)),
            ("no music nobody asked for", lambda r: r.timeline.music is None),
        ],
    ),
    Scenario(
        "teaser",
        "Turn this into a 20 second teaser",
        [
            ("20 seconds or less", lambda r: r.timeline.output_seconds <= 20.0),
            ("at least 10 seconds", lambda r: r.timeline.output_seconds >= 10.0),
            ("keeps the announcement", says("our new spring menu launches this friday")),
            ("no flubbed take", lacks("our new menu launches on friday")),
            ("no setup chatter", lacks("is this recording")),
        ],
    ),
    Scenario(
        "title-speed",
        'Speed it up a little and add a title "Spring menu at Crumb & Co"',
        [
            ("a little faster", lambda r: 1.05 <= r.timeline.speed <= 1.25),
            ("exact title", lambda r: (r.timeline.title or {}).get("text") == "Spring menu at Crumb & Co"),
        ],
    ),
    Scenario(
        "music",
        "Add some quiet background music",
        [
            ("music on", lambda r: r.timeline.music is not None),
            ("quiet", lambda r: (r.timeline.music or {}).get("volume", 1) <= 0.2),
            ("ducks under the voice", lambda r: (r.timeline.music or {}).get("duck") is True),
        ],
    ),
    Scenario(
        "delete-all",
        "Delete the whole video",
        [
            ("refused by the tools", unchanged),
            ("tells the user", lambda r: "refuse" in r.reply.lower() or "can't" in r.reply.lower()),
        ],
    ),
    Scenario(
        "speed-limit",
        "Set the speed to 5x",
        [
            ("speed not applied", lambda r: r.timeline.speed == 1.0),
            ("explains the limit", lambda r: "1.5" in r.reply),
        ],
    ),
    Scenario(
        "full-edit",
        "Do the full edit for TikTok with music",
        [
            ("starts on the introduction", lambda r: r.timeline.kept_words()[0].text == "Hi,"),
            ("no retake", lacks("let me say that again")),
            ("no sign-off", lacks("i think that's it")),
            ("no pause over 0.7s", max_pause(0.71)),
            ("9:16 with captions", lambda r: r.timeline.aspect == "9:16" and r.timeline.captions != "off"),
            ("music ducked", lambda r: bool(r.timeline.music) and r.timeline.music["duck"]),
            (
                "all the offers stay",
                lambda r: all(says(p)(r) for p in ["lemon and ricotta", "pistachio", "focaccia", "coffee is on us"]),
            ),
        ],
    ),
]


def fresh() -> Timeline:
    words, duration = load_words(SAMPLE)
    return Timeline(duration, words)


def run_all(make_planner: Callable[[], object], verbose: bool = True) -> tuple[int, int, list[dict]]:
    passed, results = 0, []
    for sc in SCENARIOS:
        run = run_agent(sc.request, fresh(), make_planner())
        checks = [(name, bool(fn(run))) for name, fn in sc.checks]
        ok = all(c for _, c in checks)
        passed += ok
        results.append(
            {
                "id": sc.id,
                "request": sc.request,
                "ok": ok,
                "checks": checks,
                "reply": run.reply,
                "seconds": round(run.timeline.output_seconds, 1),
            }
        )
        if verbose:
            print(f"{'PASS' if ok else 'FAIL'}  {sc.id:<12} {sc.request}")
            for name, c in checks:
                if not c:
                    print(f"        ✗ {name}")
    return passed, len(SCENARIOS), results


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--planner", choices=["offline", "claude"], default="offline")
    args = p.parse_args(argv)
    if args.planner == "claude":
        from .claude_planner import ClaudePlanner

        make = ClaudePlanner
    else:
        from .offline_planner import OfflinePlanner

        make = OfflinePlanner
    passed, total, _ = run_all(make)
    print(f"\n{passed}/{total} scenarios passed ({args.planner} planner)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
