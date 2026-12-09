"""Build web/index.html (the browser demo) from web/template.html: inlines the engine and the sample transcript."""

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build() -> str:
    template = (ROOT / "web" / "template.html").read_text(encoding="utf-8")
    engine = (ROOT / "web" / "engine.js").read_text(encoding="utf-8")
    words = json.loads((ROOT / "examples" / "bakery-raw.words.json").read_text(encoding="utf-8"))
    sample = {"video": "bakery-raw.mp4", "duration": words["duration"], "words": words["words"]}
    data = json.dumps(sample, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return template.replace("/*ENGINE*/", engine).replace("/*SAMPLE*/", data)


if __name__ == "__main__":
    (ROOT / "web" / "index.html").write_text(build(), encoding="utf-8")
    shutil.copyfile(ROOT / "examples" / "bakery-raw.mp4", ROOT / "web" / "bakery-raw.mp4")
    print("wrote web/index.html and web/bakery-raw.mp4")
