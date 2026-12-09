from cutroom.evals import fresh
from cutroom.tools import run_tool


def test_remove_and_map_times():
    tl = fresh()
    tl.checkpoint("x")
    tl.remove(10, 20)
    assert tl.keep == [[0.0, 10.0], [20.0, round(tl.duration, 3)]]
    assert tl.to_output(25.0) == 15.0
    assert tl.to_output(15.0) is None
    tl.speed = 2.0
    assert tl.to_output(25.0) == 7.5


def test_undo_restores_everything():
    tl = fresh()
    run_tool(tl, "set_aspect", {"aspect": "9:16", "focus": 0.5})
    run_tool(tl, "cut", {"start": 1, "end": 6, "reason": "t"})
    out, ok = run_tool(tl, "undo", {})
    assert ok and "cut" in out["undone"]
    assert tl.keep == [[0.0, round(tl.duration, 3)]] and tl.aspect == "9:16"
    run_tool(tl, "undo", {})
    assert tl.aspect == "16:9" and tl.log == []
    out, ok = run_tool(tl, "undo", {})
    assert not ok and "Nothing to undo" in out["error"]


def test_guardrails_refuse_and_leave_timeline_untouched():
    tl = fresh()
    before = tl.state()
    for name, args in [
        ("cut", {"start": 0, "end": tl.duration, "reason": "all"}),
        ("cut", {"start": -1, "end": 3, "reason": "x"}),
        ("cut", {"start": 5, "end": 5.05, "reason": "x"}),
        ("trim", {"start": 10, "end": 11}),
        ("set_speed", {"factor": 5}),
        ("set_aspect", {"aspect": "21:9", "focus": 0.5}),
        ("set_captions", {"style": "comic sans"}),
        ("add_title", {"text": "x" * 60, "seconds": 3}),
        ("keep_best", {"max_seconds": 2}),
        ("nope", {}),
    ]:
        out, ok = run_tool(tl, name, args)
        assert not ok, name
        assert "error" in out
    assert tl.state() == before and tl.log == []


def test_pauses_and_remove_pauses():
    tl = fresh()
    assert len(tl.pauses(1.0)) >= 8
    out, ok = run_tool(tl, "remove_pauses", {"min_seconds": 0.7, "keep_seconds": 0.3})
    assert ok and out["removed_seconds"] > 15
    assert tl.pauses(0.71) == []
    assert len(tl.kept_words()) == len(tl.words)


def test_search_finds_retake_with_previous_take():
    out, ok = run_tool(fresh(), "search_transcript", {"phrase": "Let me say THAT again"})
    m = out["matches"][0]
    assert ok and m["text"] == "Sorry, let me say that again."
    assert m["previous"]["text"] == "Our new menu launches on Friday."


def test_keep_best_prefers_the_offer_and_skips_flubs():
    tl = fresh()
    out, ok = run_tool(tl, "keep_best", {"max_seconds": 12})
    assert ok and tl.output_seconds <= 12
    joined = " ".join(out["kept"])
    assert "spring menu" in joined and "launches on Friday." not in joined.replace("this Friday", "")


def test_music_volume_is_capped():
    tl = fresh()
    out, ok = run_tool(tl, "add_music", {"volume": 3, "duck": True})
    assert ok and tl.music == {"volume": 0.4, "duck": True}
    run_tool(tl, "add_music", {"volume": 0, "duck": True})
    assert tl.music is None
