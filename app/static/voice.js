"use strict";
// Voice side of AI Studio: live speech playback (gapless, lip-synced), audio players with waveforms,
// the microphone recorder, and the Voices / Read aloud / Scenes pages. Uses $, $$, api, ndjson, esc, icon,
// state, persona, companion, renderHeader, renderMessages, setStatus, showView from app.js.

// Canvas needs real colours; CSS variables hold light-dark(...) values, so resolve them through a probe element.
const cssColor = (() => {
  const probe = document.createElement("span");
  probe.style.display = "none";
  document.body.appendChild(probe);
  return name => { probe.style.color = `var(${name})`; return getComputedStyle(probe).color; };
})();

// ------------------------------------------------------------------ audio context + level meter
const Audio2 = {
  ctx: null, analyser: null, data: null,
  get() {
    if (!this.ctx) {
      this.ctx = new (window.AudioContext || window.webkitAudioContext)();
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 1024;
      this.analyser.smoothingTimeConstant = .5;
      this.analyser.connect(this.ctx.destination);
      this.data = new Float32Array(this.analyser.fftSize);
    }
    if (this.ctx.state === "suspended") this.ctx.resume();
    return this.ctx;
  },
  level() {
    if (!this.analyser) return 0;
    this.analyser.getFloatTimeDomainData(this.data);
    let s = 0;
    for (const v of this.data) s += v * v;
    return Math.min(1, Math.sqrt(s / this.data.length) * 4.2);
  },
  bands(n) {
    const f = new Uint8Array(this.analyser.frequencyBinCount);
    this.analyser.getByteFrequencyData(f);
    const out = [], step = Math.floor(f.length * .55 / n);
    for (let i = 0; i < n; i++) { let m = 0; for (let j = 0; j < step; j++) m = Math.max(m, f[i * step + j]); out.push(m / 255); }
    return out;
  },
};

// ------------------------------------------------------------------ live speech (chat)
// Pieces arrive as small WAV files (~0.8 s each). They're decoded and scheduled back to back on the Web Audio
// clock, so a sentence streamed in many pieces still sounds continuous.
const Speech = window.Speech = {
  active: false, row: null, sources: new Set(), nextAt: 0, pending: 0, streamOpen: false, token: 0, raf: 0,
  unlock() { Audio2.get(); },
  begin(row) {
    this.stop();
    this.token++;
    this.row = row; this.streamOpen = true; this.active = true; this.nextAt = 0;
  },
  attach(row) {   // the live bubble was re-rendered: keep highlighting the final row
    this.row = row;
    if (this.playing) row.classList.add("speaking");
  },
  end() { this.streamOpen = false; this.maybeDone(); },
  async enqueue(url) {
    const my = this.token;
    this.pending++;
    try {
      const ctx = Audio2.get();
      const buf = await ctx.decodeAudioData(await (await fetch(url)).arrayBuffer());
      if (my !== this.token) return;
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(Audio2.analyser);
      const at = Math.max(ctx.currentTime + .05, this.nextAt);
      src.start(at);
      this.nextAt = at + buf.duration;
      this.sources.add(src);
      src.onended = () => { this.sources.delete(src); this.maybeDone(); };
      this.startVisuals();
    } catch (e) { console.warn("speech piece failed", e); }
    finally { if (my === this.token) { this.pending--; this.maybeDone(); } }
  },
  startVisuals() {
    if (this.playing) return;
    this.playing = true;
    companion.set("speaking");
    if (this.row) this.row.classList.add("speaking");
    const btn = this.row && $('[data-act="play"]', this.row);
    if (btn) { btn.classList.add("on"); btn.innerHTML = icon("stop") + "Stop"; }
    const tick = () => {
      if (!this.playing) return;
      const lvl = Audio2.level();
      companion.face.voice(lvl);
      Ring.draw(Audio2.bands(48), lvl);
      this.raf = requestAnimationFrame(tick);
    };
    tick();
  },
  maybeDone() {
    if (this.streamOpen || this.pending > 0 || this.sources.size) return;
    this.finish();
  },
  finish() {
    if (this.row) {
      this.row.classList.remove("speaking");
      const btn = $('[data-act="play"]', this.row);
      if (btn) { btn.classList.remove("on"); btn.innerHTML = icon("play") + "Play"; }
    }
    const was = this.playing;
    this.playing = false; this.active = false; this.row = null;
    cancelAnimationFrame(this.raf);
    Ring.clear();
    if (was && !state.streaming) companion.set("idle");
  },
  stop() {
    this.token++;
    for (const s of this.sources) { try { s.stop(); } catch {} }
    this.sources.clear();
    this.pending = 0; this.streamOpen = false;
    if (this.ctrl) { this.ctrl.abort(); this.ctrl = null; }
    this.finish();
  },
  async replay(text, voice, row) {
    this.begin(row);
    this.ctrl = new AbortController();
    try {
      await ndjson("/api/speak", { text, voice }, ev => {
        if (ev.type === "audio") this.enqueue(ev.url);
        else if (ev.type === "notice") setStatus(ev.text, "busy");
        else if (ev.type === "error") setStatus(ev.message, "bad");
      }, this.ctrl.signal);
    } catch (e) { if (e.name !== "AbortError") setStatus(e.message, "bad"); }
    this.end();
  },
};

