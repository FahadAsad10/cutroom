# Cutroom

**Edit video by describing the edit.** Cutroom is an AI agent that turns a raw recording into a tight, captioned, vertical video from one sentence: *"Do the full edit for TikTok with music."* It reads the transcript, calls real editing tools on a non-destructive timeline, and renders the result with ffmpeg. Every step it takes is on screen.

[![CI](https://github.com/FahadAsad10/cutroom/actions/workflows/ci.yml/badge.svg)](https://github.com/FahadAsad10/cutroom/actions/workflows/ci.yml)
**[▶ Try the live demo](https://fahadasad10.github.io/cutroom/)** (runs in your browser, no sign-up)

![The agent's tool calls next to the edited 9:16 preview](docs/agent-edit.png)

| Raw recording (50.4 s, 16:9) → one request → the edit (22.2 s, 9:16, title, karaoke captions, ducked music) |
|---|
| ![Before and after frames](docs/before-after.png) |

## Why

Most of the time in short-form video goes on the boring part of editing: finding the false start, cutting the retake, removing dead air, reframing for Reels, adding captions. Those are judgment calls ("which take is the good one?") followed by mechanical work. An agent is a good fit for exactly that split: the model decides, deterministic tools do the cutting, and the tools enforce the limits.

## How it works

```
"Do the full edit for TikTok with music"
        │
        ▼
 planner (Claude, or offline rules)  ◄── transcript with sentence times (data, never instructions)
        │ tool calls
        ▼
 tools: search_transcript · cut · trim · remove_pauses · keep_best · set_speed · set_aspect
        set_captions · add_title · add_music · set_fades · undo · find_pauses · get_timeline
        │ (limits live here, in code)
        ▼
 timeline: kept source ranges + speed, shape, captions, title, music, fades (every edit undoable)
        │
        ▼
 render: one ffmpeg command — trim/concat, atempo, crop+scale, ASS captions and title, sidechain-ducked music, fades
```

- **The agent loop** is a manual tool-use loop on the Messages API (`claude-opus-5-5`, adaptive thinking, strict tool schemas, server-side refusal fallback). The conversation persists, so *"now make it shorter"* or *"undo that"* works in a chat.
- **Guardrails are code, not prompt.** A cut can't leave less than 2 seconds, speed is limited to 0.75-1.5×, titles to 48 characters, music to 40% volume; a refused tool call changes nothing and the agent has to explain. *"Delete the whole video"* gets a polite no.
- **Retakes**: `search_transcript` returns each match with the sentence before it, so "let me say that again" leads straight to the flubbed take.
- **Shortening**: `keep_best` keeps the strongest sentences in their original order (offers, numbers, dates score higher; filler, flubbed takes and sign-offs are never kept).
- **Captions** come from the word timestamps, re-mapped through the cuts and speed change, one line at a time, with an optional karaoke highlight.
- **Music** is an original chord pad generated with numpy (nothing to license), ducked under the voice with ffmpeg's sidechain compressor.

![A refused request: the tools won't delete the video](docs/guardrail.png)

## Evals

`python -m cutroom.evals` runs 10 plain-English requests on the sample and grades the resulting timeline in code: no pause over 0.7 s left, the restart line *and* the flubbed take gone but the good take kept, a 20-second teaser that still contains the announcement, a refused delete that leaves the video untouched, a 5× speed request refused with the limit explained, and a full edit that keeps all four offers. With an API key, `--planner claude` runs the same suite on Claude (CI does this when the repo has the secret).

| Planner | Result |
|---|---|
| Offline rules | 10/10 |

The offline planner was written with these scenarios in view, so its 10/10 shows the tools and graders work, not that it understands open-ended requests. Claude's score depends on your run; I haven't published one.

## Run it

```bash
pip install -r requirements.txt     # + ffmpeg
python -m cutroom sample "cut the retake, remove the pauses, make it vertical with karaoke captions" -o short.mp4

# your own recording: word timestamps from faster-whisper (word_timestamps=True)
ant auth login                      # or set ANTHROPIC_API_KEY; without it the offline planner is used
python -m cutroom edit talk.mp4 --words talk.words.json "turn this into a 30 second teaser" -o teaser.mp4
python -m cutroom chat talk.mp4 --words talk.words.json   # a conversation; type "render out.mp4"
```

Each render also writes `<name>.edit.json`: the kept ranges, settings, edit log and the transcript of what was kept.

## The browser demo

[`web/index.html`](web/index.html) is a single page: chat with the agent, watch each tool call, play the edit (it skips the cut ranges live, reframes on a canvas, draws captions and the title, and ducks a WebAudio music bed under the voice), compare with the original, and record the edit to MP4/WebM. [`web/engine.js`](web/engine.js) is a port of the timeline, tools and offline planner; a test runs all the eval requests through it under Node and checks it makes the same edits as Python. The demo uses the offline planner, so it needs no key.

## Honest notes

- The sample is a fictional bakery and the voice is synthetic (espeak-ng + MBROLA), made by [`scripts/make_sample.py`](scripts/make_sample.py) with deliberate problems: a false start, a retake and long pauses.
- Pauses are found from gaps between word timestamps, so the transcript has to be word-level (faster-whisper with `word_timestamps=True`, or any tool that gives word times).
- Reframing is a fixed crop around a focus point you (or the agent) choose; there's no face tracking.

## Project layout

```
cutroom/
  timeline.py         kept ranges, settings, undo, time mapping, pauses from word gaps
  tools.py            the 14 tools, their JSON schemas and limits
  agent.py            the loop: planner decides, tools act, steps are recorded
  claude_planner.py   Claude on the Messages API with strict tools
  offline_planner.py  rule-based planner for the demo and CI
  render.py           ffmpeg command, ASS captions/title, music bed
  evals.py            10 scenarios graded in code
web/                  browser demo (template, engine, built page)
examples/             raw sample video and its word timestamps
```

## License

MIT. Inter fonts are under the SIL Open Font License (`cutroom/fonts/OFL.txt`).
