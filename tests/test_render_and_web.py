import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cutroom.agent import run_agent
from cutroom.evals import SCENARIOS, fresh
from cutroom.offline_planner import OfflinePlanner
from cutroom.render import build_command, caption_chunks, render, to_ass

ROOT = Path(__file__).resolve().parents[1]
VIDEO = ROOT / "examples" / "bakery-raw.mp4"
sys.path.insert(0, str(ROOT / "scripts"))


def edited(request: str):
    tl = fresh()
    run_agent(request, tl, OfflinePlanner())
    return tl


def test_captions_follow_the_edit():
    tl = edited("cut the retake and make it vertical with karaoke captions")
    chunks = caption_chunks(tl)
    text = " ".join(w.text for _, _, ws in chunks for w, _, _ in ws)
    assert "let me say that again" not in text.lower()
    assert all(len(" ".join(w.text for w, _, _ in ws)) <= 22 or len(ws) == 1 for _, _, ws in chunks)
    starts = [s for s, _, _ in chunks]
    assert starts == sorted(starts) and starts[-1] < tl.output_seconds
    ass = to_ass(tl, 720, 1280)
    assert ass.count("Dialogue:") == sum(len(ws) for _, _, ws in chunks)  # one event per word


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_command_has_every_stage(tmp_path):
    tl = edited('Do the full edit for TikTok with music, fades and a title "Hello"')
    cmd = " ".join(build_command(tl, VIDEO, tmp_path / "o.mp4", tmp_path))
    for part in ["concat=n=", "crop=", "scale=720:1280", "ass=edit.ass", "sidechaincompress", "afade", "fade=t=out"]:
        assert part in cmd
    assert (tmp_path / "edit.ass").exists() and (tmp_path / "music.wav").exists()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_render_matches_the_timeline(tmp_path):
    tl = edited("Turn this into a 12 second teaser, square, with boxed captions")
    out = render(tl, VIDEO, tmp_path / "teaser.mp4")
    probe = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height", "-of", "json", str(out)],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    assert abs(float(probe["format"]["duration"]) - tl.output_seconds) < 0.35
    assert (probe["streams"][0]["width"], probe["streams"][0]["height"]) == (720, 720)


def test_web_page_is_built_from_template():
    import build_web

    assert (ROOT / "web" / "index.html").read_text(encoding="utf-8") == build_web.build(), (
        "web/index.html is stale: run python scripts/build_web.py"
    )
    assert (ROOT / "web" / "bakery-raw.mp4").read_bytes() == VIDEO.read_bytes()


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_browser_agent_makes_the_same_edits():
    requests = [s.request for s in SCENARIOS] + ["tighten it into jump cuts and add fades", "undo"]
    script = (
        "const CR=require(process.argv[1]);const d=require(process.argv[2]);const reqs=JSON.parse(process.argv[3]);"
        "const w=d.words.map(x=>({text:x.word,start:x.start,end:x.end}));"
        "console.log(JSON.stringify(reqs.map(r=>{const tl=new CR.Timeline(d.duration,w);"
        "const run=CR.runAgent(r,tl,new CR.OfflinePlanner());return {...tl.summary(),reply:run.reply};})))"
    )
    out = subprocess.run(
        [
            "node",
            "-e",
            script,
            str(ROOT / "web" / "engine.js"),
            str(ROOT / "examples" / "bakery-raw.words.json"),
            json.dumps(requests),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    for req, js in zip(requests, json.loads(out.stdout), strict=True):
        tl = fresh()
        run = run_agent(req, tl, OfflinePlanner())
        py = tl.summary()
        assert js["reply"] == run.reply, req
        for key in ["speed", "aspect", "captions", "title", "music", "fades", "edits", "transcript"]:
            assert js[key] == py[key], (req, key)
        assert len(js["kept_ranges"]) == len(py["kept_ranges"])
        for a, b in zip(js["kept_ranges"], py["kept_ranges"], strict=True):
            assert abs(a[0] - b[0]) < 0.011 and abs(a[1] - b[1]) < 0.011, req