// audio-reactive ring around the companion's portrait
const Ring = {
  c: null,
  draw(bands, lvl) {
    const c = this.c || (this.c = $("#ring"));
    if (!c || reducedMotion.matches) return;
    const g = c.getContext("2d"), W = c.width, H = c.height, cx = W / 2, cy = H / 2, r0 = 136;
    g.clearRect(0, 0, W, H);
    g.strokeStyle = cssColor("--live");
    g.lineCap = "round";
    g.lineWidth = 4;
    const n = bands.length * 2;
    for (let i = 0; i < n; i++) {
      const v = bands[i < bands.length ? i : n - 1 - i];
      const a = (i / n) * Math.PI * 2 - Math.PI / 2, len = 3 + v * 20 + lvl * 4;
      g.globalAlpha = .35 + v * .65;
      g.beginPath();
      g.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0);
      g.lineTo(cx + Math.cos(a) * (r0 + len), cy + Math.sin(a) * (r0 + len));
      g.stroke();
    }
    g.globalAlpha = 1;
  },
  clear() { const c = this.c || $("#ring"); if (c) c.getContext("2d").clearRect(0, 0, c.width, c.height); },
};

// ------------------------------------------------------------------ waveform + player for files
const peakCache = new Map();
async function peaksFor(url, n = 600) {
  if (peakCache.has(url)) return peakCache.get(url);
  const buf = await Audio2.get().decodeAudioData(await (await fetch(url)).arrayBuffer());
  const d = buf.getChannelData(0), step = Math.max(1, Math.floor(d.length / n)), out = [];
  for (let i = 0; i < n; i++) {
    let m = 0;
    for (let j = i * step, e = Math.min(d.length, j + step); j < e; j++) m = Math.max(m, Math.abs(d[j]));
    out.push(m);
  }
  const top = Math.max(.05, ...out);
  const res = { peaks: out.map(v => v / top), duration: buf.duration };
  peakCache.set(url, res);
  return res;
}

function drawWave(canvas, peaks, progress = 0, opts = {}) {
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth, H = canvas.clientHeight;
  if (!W || !H) return;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const g = canvas.getContext("2d");
  g.scale(dpr, dpr);
  const ink = cssColor("--line-strong"), hot = cssColor(opts.color || "--accent");
  const bar = opts.bar || 3, gap = opts.gap || 2, n = Math.floor(W / (bar + gap)), mid = H / 2;
  for (let i = 0; i < n; i++) {
    const v = peaks[Math.floor(i / n * peaks.length)] || 0, h = Math.max(2, v * (H - 6));
    g.fillStyle = i / n <= progress ? hot : ink;
    g.beginPath();
    g.roundRect ? g.roundRect(i * (bar + gap), mid - h / 2, bar, h, bar / 2) : g.rect(i * (bar + gap), mid - h / 2, bar, h);
    g.fill();
  }
}

const fmtTime = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
let currentPlayer = null;

function makePlayer(url, { download = true, onPeaks } = {}) {
  const el = document.createElement("div");
  el.className = "player";
  el.innerHTML = `<button class="round-play" type="button" title="Play">${icon("play")}</button>
    <canvas aria-label="Waveform"></canvas><span class="time">0:00</span>
    ${download ? `<a href="${esc(url)}" download title="Download">${icon("upload").replace("<svg", '<svg style="transform:rotate(180deg)"')}</a>` : ""}`;
  const audio = new Audio(url);
  const btn = $(".round-play", el), cv = $("canvas", el), time = $(".time", el);
  let peaks = null, raf = 0;
  const paint = () => peaks && drawWave(cv, peaks, audio.duration ? audio.currentTime / audio.duration : 0);
  peaksFor(url).then(r => { peaks = r.peaks; time.textContent = fmtTime(r.duration); paint(); if (onPeaks) onPeaks(r); }).catch(() => {});
  new ResizeObserver(paint).observe(cv);
  const loop = () => { paint(); time.textContent = fmtTime(audio.currentTime); if (!audio.paused) raf = requestAnimationFrame(loop); };
  btn.addEventListener("click", () => {
    if (audio.paused) {
      if (currentPlayer && currentPlayer !== audio) currentPlayer.pause();
      currentPlayer = audio;
      audio.play(); loop();
    } else audio.pause();
  });
  audio.addEventListener("play", () => (btn.innerHTML = icon("pause")));
  audio.addEventListener("pause", () => { btn.innerHTML = icon("play"); cancelAnimationFrame(raf); paint(); });
  audio.addEventListener("ended", () => { btn.innerHTML = icon("play"); audio.currentTime = 0; paint(); time.textContent = fmtTime(audio.duration); });
  cv.addEventListener("click", e => {
    if (!audio.duration) return;
    audio.currentTime = (e.offsetX / cv.clientWidth) * audio.duration;
    paint();
  });
  el.audio = audio;
  return el;
}

