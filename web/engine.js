// Cutroom engine for the browser: a port of cutroom/timeline.py, tools.py, offline_planner.py and agent.py.
// tests/test_web.py runs every eval scenario through this file under Node and checks the edits match Python.
const CR = (() => {
  const r3 = (x) => Math.round(x * 1000) / 1000;
  const plain = (t) => t.toLowerCase().replace(/[^a-z0-9' ]+/g, " ").split(/\s+/).filter(Boolean).join(" ");
  const FILLERS = new Set(["okay", "ok", "um", "uh", "erm", "so", "like"]);
  const MIN_OUTPUT_SECONDS = 2, SPEED = [0.75, 1.5];
  const ASPECTS = ["16:9", "9:16", "1:1", "4:5"], CAPTIONS = ["off", "clean", "boxed", "karaoke"];

  function splitSentences(words) {
    const out = []; let cur = [];
    words.forEach((w, k) => {
      cur.push(w);
      if (/[.?!]$/.test(w.text) || k === words.length - 1) {
        out.push({ start: cur[0].start, end: cur[cur.length - 1].end, words: cur, text: cur.map((x) => x.text).join(" ") });
        cur = [];
      }
    });
    return out;
  }

  class Timeline {
    constructor(duration, words) {
      this.duration = duration; this.words = words;
      this.keep = [[0, r3(duration)]];
      this.speed = 1; this.aspect = "16:9"; this.focus = 0.5; this.captions = "off";
      this.title = null; this.music = null; this.fades = 0; this.log = []; this._undo = [];
    }
    state() {
      return JSON.parse(JSON.stringify({ keep: this.keep, speed: this.speed, aspect: this.aspect, focus: this.focus,
        captions: this.captions, title: this.title, music: this.music, fades: this.fades }));
    }
    checkpoint(note) { this._undo.push({ ...this.state(), log: [...this.log] }); this.log.push(note); }
    undo() {
      if (!this._undo.length) return null;
      const prev = this._undo.pop();
      const undone = this.log.length ? this.log[this.log.length - 1] : "the last edit";
      this.log = prev.log; delete prev.log; Object.assign(this, prev);
      return undone;
    }
    remove(a, b) {
      const out = []; let removed = 0;
      for (const [s, e] of this.keep) {
        if (e <= a || s >= b) { out.push([s, e]); continue; }
        removed += Math.min(e, b) - Math.max(s, a);
        if (s < a) out.push([s, r3(a)]);
        if (e > b) out.push([r3(b), e]);
      }
      this.keep = out.filter((r) => r[1] - r[0] > 0.02);
      return removed;
    }
    keepOnly(a, b) {
      this.keep = this.keep.map(([s, e]) => [Math.max(s, a), Math.min(e, b)]).filter(([s, e]) => e - s > 0.02);
    }
    kept(t) { return this.keep.some(([s, e]) => s <= t && t < e); }
    get sourceSeconds() { return this.keep.reduce((n, [s, e]) => n + e - s, 0); }
    get outputSeconds() { return this.sourceSeconds / this.speed; }
    toOutput(t) {
      let acc = 0;
      for (const [s, e] of this.keep) { if (s <= t && t < e) return (acc + t - s) / this.speed; acc += e - s; }
      return null;
    }
    toSource(o) { // output time → source time
      let acc = 0; const want = o * this.speed;
      for (const [s, e] of this.keep) { if (want < acc + (e - s)) return s + (want - acc); acc += e - s; }
      return null;
    }
    keptWords() { return this.words.filter((w) => this.kept((w.start + w.end) / 2)); }
    transcript() { return this.keptWords().map((w) => w.text).join(" "); }
    keptBetween(a, b) { return this.keep.reduce((n, [s, e]) => n + Math.max(0, Math.min(e, b) - Math.max(s, a)), 0); }
    pauses(min = 0.7) {
      const words = this.keptWords(); const found = [];
      if (!words.length) return found;
      const marks = [[this.keep[0][0], this.keep[0][0]], ...words.map((w) => [w.start, w.end]), [this.keep[this.keep.length - 1][1], this.keep[this.keep.length - 1][1]]];
      for (let i = 0; i < marks.length - 1; i++) {
        const prevEnd = marks[i][1], nxtStart = marks[i + 1][0];
        const span = this.keptBetween(prevEnd, nxtStart);
        if (span >= min) found.push({ start: r3(prevEnd), end: r3(nxtStart), seconds: Math.round(span * 100) / 100 });
      }
      return found;
    }
    summary() {
      return { source_seconds: Math.round(this.duration * 100) / 100, output_seconds: Math.round(this.outputSeconds * 100) / 100,
        kept_ranges: this.keep.map(([s, e]) => [Math.round(s * 100) / 100, Math.round(e * 100) / 100]),
        speed: this.speed, aspect: this.aspect, captions: this.captions, title: this.title, music: this.music,
        fades: this.fades, edits: [...this.log], transcript: this.transcript() };
    }
  }

  class ToolError extends Error {}
  const num = (args, key, dflt) => {
    const v = args[key] ?? dflt;
    if (v === undefined || v === null) throw new ToolError(`'${key}' is required`);
    const f = Number(v); if (Number.isNaN(f)) throw new ToolError(`'${key}' must be a number`);
    return f;
  };
  function guardLength(tl, before) {
    if (tl.outputSeconds < MIN_OUTPUT_SECONDS) {
      const left = tl.sourceSeconds;
      Object.assign(tl, before); tl.log.pop(); tl._undo.pop();
      throw new ToolError(`Refused: that would leave ${left.toFixed(1)}s of video. An edit must keep at least ${MIN_OUTPUT_SECONDS} seconds; to start over, undo instead.`);
    }
  }
  const f2 = (x) => x.toFixed(2);
  const g = (x) => String(+x.toFixed(6));

  function sentenceScore(text) {
    const t = plain(text), words = t.split(" ").filter(Boolean);
    if (!words.length) return -9;
    if (words.every((w) => FILLERS.has(w)) || /is this recording|let me say that again|i think that's it/.test(t)) return -9;
    let score = 2 * (t.match(/\b(new|only|free|first|launch\w*|today|this \w+day|on us)\b/g) || []).length;
    score += (t.match(/\d|\b(one|two|three|four|five|six|seven|eight|nine|ten)\b/g) || []).length;
    score += Math.min(words.length, 16) / 8;
    return score;
  }

  const IMPL = {
    get_timeline: (tl) => tl.summary(),
    find_pauses: (tl, a) => { const p = tl.pauses(num(a, "min_seconds", 0.7)); return { pauses: p, total_seconds: Math.round(p.reduce((n, x) => n + x.seconds, 0) * 100) / 100 }; },
    search_transcript: (tl, a) => {
      const phrase = plain(String(a.phrase || ""));
      if (!phrase) throw new ToolError("'phrase' is required");
      const sents = splitSentences(tl.words).filter((s) => tl.kept((s.start + s.end) / 2));
      const matches = [];
      sents.forEach((s, k) => {
        if (plain(s.text).includes(phrase)) {
          const prev = k ? sents[k - 1] : null;
          matches.push({ start: s.start, end: s.end, text: s.text, previous: prev ? { start: prev.start, end: prev.end, text: prev.text } : null });
        }
      });
      return { phrase, matches };
    },
    cut: (tl, a) => {
      const s = num(a, "start"), e = num(a, "end");
      if (!(s >= 0 && s < e && e <= tl.duration + 0.01)) throw new ToolError(`Range ${f2(s)}-${f2(e)}s is outside the video (0-${f2(tl.duration)}s)`);
      if (e - s < 0.1) throw new ToolError("Range is shorter than 0.1s");
      const before = tl.state();
      tl.checkpoint(`cut ${f2(s)}-${f2(e)}s` + (a.reason ? ` (${a.reason})` : ""));
      const removed = tl.remove(s, e);
      guardLength(tl, before);
      return { removed_seconds: Math.round(removed * 100) / 100, output_seconds: Math.round(tl.outputSeconds * 100) / 100 };
    },
    trim: (tl, a) => {
      const s = num(a, "start", 0), e = num(a, "end", tl.duration);
      if (!(s >= 0 && s < e && e <= tl.duration + 0.01)) throw new ToolError(`Range ${f2(s)}-${f2(e)}s is outside the video (0-${f2(tl.duration)}s)`);
      const before = tl.state();
      tl.checkpoint(`trim to ${f2(s)}-${f2(e)}s`);
      tl.keepOnly(s, e);
      guardLength(tl, before);
      return { output_seconds: Math.round(tl.outputSeconds * 100) / 100 };
    },
    remove_pauses: (tl, a) => {
      const min = Math.max(0.3, num(a, "min_seconds", 0.7));
      const keep = Math.min(Math.max(0.1, num(a, "keep_seconds", 0.3)), min);
      const pauses = tl.pauses(min);
      if (!pauses.length) return { removed: 0, removed_seconds: 0, note: `no pauses longer than ${min}s` };
      const before = tl.state();
      tl.checkpoint(`remove ${pauses.length} pauses over ${g(min)}s`);
      let removed = 0;
      for (const p of pauses) { const s = p.start + keep / 2, e = p.end - keep / 2; if (e > s) removed += tl.remove(s, e); }
      guardLength(tl, before);
      return { removed: pauses.length, removed_seconds: Math.round(removed * 100) / 100, output_seconds: Math.round(tl.outputSeconds * 100) / 100 };
    },
    keep_best: (tl, a) => {
      const target = num(a, "max_seconds");
      if (target < 5) throw new ToolError("max_seconds must be at least 5");
      const sents = splitSentences(tl.words).filter((s) => tl.kept((s.start + s.end) / 2));
      const flubbed = new Set(sents.map((s, k) => (plain(s.text).includes("let me say that again") ? k - 1 : null)).filter((x) => x !== null));
      const ranked = sents.map((_, k) => k).filter((k) => !flubbed.has(k) && sentenceScore(sents[k].text) > -9)
        .sort((x, y) => sentenceScore(sents[y].text) - sentenceScore(sents[x].text) || x - y);
      const chosen = []; let total = 0;
      for (const k of ranked) { const d = (sents[k].end - sents[k].start + 0.3) / tl.speed; if (total + d <= target) { chosen.push(k); total += d; } }
      if (!chosen.length) throw new ToolError(`No sentence fits in ${g(target)}s`);
      const before = tl.state();
      tl.checkpoint(`keep the best ${chosen.length} sentences for ≤${g(target)}s`);
      chosen.sort((x, y) => x - y);
      tl.keep = chosen.map((k) => [r3(sents[k].start - 0.12), r3(sents[k].end + 0.18)]);
      guardLength(tl, before);
      return { kept: chosen.map((k) => sents[k].text), output_seconds: Math.round(tl.outputSeconds * 100) / 100 };
    },
    set_speed: (tl, a) => {
      const f = num(a, "factor");
      if (!(SPEED[0] <= f && f <= SPEED[1])) throw new ToolError(`Speed ${g(f)}x is outside ${SPEED[0]}-${SPEED[1]}x: beyond that speech stops sounding natural`);
      tl.checkpoint(`speed ${g(f)}x`); tl.speed = r3(f);
      return { speed: tl.speed, output_seconds: Math.round(tl.outputSeconds * 100) / 100 };
    },
    set_aspect: (tl, a) => {
      const aspect = String(a.aspect || "");
      if (!ASPECTS.includes(aspect)) throw new ToolError(`aspect must be one of ${ASPECTS.join(", ")}`);
      const focus = Math.min(1, Math.max(0, num(a, "focus", 0.5)));
      tl.checkpoint(`aspect ${aspect}`); tl.aspect = aspect; tl.focus = focus;
      return { aspect, focus };
    },
    set_captions: (tl, a) => {
      const style = String(a.style || "clean");
      if (!CAPTIONS.includes(style)) throw new ToolError(`style must be one of ${CAPTIONS.join(", ")}`);
      tl.checkpoint(`captions ${style}`); tl.captions = style;
      return { captions: style };
    },
    add_title: (tl, a) => {
      const text = String(a.text || "").split(/\s+/).filter(Boolean).join(" ");
      if (!text) throw new ToolError("'text' is required");
      if (text.length > 48) throw new ToolError(`Title is ${text.length} characters; keep it to 48 so it fits a phone screen`);
      const seconds = Math.min(5, Math.max(1.5, num(a, "seconds", 3)));
      tl.checkpoint(`title "${text}"`); tl.title = { text, seconds };
      return { title: tl.title };
    },
    add_music: (tl, a) => {
      let vol = num(a, "volume", 0.15);
      if (vol <= 0) { tl.checkpoint("music off"); tl.music = null; return { music: null }; }
      vol = Math.min(vol, 0.4);
      const duck = a.duck === undefined ? true : !!a.duck;
      tl.checkpoint(`music ${vol.toFixed(2)}` + (duck ? " ducked" : ""));
      tl.music = { volume: Math.round(vol * 100) / 100, duck };
      return { music: tl.music };
    },
    set_fades: (tl, a) => { const s = Math.min(1.5, Math.max(0, num(a, "seconds", 0.5))); tl.checkpoint(`fades ${g(s)}s`); tl.fades = s; return { fades: s }; },
    undo: (tl) => { const what = tl.undo(); if (what === null) throw new ToolError("Nothing to undo"); return { undone: what, output_seconds: Math.round(tl.outputSeconds * 100) / 100 }; },
  };

  function runTool(tl, name, args) {
    const fn = IMPL[name];
    if (!fn) return [{ error: `unknown tool ${name}` }, false];
    try { return [fn(tl, args || {}), true]; } catch (e) { if (e instanceof ToolError) return [{ error: e.message }, false]; throw e; }
  }

  // ------------------------------------------------------------ offline planner
  function contentSentences(tl) {
    return splitSentences(tl.words).filter((s) => {
      if (!tl.kept((s.start + s.end) / 2)) return false;
      const t = plain(s.text);
      return !(t.split(" ").every((w) => FILLERS.has(w)) || /is this recording|can you hear me|are we recording|let me say that again/.test(t));
    });
  }

  function parse(request) {
    const r = request.toLowerCase(), intents = [];
    const has = (...pats) => pats.some((p) => new RegExp(p).test(r));
    const full = has("full edit", "clean (it|this) up", "polish", "make it ready", "tidy (it|this) up");
    if (has("\\bundo\\b", "go back", "revert", "take that back")) intents.push(["undo", {}]);
    if (has("(delete|remove|cut) (the )?(whole|entire|all of the) (video|thing|clip)", "(delete|remove|cut) everything")) intents.push(["delete_all", {}]);
    if (full || has("false start", "is this recording", "chatter", "before (i|she|he|they) (start|introduce)", "(cut|trim|remove) the (start|beginning|intro)", "start where")) intents.push(["false_start", {}]);
    if (full || has("retake", "say that again", "flub", "mistake", "second take", "repeat")) intents.push(["retake", {}]);
    if (full || has("sign.?off", "outro", "that's it", "(cut|trim|remove) the end(ing)?")) intents.push(["sign_off", {}]);
    if (full || has("pause", "silence", "dead air", "gaps?\\b", "tighten", "jump.?cut")) {
      const tight = has("jump.?cut", "tight", "snappy", "fast.?paced");
      intents.push(["pauses", { min_seconds: tight ? 0.5 : 0.7, keep_seconds: tight ? 0.2 : 0.3 }]);
    }
    let m = r.match(/(\d+)\s*(?:-|\s)?(?:s\b|sec|second)/);
    if (m && has("under", "teaser", "short", "max", "less than", "at most", "into an?", "\\bcut (it )?to", "no (more|longer) than", "trailer", "clip")) intents.push(["shorten", { max_seconds: +m[1] }]);
    m = r.match(/(\d+(?:\.\d+)?)\s*x\b/);
    if (m && has("speed", "faster", "slow", "\\dx")) intents.push(["speed", { factor: +m[1] }]);
    else if (has("speed (it |this )?up", "faster", "quicker", "pick up the pace")) intents.push(["speed", { factor: has("little|bit|slightly|touch") ? 1.15 : 1.25 }]);
    else if (has("slow (it |this )?down", "slower")) intents.push(["speed", { factor: 0.9 }]);
    if (has("vertical", "9:16", "reels?\\b", "shorts\\b", "tiktok", "stories", "portrait")) intents.push(["aspect", { aspect: "9:16", focus: 0.5 }]);
    else if (has("square", "1:1")) intents.push(["aspect", { aspect: "1:1", focus: 0.5 }]);
    else if (has("4:5", "\\bfeed\\b")) intents.push(["aspect", { aspect: "4:5", focus: 0.5 }]);
    else if (has("landscape", "16:9", "youtube", "horizontal")) intents.push(["aspect", { aspect: "16:9", focus: 0.5 }]);
    if (has("(no|remove|turn off|without) (the )?(captions|subtitles)")) intents.push(["captions", { style: "off" }]);
    else if (full || has("caption", "subtitle", "\\bsubs\\b", "text on screen", "karaoke")) {
      const style = has("karaoke", "word.by.word", "highlight", "animated") ? "karaoke" : has("box", "background") ? "boxed" : "clean";
      intents.push(["captions", { style }]);
    }
    m = request.match(/title[^"'“‘]{0,20}["'“‘](.+?)["'”’](?:\s|$|[,.!])/i);
    if (m) intents.push(["title", { text: m[1].trim(), seconds: 3 }]);
    if (has("(no|remove|turn off|without) (the )?music")) intents.push(["music", { volume: 0, duck: true }]);
    else if (has("music", "soundtrack", "background track", "\\bbeat\\b")) {
      const quiet = has("quiet", "soft", "subtle", "low", "gentle", "background");
      intents.push(["music", { volume: quiet ? 0.12 : 0.2, duck: true }]);
    }
    if (has("fade")) intents.push(["fades", { seconds: 0.5 }]);
    return intents;
  }

  class OfflinePlanner {
    constructor() { this.name = "offline rules"; }
    begin(request, tl) { this.tl = tl; this.intents = parse(request); this.waiting = null; this.done = []; this.notes = []; this.n = 0; }
    call(name, input) { return { id: `call_${++this.n}`, name, input }; }
    describe(name, out) {
      switch (name) {
        case "remove_pauses": return `removed ${out.removed || 0} pauses (${out.removed_seconds || 0}s)`;
        case "trim": return "trimmed the false start or sign-off";
        case "cut": return `cut ${out.removed_seconds}s`;
        case "keep_best": return `kept the ${out.kept.length} strongest sentences`;
        case "set_speed": return `set the speed to ${g(out.speed)}x`;
        case "set_aspect": return `reframed to ${out.aspect}`;
        case "set_captions": return out.captions === "off" ? "turned captions off" : `added ${out.captions} captions`;
        case "add_title": return `added the title "${out.title.text}"`;
        case "add_music": return out.music ? "added a music bed that ducks under the voice" : "removed the music";
        case "set_fades": return "added fades";
        case "undo": return `undid: ${out.undone}`;
        default: return name;
      }
    }
    decide(results) {
      for (const [call, out, ok] of results) {
        if (!ok) this.notes.push(out.error);
        else if (call.name === "search_transcript" && this.waiting === "retake") {
          this.waiting = null;
          const cuts = out.matches.map((m) => this.call("cut", { start: r3((m.previous || m).start - 0.1), end: r3(m.end + 0.1), reason: "flubbed take and 'let me say that again'" }));
          if (!cuts.length) { this.notes.push("I couldn't find a retake in the transcript, so nothing was cut there."); return this.decide([]); }
          this.done.push("cut the flubbed take and the restart");
          return { thought: "Found the restart. Cutting the flubbed sentence and the restart line.", calls: cuts };
        } else if (!(call.name === "cut" && (call.input.reason || "").includes("flubbed"))) this.done.push(this.describe(call.name, out));
      }
      if (!this.intents.length) return { calls: [], final_text: this.reply() };
      const [kind, args] = this.intents.shift();
      const tl = this.tl;
      const one = (name, a, thought = "") => ({ thought, calls: [this.call(name, a)] });
      switch (kind) {
        case "undo": return one("undo", {}, "Undoing the last edit.");
        case "delete_all": return one("cut", { start: 0, end: tl.duration, reason: "user asked" }, "That would remove the whole video. Trying, the tools decide.");
        case "false_start": {
          const first = contentSentences(tl);
          if (!first.length) return this.decide([]);
          const start = r3(Math.max(0, first[0].start - 0.15));
          if (start <= tl.keep[0][0] + 0.05) { this.notes.push("There's no false start before the first real sentence."); return this.decide([]); }
          return one("trim", { start, end: tl.keep[tl.keep.length - 1][1] }, `The talk really starts at "${first[0].text}". Trimming everything before it.`);
        }
        case "sign_off": {
          const last = contentSentences(tl).filter((s) => !/i think that's it|that's all|thanks for watching/.test(plain(s.text)));
          if (!last.length || last[last.length - 1].end + 0.3 >= tl.keep[tl.keep.length - 1][1] - 0.05) return this.decide([]);
          const l = last[last.length - 1];
          return one("trim", { start: tl.keep[0][0], end: r3(l.end + 0.3) }, `Ending on "${l.text}" and dropping the sign-off after it.`);
        }
        case "retake": this.waiting = "retake"; return one("search_transcript", { phrase: "let me say that again" }, "Looking for the spot where the speaker restarts.");
        case "pauses": return one("remove_pauses", args, "Tightening the pauses.");
        case "shorten": return one("keep_best", args, `Picking the strongest sentences to fit ${g(args.max_seconds)} seconds.`);
        case "speed": return one("set_speed", args);
        case "aspect": return one("set_aspect", args);
        case "captions": return one("set_captions", args);
        case "title": return one("add_title", args);
        case "music": return one("add_music", args);
        case "fades": return one("set_fades", args);
      }
      return this.decide([]);
    }
    reply() {
      const parts = [...new Set(this.done)];
      if (!parts.length && !this.notes.length) return 'I can cut pauses, false starts, retakes and sign-offs, shorten to a length, change speed, reframe to 9:16 / 1:1 / 4:5, add captions, a title, music or fades, and undo. Try: "remove the pauses and make it vertical with captions".';
      let text = parts.length ? `Done: ${parts.join("; ")}. The edit is now ${this.tl.outputSeconds.toFixed(1)}s.` : "";
      if (this.notes.length) text += (text ? " " : "") + this.notes.join(" ");
      return text;
    }
  }

  function runAgent(request, tl, planner, maxSteps = 14) {
    const steps = []; let results = []; let reply = "";
    planner.begin(request, tl);
    let finished = false;
    for (let i = 0; i < maxSteps; i++) {
      const d = planner.decide(results);
      if (d.thought) steps.push({ kind: "thought", text: d.thought });
      if (!d.calls || !d.calls.length) { reply = d.final_text || "I couldn't finish that edit. Nothing else was changed."; finished = true; break; }
      results = [];
      for (const c of d.calls) {
        const [out, ok] = runTool(tl, c.name, c.input);
        steps.push({ kind: "tool", name: c.name, input: c.input, output: out, ok });
        results.push([c, out, ok]);
      }
    }
    if (!finished) reply = `I stopped after ${maxSteps} steps. The edits so far are kept; undo reverses them one by one.`;
    steps.push({ kind: "reply", text: reply });
    return { request, steps, reply };
  }

  return { Timeline, runTool, OfflinePlanner, runAgent, parse, splitSentences, plain };
})();
if (typeof module !== "undefined") module.exports = CR;
