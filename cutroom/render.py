"""Timeline → one ffmpeg command: cut and join, speed, reframe, captions and title (ASS), music with ducking, fades."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from .timeline import Timeline, Word

FONTS = Path(__file__).parent / "fonts"
RATIOS = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5}
OUT_SIZE = {"9:16": (720, 1280), "1:1": (720, 720), "4:5": (720, 900)}
LINE_CHARS = {"16:9": 40, "9:16": 22, "1:1": 26, "4:5": 26}


def probe(video: str | Path) -> tuple[int, int]:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height",
            "-of",
            "json",
            str(video),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    s = json.loads(out)["streams"][0]
    return int(s["width"]), int(s["height"])


def output_size(tl: Timeline, w: int, h: int) -> tuple[int, int]:
    if tl.aspect == "16:9":
        return w - w % 2, h - h % 2
    return OUT_SIZE[tl.aspect]


def crop_filter(tl: Timeline, w: int, h: int) -> str:
    r = RATIOS[tl.aspect]
    if abs(w / h - r) < 0.01:
        return ""
    if w / h > r:  # too wide: crop the sides around the focus point
        cw = int(h * r) // 2 * 2
        x = int((w - cw) * tl.focus)
        return f"crop={cw}:{h}:{x}:0,"
    ch = int(w / r) // 2 * 2
    return f"crop={w}:{ch}:0:{(h - ch) // 2},"


# ------------------------------------------------------------------ captions + title as ASS


def caption_chunks(tl: Timeline) -> list[tuple[float, float, list[tuple[Word, float, float]]]]:
    """Group kept words into one-line captions in output time: (start, end, [(word, out_start, out_end)])."""
    limit = LINE_CHARS[tl.aspect]
    chunks, cur = [], []
    for w in tl.kept_words():
        a, b = tl.to_output(w.start), tl.to_output(max(w.start, w.end - 0.01))
        if a is None or b is None:
            continue
        text_len = len(" ".join(x[0].text for x in cur + [(w, a, b)]))
        if cur and (text_len > limit or a - cur[-1][2] > 0.45):
            chunks.append(cur)
            cur = []
        cur.append((w, a, b))
        if w.text.endswith((".", "?", "!")):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    out = []
    for k, c in enumerate(chunks):
        nxt = chunks[k + 1][0][1] if k + 1 < len(chunks) else c[-1][2] + 0.6
        out.append((c[0][1], min(c[-1][2] + 0.35, nxt - 0.04), c))
    return out


def _t(s: float) -> str:
    cs = max(0, round(s * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def to_ass(tl: Timeline, width: int, height: int) -> str:
    u = height / 1080 if tl.aspect == "16:9" else width / 720 * 1.15
    box = tl.captions == "boxed"
    karaoke = tl.captions == "karaoke"
    size = round((62 if karaoke else 52) * u)
    margin = round(height * (0.16 if tl.aspect == "16:9" else 0.1))
    head = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        f"Style: Cap,{'Inter Display ExtraBold' if karaoke else 'Inter SemiBold'},{size},&H00FFFFFF,&H0061C8FF,"
        f"&H00000000,{'&H50140C0C' if box else '&H80000000'},0,0,0,0,100,100,0,0,{3 if box else 1},"
        f"{(12 if box else 4) * u:.1f},{0 if box else 1.5 * u:.1f},2,40,40,{margin},1\n"
        f"Style: Title,Inter Display ExtraBold,{round(64 * u)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,"
        f"-1,0,0,0,100,100,0,0,1,{5 * u:.1f},2,8,50,50,{round(height * 0.1)},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    ev = []
    if tl.title:
        dur = tl.title["seconds"]
        ev.append(f"Dialogue: 1,{_t(0)},{_t(dur)},Title,,0,0,0,,{{\\fad(250,300)}}{_esc(tl.title['text'])}")
    if tl.captions != "off":
        for start, end, words in caption_chunks(tl):
            toks = [_esc(w.text.upper() if karaoke else w.text) for w, _, _ in words]
            if not karaoke:
                ev.append(f"Dialogue: 0,{_t(start)},{_t(end)},Cap,,0,0,0,,{' '.join(toks)}")
                continue
            for k, (_, a, _) in enumerate(words):
                s = start if k == 0 else a
                e = words[k + 1][1] if k + 1 < len(words) else end
                line = " ".join(f"{{\\c&H0061C8FF&}}{x}{{\\c&H00FFFFFF&}}" if i == k else x for i, x in enumerate(toks))
                ev.append(f"Dialogue: 0,{_t(s)},{_t(e)},Cap,,0,0,0,,{line}")
    return head + "\n".join(ev) + "\n"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


# ------------------------------------------------------------------ music


def music_bed(seconds: float, path: Path, sr: int = 44100) -> None:
    """A soft original chord pad (I-V-vi-IV in C), so there is nothing to license."""
    chords = [(261.63, 329.63, 392.0), (196.0, 246.94, 293.66), (220.0, 261.63, 329.63), (174.61, 220.0, 261.63)]
    n = int(seconds * sr)
    t = np.arange(n) / sr
    out = np.zeros(n)
    bar = 2.4
    for k in range(int(seconds / bar) + 1):
        a, b = int(k * bar * sr), min(n, int((k + 1) * bar * sr + 0.4 * sr))
        if a >= n:
            break
        seg = t[a:b] - k * bar
        env = np.minimum(1, seg / 0.35) * np.exp(-seg * 0.45)
        for f in chords[k % 4]:
            out[a:b] += env * (np.sin(2 * np.pi * f * seg) + 0.3 * np.sin(2 * np.pi * f * 2 * seg)) / 4
        pulse = np.exp(-((seg % 0.6) * 18)) * 0.25  # soft pluck on each beat
        out[a:b] += pulse * np.sin(2 * np.pi * chords[k % 4][0] * 2 * seg)
    out /= max(1e-9, np.abs(out).max())
    pcm = (out * 0.8 * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(pcm.tobytes())


# ------------------------------------------------------------------ the command


def build_command(tl: Timeline, video: str | Path, out: str | Path, workdir: Path) -> list[str]:
    w, h = probe(video)
    ow, oh = output_size(tl, w, h)
    dur = tl.output_seconds
    parts, labels = [], []
    for i, (s, e) in enumerate(tl.keep):
        parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        parts.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(labels)}concat=n={len(tl.keep)}:v=1:a=1[cv][ca]")
    vf = f"setpts=PTS/{tl.speed},{crop_filter(tl, w, h)}scale={ow}:{oh},setsar=1"
    if tl.captions != "off" or tl.title:
        (workdir / "edit.ass").write_text(to_ass(tl, ow, oh), encoding="utf-8")
        vf += f",ass=edit.ass:fontsdir={FONTS}"
    af = f"atempo={tl.speed}" if tl.speed != 1 else "anull"
    if tl.fades:
        f = tl.fades
        vf += f",fade=t=in:st=0:d={f},fade=t=out:st={max(0, dur - f):.3f}:d={f}"
        af += f",afade=t=in:st=0:d={f},afade=t=out:st={max(0, dur - f):.3f}:d={f}"
    parts.append(f"[cv]{vf}[vout]")
    inputs = ["-i", str(Path(video).resolve())]
    if tl.music:
        music_bed(dur + 1, workdir / "music.wav")
        inputs += ["-i", "music.wav"]
        parts.append(f"[ca]{af},asplit=2[voice][sc]")
        parts.append(f"[1:a]volume={tl.music['volume'] * 2.5:.2f},atrim=0:{dur:.3f}[m]")
        if tl.music["duck"]:
            parts.append("[m][sc]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=350[md]")
        else:
            parts.append("[m]anull[md]")
            parts.append("[sc]anullsink")
        parts.append("[voice][md]amix=inputs=2:duration=first:normalize=0[aout]")
    else:
        parts.append(f"[ca]{af}[aout]")
    return [
        shutil.which("ffmpeg") or "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        *inputs,
        "-filter_complex",
        ";".join(parts),
        "-map",
        "[vout]",
        "-map",
        "[aout]",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        str(Path(out).resolve()),
    ]


def render(tl: Timeline, video: str | Path, out: str | Path) -> Path:
    Path(out).resolve().parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        cmd = build_command(tl, video, out, Path(td))
        subprocess.run(cmd, check=True, cwd=td)
    return Path(out)