function playUrl(url) {
  if (currentPlayer) currentPlayer.pause();
  currentPlayer = new Audio(url);
  currentPlayer.play();
}

// ------------------------------------------------------------------ microphone recorder -> WAV
const Recorder = {
  rec: null,
  async start(onLevel) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    const ctx = new AudioContext();
    const src = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [];
    proc.onaudioprocess = e => {
      const d = e.inputBuffer.getChannelData(0);
      chunks.push(new Float32Array(d));
      let m = 0; for (const v of d) m = Math.max(m, Math.abs(v));
      onLevel(m, chunks.length * 4096 / ctx.sampleRate);
    };
    src.connect(proc); proc.connect(ctx.destination);
    this.rec = { stream, ctx, proc, chunks };
  },
  async stop() {
    const r = this.rec; this.rec = null;
    if (!r) return null;
    r.proc.disconnect(); r.stream.getTracks().forEach(t => t.stop());
    const sr = r.ctx.sampleRate; await r.ctx.close();
    const len = r.chunks.reduce((a, c) => a + c.length, 0), pcm = new Float32Array(len);
    let o = 0; for (const c of r.chunks) { pcm.set(c, o); o += c.length; }
    return encodeWav(pcm, sr);
  },
};

function encodeWav(pcm, sr) {
  const buf = new ArrayBuffer(44 + pcm.length * 2), v = new DataView(buf);
  const w = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  w(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); w(8, "WAVE"); w(12, "fmt ");
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, sr, true);
  v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, "data");
  v.setUint32(40, pcm.length * 2, true);
  for (let i = 0; i < pcm.length; i++) v.setInt16(44 + i * 2, Math.max(-1, Math.min(1, pcm[i])) * 0x7fff, true);
  return new Blob([buf], { type: "audio/wav" });
}

// ------------------------------------------------------------------ the voice pages
const IDEAS = [
  ["Warm narrator", "Calm middle-aged man, warm deep voice, steady unhurried pace, like a documentary narrator."],
  ["Bright friend", "Energetic young woman in her twenties, bright and expressive, quick pace, often laughing."],
  ["Old storyteller", "Very old man, raspy and slightly shaky voice, slow and gentle."],
  ["Dry teen", "Sarcastic teenage girl, crisp enunciation, dry and unimpressed tone."],
  ["Trailer voice", "Deep booming movie-trailer announcer, dramatic pauses, very intense."],
  ["Soft café host", "Soft-spoken young woman, cozy and gentle, slightly breathy, relaxed pace."],
];
const CAST_COLORS = ["#ff7350", "#46d3ab", "#7aa7ff", "#f5c04a", "#d58cff", "#ff8fb4", "#8fd14f", "#5fd0e0"];

