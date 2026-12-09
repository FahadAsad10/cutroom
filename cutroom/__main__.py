"""Edit a video by describing the edit.

    python -m cutroom sample "cut the retake, remove the pauses, make it vertical with captions" -o short.mp4
    python -m cutroom edit talk.mp4 --words talk.words.json "turn this into a 30 second teaser" -o teaser.mp4
    python -m cutroom chat talk.mp4 --words talk.words.json      # a conversation; type 'render' to export
    python -m cutroom.evals                                       # the scenario evals

Words JSON is word-level timestamps ({"words": [{"word", "start", "end"}]}), e.g. from faster-whisper
with word_timestamps=True. Without an API key the offline rule planner is used.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .agent import Run, run_agent
from .timeline import Timeline, load_words

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def make_planner(kind: str):
    from .claude_planner import ClaudePlanner
    from .offline_planner import OfflinePlanner

    if kind == "claude" or (kind == "auto" and ClaudePlanner.available()):
        return ClaudePlanner()
    return OfflinePlanner()


def show(run: Run) -> None:
    for s in run.steps:
        if s.kind == "thought":
            print(f"  · {s.text}")
        elif s.kind == "tool":
            mark = "✓" if s.ok else "✗"
            out = json.dumps(s.output, ensure_ascii=False)
            print(f"  {mark} {s.name}({json.dumps(s.input, ensure_ascii=False)}) → {out[:160]}")
    print(f"\n{run.reply}\n")


def timeline_for(video: str, words_path: str | None) -> Timeline:
    wp = Path(words_path) if words_path else Path(video).with_suffix(".words.json")
    if not wp.exists():
        raise SystemExit(f"No transcript at {wp}. Pass --words (word timestamps JSON, e.g. from faster-whisper).")
    words, duration = load_words(wp)
    return Timeline(duration, words)


def finish(tl: Timeline, video: str, out: str | None) -> None:
    if not out:
        return
    from .render import render

    render(tl, video, out)
    Path(out).with_suffix(".edit.json").write_text(json.dumps(tl.summary(), indent=1, ensure_ascii=False))
    print(f"rendered {out} ({tl.output_seconds:.1f}s, {tl.aspect})")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cutroom", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("edit", "chat"):
        sp = sub.add_parser(name)
        sp.add_argument("video")
        sp.add_argument("--words")
        sp.add_argument("--planner", choices=["auto", "offline", "claude"], default="auto")
        if name == "edit":
            sp.add_argument("request")
            sp.add_argument("-o", "--out")
    s = sub.add_parser("sample", help="edit the bundled raw recording")
    s.add_argument("request")
    s.add_argument("-o", "--out")
    s.add_argument("--planner", choices=["auto", "offline", "claude"], default="auto")
    args = p.parse_args(argv)

    if args.cmd == "sample":
        args.video, args.words = str(EXAMPLES / "bakery-raw.mp4"), str(EXAMPLES / "bakery-raw.words.json")
    tl = timeline_for(args.video, args.words)
    planner = make_planner(args.planner)
    print(f"Planner: {planner.name}. Source: {tl.duration:.1f}s\n")
    if args.cmd in ("edit", "sample"):
        show(run_agent(args.request, tl, planner))
        finish(tl, args.video, args.out)
        return 0
    while True:  # chat
        try:
            req = input("you › ").strip()
        except EOFError:
            return 0
        if req in ("quit", "exit"):
            return 0
        if req.startswith("render"):
            finish(tl, args.video, req.split(maxsplit=1)[1] if " " in req else "edit.mp4")
            continue
        if req:
            show(run_agent(req, tl, planner))


if __name__ == "__main__":
    sys.exit(main())