const VoiceUI = window.VoiceUI = {
  voices: [], quality: "high", langs: ["auto", "english"], ready: null,
  create: { source: null },   // {type: "design", id} | {type: "record", blob}

  init() {
    if (this.ready) return this.ready;
    this.ready = (async () => {
      try {
        const st = await api("/api/voice/status");
        this.quality = st.settings.voice_quality;
        this.langs = st.languages;
        this.available = st.available;
        if (!st.available) setStatus(st.reason, "bad");
        if (!st.fast_available) $('[data-quality="fast"]').disabled = true;
      } catch (e) { this.available = false; }
      this.fillLangs();
      this.renderQuality();
      await this.refreshVoices();
    })();
    return this.ready;
  },

  onShow(view) {
    this.init().then(() => {
      if (view === "voices") this.renderLibrary();
      if (view === "read") this.loadRecent("read");
      if (view === "scenes") this.loadRecent("scenes");
    });
  },

  langLabel: l => l === "auto" ? "Auto-detect" : l[0].toUpperCase() + l.slice(1),
  fillLangs() {
    const opts = sel => this.langs.map(l => `<option value="${l}" ${l === sel ? "selected" : ""}>${this.langLabel(l)}</option>`).join("");
    $("#dLang").innerHTML = opts("english");
    $("#rLang").innerHTML = opts("english");
    $("#sceneLang").innerHTML = opts("auto");
    $("#readLang").innerHTML = `<option value="">Voice's own</option>` + opts("");
  },

  renderQuality() {
    $$("[data-quality]").forEach(b => b.setAttribute("aria-checked", String(b.dataset.quality === this.quality)));
  },

  async refreshVoices() {
    try { this.voices = await api("/api/voices"); } catch { this.voices = []; }
    const opts = (sel, none) => (none ? `<option value="">${none}</option>` : "") +
      this.voices.map(v => `<option value="${esc(v.name)}" ${v.name === sel ? "selected" : ""}>${esc(v.name)}</option>`).join("");
    const rv = $("#readVoice").value;
    $("#readVoice").innerHTML = this.voices.length ? opts(rv) : `<option value="">No voices yet</option>`;
    const pv = $("#pVoice").value;
    $("#pVoice").innerHTML = opts(pv, "No voice (text only)");
    $$(".cast-row select").forEach(s => { const v = s.value; s.innerHTML = opts(v, "Choose a voice…") + `<option value="__none">Not a character</option>`; s.value = v; });
    this.renderLibrary();
    return this.voices;
  },

  usedBy(name) { return state.personas.filter(p => p.voice === name).map(p => p.name); },

  renderLibrary() {
    const el = $("#voiceList");
    $("#voiceCount").textContent = this.voices.length ? `${this.voices.length} saved` : "";
    if (!this.voices.length) {
      el.innerHTML = `<div class="empty-state">No voices yet. Describe one on the left, or record yourself.</div>`;
      return;
    }
    el.innerHTML = this.voices.map(v => {
      const users = this.usedBy(v.name);
      return `<div class="voice-card" data-voice="${esc(v.name)}">
        <button class="round-play" type="button" data-vplay title="Play reference">${icon("play")}</button>
        <div><div class="vname">${esc(v.name)}</div>
          <div class="vdesc" title="${esc(v.description || v.ref_text)}">${esc(v.description && v.description !== "(from recording)" ? v.description : "“" + (v.ref_text || "") + "”")}</div>
          <div class="vmeta">${v.source === "recording" ? "Recorded" : "Designed"} · ${v.ref_seconds}s · ${this.langLabel(v.language || "auto")}${users.length ? ` · <span class="who-uses">voice of ${esc(users.join(", "))}</span>` : ""}</div></div>
        <button class="icon-btn" type="button" data-vdel title="Delete voice">${icon("trash")}</button>
      </div>`;
    }).join("");
  },

  // ---------- create (design / record)
  setCreateResult(url, source, label) {
    this.create.source = source;
    $("#createEmpty").hidden = true;
    const slot = $("#createPlayer");
    slot.innerHTML = "";
    const p = makePlayer(url, { onPeaks: r => drawWave($("#createWave"), r.peaks, 0, { bar: 4, gap: 3 }) });
    slot.appendChild(p);
    $("#saveVoice").disabled = false;
    this.status("#createStatus", label, "good");
    p.audio.play().catch(() => {});
  },
  status(sel, text, kind = "") { const el = $(sel); el.textContent = text; el.className = "status-line " + kind; },

  async design(e) {
    e.preventDefault();
    const btn = $("#dCreate");
    btn.disabled = true;
    $(".wave-stage").classList.add("busy");
    this.status("#createStatus", "Creating the voice… (the first one takes a few seconds longer)");
    try {
      const r = await api("/api/voices/design", { method: "POST", body: { description: $("#dDesc").value, text: $("#dText").value, language: $("#dLang").value } });
      this.setCreateResult(r.url, { type: "design", id: r.id }, r.warning || `Preview ready (${r.seconds}s). Like it? Name it and save. Not quite? Create again for a new take.`);
    } catch (err) { this.status("#createStatus", err.message, "bad"); }
    btn.disabled = false;
    $(".wave-stage").classList.remove("busy");
  },

  async toggleRecord() {
    const btn = $("#recBtn");
    if (Recorder.rec) {
      const blob = await Recorder.stop();
      btn.classList.remove("recording"); $("span", btn).textContent = "Record again";
      this.useClip(blob, "Recording");
      return;
    }
    try {
      const cv = $("#createWave"), live = [];
      await Recorder.start((lvl, secs) => {
        live.push(lvl); if (live.length > 300) live.shift();
        drawWave(cv, live, 1, { color: "--danger", bar: 4, gap: 3 });
        $("#recInfo").textContent = `Recording… ${secs.toFixed(0)}s (aim for 10–15)`;
        if (secs > 40) this.toggleRecord();
      });
      $("#createEmpty").hidden = true;
      btn.classList.add("recording"); $("span", btn).textContent = "Stop";
    } catch (err) { this.status("#createStatus", "Couldn't use the microphone: " + err.message, "bad"); }
  },

  useClip(blob, label) {
    const url = URL.createObjectURL(blob);
    peaksFor(url).then(r => { $("#recInfo").textContent = `${label}: ${r.duration.toFixed(1)}s` + (r.duration > 20 ? " (long; 10–15s is ideal)" : r.duration < 3 ? " (too short)" : ""); }).catch(() => {
      $("#recInfo").textContent = `${label} loaded (can't preview this format, but it can still be saved)`;
    });
    this.setCreateResult(url, { type: "record", blob }, "Now type exactly what is said in the clip, name the voice and save.");
  },

  async save() {
    const name = $("#saveName").value.trim(), src = this.create.source;
    if (!name) { this.status("#createStatus", "Give the voice a name first.", "bad"); $("#saveName").focus(); return; }
    if (!src) return;
    const btn = $("#saveVoice");
    btn.disabled = true;
    this.status("#createStatus", "Saving…");
    try {
      const replace = $("#saveReplace").checked;
      const r = src.type === "design"
        ? await api("/api/voices/from-design", { method: "POST", body: { id: src.id, name, replace } })
        : await api(`/api/voices/upload?` + new URLSearchParams({ name, transcript: $("#rText").value, language: $("#rLang").value,
            no_transcript: $("#rNoText").checked, replace }), { method: "POST", body: src.blob });
      this.status("#createStatus", r.message + " Give it to a personality in Personalities → Voice.", "good");
      $("#saveName").value = "";
      await this.refreshVoices();
    } catch (err) { this.status("#createStatus", err.message, "bad"); }
    btn.disabled = false;
  },

  // ---------- persona editor: voice section
  fillPersonaVoice(p) {
    this.init().then(() => {
      $("#pVoice").innerHTML = `<option value="">No voice (text only)</option>` +
        this.voices.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join("");
      $("#pVoice").value = this.voices.some(v => v.name === p.voice) ? p.voice : "";
      $("#pDesign").hidden = true;
      $("#pdPlayer").innerHTML = ""; $("#pdStatus").textContent = ""; $("#pdUse").disabled = true;
      $("#pdDesc").value = "";
      $("#pdDesc").placeholder = `How does ${p.name || "this personality"} sound? e.g. Warm young woman in her late twenties, relaxed and friendly, a smile in her voice`;
      $("#pdText").value = `Hey, it's ${p.name || "me"}! It's so nice to talk to you. Tell me how your day is going.`;
      this.pd = null;
    });
  },

  async personaDesign() {
    const btn = $("#pdCreate");
    btn.disabled = true;
    $("#pdStatus").textContent = "Creating…";
    try {
      const r = await api("/api/voices/design", { method: "POST", body: { description: $("#pdDesc").value, text: $("#pdText").value, language: "english" } });
      this.pd = r;
      $("#pdPlayer").innerHTML = "";
      const pl = makePlayer(r.url, { download: false });
      $("#pdPlayer").appendChild(pl);
      pl.audio.play().catch(() => {});
      $("#pdUse").disabled = false;
      $("#pdStatus").textContent = r.warning || "Like it? Use it. Not quite? Create again or change the description.";
    } catch (err) { $("#pdStatus").textContent = err.message; }
    btn.disabled = false;
  },

  async personaUse() {
    const name = ($("#personaForm").elements.name.value || "").trim();
    if (!name) { $("#pdStatus").textContent = "Give the personality a name first."; return; }
    const exists = this.voices.some(v => v.name.toLowerCase() === name.toLowerCase());
    if (exists && !confirm(`Replace the existing voice called "${name}"?`)) return;
    $("#pdUse").disabled = true;
    $("#pdStatus").textContent = "Saving the voice…";
    try {
      await api("/api/voices/from-design", { method: "POST", body: { id: this.pd.id, name, replace: exists } });
      await this.refreshVoices();
      $("#pVoice").value = this.voices.find(v => v.name.toLowerCase() === name.toLowerCase())?.name || "";
      await savePersona();
      $("#pdStatus").textContent = `Saved as "${name}" and given to ${name}. Turn on the speaker in the chat to hear it.`;
      $("#personaSaved").textContent = "Saved.";
    } catch (err) { $("#pdStatus").textContent = err.message; $("#pdUse").disabled = false; }
  },

  // ---------- read aloud & scenes
  async runJob(kind) {
    const isRead = kind === "read";
    const prog = $(isRead ? "#readProg" : "#sceneProg"), bar = $("div", prog), statusSel = isRead ? "#readStatus" : "#sceneStatus";
    const btn = $(isRead ? "#readGo" : "#sceneGo"), slot = $(isRead ? "#readPlayer" : "#scenePlayer");
    let body;
    if (isRead) {
      if (!$("#readVoice").value) { this.status(statusSel, "Create a voice first (Voices).", "bad"); return; }
      body = { voice: $("#readVoice").value, text: $("#readText").value, language: $("#readLang").value || null,
               sentence_pause: +$("#readSp").value, paragraph_pause: +$("#readPp").value };
    } else {
      const cast = {}, not = [];
      $$(".cast-row").forEach(r => {
        const n = r.dataset.name, v = $("select", r).value;
        if (v === "__none") not.push(n); else cast[n] = v;
      });
      body = { script: $("#sceneText").value, cast, not_characters: not, language: $("#sceneLang").value, pause: +$("#scenePause").value };
    }
    btn.disabled = true; prog.hidden = false; bar.style.width = "2%"; slot.innerHTML = "";
    this.status(statusSel, "Starting…");
    try {
      await ndjson(isRead ? "/api/studio/read" : "/api/studio/scene", body, ev => {
        if (ev.type === "progress") { bar.style.width = Math.max(2, ev.fraction * 100) + "%"; this.status(statusSel, ev.text); }
        else if (ev.type === "done") {
          bar.style.width = "100%";
          this.status(statusSel, "Done: " + ev.summary + ". Saved in outputs.", "good");
          const p = makePlayer(ev.url); slot.appendChild(p); p.audio.play().catch(() => {});
        } else if (ev.type === "error") this.status(statusSel, ev.message, "bad");
      });
    } catch (err) { this.status(statusSel, err.message, "bad"); }
    btn.disabled = false;
    setTimeout(() => (prog.hidden = true), 1200);
    this.loadRecent(kind);
  },

  async findCast() {
    const r = await api("/api/studio/detect", { method: "POST", body: { script: $("#sceneText").value } });
    const list = $("#castList");
    if (!r.speakers.length) { list.innerHTML = `<p class="hint">No characters found. Write lines like <b>Mia: Hello there!</b></p>`; $("#sceneGo").disabled = true; return; }
    const opts = `<option value="">Choose a voice…</option>` + this.voices.map(v => `<option value="${esc(v.name)}">${esc(v.name)}</option>`).join("") + `<option value="__none">Not a character</option>`;
    list.innerHTML = r.speakers.slice(0, 12).map((n, i) => `<div class="cast-row" data-name="${esc(n)}">
      <div class="cast-name"><i style="background:${CAST_COLORS[i % CAST_COLORS.length]}"></i>${esc(n)}</div>
      <select aria-label="Voice for ${esc(n)}">${opts}</select></div>`).join("");
    $$(".cast-row").forEach(row => {
      const s = r.suggested[row.dataset.name];
      if (s) $("select", row).value = s;
      else if (/^(note|notes|scene|sfx|music|narration note)$/i.test(row.dataset.name)) $("select", row).value = "__none";
    });
    $("#sceneGo").disabled = false;
    this.status("#sceneStatus", `${r.speakers.length} found. Pick a voice for each, then Perform.` + (this.voices.length ? "" : " (Create voices first in Voices.)"));
  },

  async loadRecent(kind) {
    const el = $(kind === "read" ? "#readRecent" : "#sceneRecent");
    try {
      const list = await api(`/api/outputs?limit=8&kind=${kind === "read" ? "scripts" : "conversations"}`);
      el.innerHTML = list.length ? "" : `<div class="hint">Nothing yet.</div>`;
      for (const o of list) el.appendChild(outputRow(o, () => this.loadRecent(kind)));
    } catch { el.innerHTML = ""; }
  },

  // ---------- storage dialog: see what's taking space, delete single files or whole groups
  async loadStorage() {
    const box = $("#storageList");
    try {
      const s = await api("/api/storage");
      const open = new Set($$(".store-cat.open").map(c => c.dataset.kind));
      box.innerHTML = "";
      let dataHead = false;
      const unit = { speech: ["reply", "replies"], images: ["picture", "pictures"], videos: ["video", "videos"], chats: ["chat", "chats"],
        memories: ["memory", "memories"] };
      for (const c of s.categories) {
        if (c.key === "other" && !c.count) continue;
        if (c.group === "data" && !dataHead) {
          dataHead = true;
          const h = document.createElement("div");
          h.className = "store-group";
          h.innerHTML = `<h3>Your chats, memories and documents</h3>
            <div class="store-note">Not part of “Delete everything”: each is deleted only with its own button. Deleted text is overwritten in the database file, not just hidden.</div>`;
          box.appendChild(h);
        }
        const [one, many] = unit[c.key] || ["file", "files"];
        const cat = document.createElement("div");
        cat.className = "store-cat";
        cat.dataset.kind = c.key;
        const each = !c.group && !["speech", "images", "videos"].includes(c.key) && c.count > 0;
        cat.innerHTML = `<div class="store-head">
            <button class="store-toggle" type="button" ${each ? "" : "disabled"}>${icon("play").replace('class="ic"', 'class="ic chev"')}
              <span class="store-name">${esc(c.label)}</span>
              <span class="store-meta">${c.count} ${c.count === 1 ? one : many}${c.bytes ? " · " + fmtSize(c.bytes) : ""}</span></button>
            <button class="btn ghost sm" type="button" data-purge="${c.key}" ${c.count ? "" : "disabled"}>${icon("trash")}Delete all</button>
          </div>
          ${c.key === "speech" ? `<div class="store-note">Spoken chat replies are kept for 7 days so “Play” on an old message is instant, then deleted automatically.</div>` : ""}
          ${c.key === "images" ? `<div class="store-note">Pictures from the Images page and the chat. Delete single pictures on the Images page.</div>` : ""}
          ${c.key === "videos" ? `<div class="store-note">Videos from the Video page, with their descriptions and starting pictures. Delete single videos on the Video page.</div>` : ""}
          ${c.key === "chats" ? `<div class="store-note">Every chat with every personality, and their spoken replies. Delete single chats from the chat list.</div>` : ""}
          ${c.key === "memories" ? `<div class="store-note">What your personalities remember about you. Delete single ones under Memories.</div>` : ""}
          ${c.key === "documents" ? `<div class="store-note">Files in the documents folder that chats can search, and their search index.</div>` : ""}
          <div class="store-items" hidden></div>`;
        box.appendChild(cat);
        if (each) {
          $(".store-toggle", cat).addEventListener("click", () => this.toggleStoreCat(cat));
          if (open.has(c.key)) this.toggleStoreCat(cat);
        }
      }
      $("#storageStatus").textContent = `Total: ${fmtSize(s.total_bytes)}`;
      $("#purgeAllBtn").disabled = !s.total_bytes;
    } catch (err) { $("#storageStatus").textContent = err.message; }
  },

  async toggleStoreCat(cat) {
    const items = $(".store-items", cat);
    const opening = items.hidden;
    cat.classList.toggle("open", opening);
    items.hidden = !opening;
    if (!opening) return;
    const list = await api(`/api/outputs?limit=500&kind=${cat.dataset.kind}`);
    items.innerHTML = "";
    for (const o of list) items.appendChild(outputRow(o, () => this.afterDelete()));
  },

  async purge(what) {
    const labels = { scripts: "all Read aloud files", conversations: "all Scenes", designs: "all voice design previews",
      speech: "all spoken chat replies", other: "the other audio files", images: "all pictures", videos: "all videos",
      all: "ALL generated audio, pictures and videos", chats: "ALL chats (and their spoken replies)",
      memories: "ALL memories", documents: "ALL documents and their search index" };
    const mine = ["chats", "memories", "documents"].includes(what);
    const note = mine ? "Saved voices and personalities are not affected."
      : "Saved voices, chats and memories are not affected.";
    if (!confirm(`Delete ${labels[what] || what}? This can't be undone.\n\n${note}`)) return;
    try {
      const r = await api("/api/storage/purge", { method: "POST", body: { what } });
      setStatus(`Deleted. Freed ${fmtSize(r.freed_bytes)}.`);
    } catch (err) { alert(err.message); }
    this.afterDelete();
  },

  afterDelete() {
    if ($("#storageDialog").open) this.loadStorage();
    if (window.afterDataPurge) window.afterDataPurge();
    if (state.view === "read") this.loadRecent("read");
    if (state.view === "scenes") this.loadRecent("scenes");
    if (state.view === "images" && window.ImageUI) ImageUI.loadGallery();
    if (state.view === "videos" && window.VideoUI) VideoUI.loadGallery();
  },
};

// one row for a generated file: play · name · download · delete
function outputRow(o, onDeleted) {
  const item = document.createElement("div");
  item.className = "recent-item";
  const name = o.name.replace(/^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d_/, "").replace(/_/g, " ") || o.name;
  item.innerHTML = `<button class="round-play" type="button" title="Play">${icon("play")}</button>
    <div class="grow"><div class="rname" title="${esc(o.name)}">${esc(name)}</div>
    <div class="rmeta">${new Date(o.modified * 1000).toLocaleString()} · ${fmtTime(o.seconds)} · ${fmtSize(o.size)}</div></div>
    <a class="icon-btn" href="${esc(o.url)}" download title="Download">${icon("upload").replace("<svg", '<svg style="transform:rotate(180deg)"')}</a>
    <button class="icon-btn del" type="button" title="Delete">${icon("trash")}</button>`;
  $(".round-play", item).addEventListener("click", () => playUrl(o.url));
  $(".del", item).addEventListener("click", async () => {
    if (!confirm(`Delete "${name}"?`)) return;
    if (currentPlayer && currentPlayer.src.endsWith(o.url)) currentPlayer.pause();
    try { await api(o.url, { method: "DELETE" }); item.remove(); onDeleted && onDeleted(); }
    catch (err) { alert(err.message); }
  });
  return item;
}

// ------------------------------------------------------------------ wiring
(() => {
  // storage dialog + every "Delete all" button (Storage window, Recent lists)
  $('[data-open="storageDialog"]').addEventListener("click", () => VoiceUI.loadStorage());
  $("#purgeAllBtn").addEventListener("click", () => VoiceUI.purge("all"));
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-purge]");
    if (b && !b.disabled) VoiceUI.purge(b.dataset.purge);
  });

  $("#dIdeas").innerHTML = IDEAS.map(([t, d]) => `<button type="button" data-idea="${esc(d)}">${esc(t)}</button>`).join("");
  $("#dIdeas").addEventListener("click", e => { const b = e.target.closest("[data-idea]"); if (b) $("#dDesc").value = b.dataset.idea; });
  $$(".tab").forEach(t => t.addEventListener("click", () => {
    $$(".tab").forEach(x => x.classList.toggle("active", x === t));
    $$(".tab-panel").forEach(p => (p.hidden = p.dataset.panel !== t.dataset.tab));
  }));
  $("#designForm").addEventListener("submit", e => VoiceUI.design(e));
  $("#recBtn").addEventListener("click", () => VoiceUI.toggleRecord());
  $("#recFile").addEventListener("change", e => { const f = e.target.files[0]; e.target.value = ""; if (f) VoiceUI.useClip(f, f.name); });
  $("#saveVoice").addEventListener("click", () => VoiceUI.save());
  $("#saveName").addEventListener("keydown", e => { if (e.key === "Enter") VoiceUI.save(); });

  $("#voiceList").addEventListener("click", async e => {
    const card = e.target.closest("[data-voice]");
    if (!card) return;
    const name = card.dataset.voice, v = VoiceUI.voices.find(x => x.name === name);
    if (e.target.closest("[data-vplay]")) playUrl(v.reference_url);
    if (e.target.closest("[data-vdel]")) {
      const users = VoiceUI.usedBy(name);
      if (!confirm(`Delete the voice "${name}"?` + (users.length ? ` ${users.join(", ")} will go back to text only.` : ""))) return;
      try {
        const r = await api(`/api/voices/${encodeURIComponent(name)}`, { method: "DELETE" });
        if (r.personas_cleared && r.personas_cleared.length) { await loadPersonas(); renderHeader(); renderMessages(); }
        await VoiceUI.refreshVoices();
      }
      catch (err) { alert(err.message); }
    }
  });

  $$("[data-quality]").forEach(b => b.addEventListener("click", async () => {
    try {
      const s = await api("/api/settings", { method: "PUT", body: { voice_quality: b.dataset.quality } });
      VoiceUI.quality = s.voice_quality;
      VoiceUI.renderQuality();
      renderHeader();
      setStatus(VoiceUI.quality === "fast"
        ? "Fast voice: speech starts in about a second (uses a smaller chat model while the speaker is on)."
        : "High quality: your personality's own model and the best voice.");
    } catch (err) { setStatus(err.message, "bad"); }
  }));

  // persona editor voice section
  $("#pVoicePlay").addEventListener("click", () => {
    const v = VoiceUI.voices.find(x => x.name === $("#pVoice").value);
    if (v) playUrl(v.reference_url); else $("#pdStatus").textContent = "Pick a voice first, or design a new one.";
  });
  $("#pVoiceNew").addEventListener("click", () => { $("#pDesign").hidden = !$("#pDesign").hidden; if (!$("#pDesign").hidden) $("#pdDesc").focus(); });
  $("#pdCreate").addEventListener("click", () => VoiceUI.personaDesign());
  $("#pdUse").addEventListener("click", () => VoiceUI.personaUse());

  // read aloud
  const out = (i, o, unit) => { const f = () => ($(o).textContent = $(i).value + unit); $(i).addEventListener("input", f); f(); };
  out("#readSp", "#readSpOut", "s"); out("#readPp", "#readPpOut", "s"); out("#scenePause", "#scenePauseOut", "s");
  const count = () => { const t = $("#readText").value.trim(); const w = t ? t.split(/\s+/).length : 0;
    $("#readCount").textContent = w ? `${w} words · about ${fmtTime(w / 2.6)} of speech` : ""; };
  $("#readText").addEventListener("input", count);
  $("#readFile").addEventListener("change", async e => { const f = e.target.files[0]; e.target.value = ""; if (f) { $("#readText").value = await f.text(); count(); } });
  $("#readGo").addEventListener("click", () => VoiceUI.runJob("read"));
  // scenes
  $("#sceneFind").addEventListener("click", () => VoiceUI.findCast());
  $("#sceneGo").addEventListener("click", () => VoiceUI.runJob("scenes"));
  $("#sceneText").addEventListener("input", () => { if ($$(".cast-row").length) $("#sceneStatus").textContent = "Script changed: click Find characters again if you added someone."; });

  window.addEventListener("load", () => VoiceUI.init().then(() => renderHeader()));
})();
