"use strict";
// Football page: review game film one play at a time (server side: app/football.py).
// Uses $, $$, api, esc, icon, state from app.js.

const FB_PLAYS = [
  ["Offense", ["Run", "Catch", "Touchdown", "2-pt conversion", "Broken tackle", "Stiff-arm", "Block"]],
  ["Defense", ["Tackle", "Big hit", "Interception", "Pass breakup", "Blitz / pressure", "Forced fumble", "Fumble recovery", "Shed block", "Coverage"]],
  ["Special teams", ["Kick return", "Punt return", "Kick coverage"]],
  ["Any", ["Hustle", "Learn from it"]],
];
const FB_PRESENT = [["yes", "Yes"], ["no", "No"], ["unsure", "Can't tell"]];
const FB_KINDS = [["offense", "Offense"], ["defense", "Defense"], ["special", "Special teams"], ["warmup", "Warm-up"], ["other", "Other"]];
const FB_KEEP = [["highlight", "Highlight reel"], ["training", "Training clip"], ["skip", "Skip"]];
const FB_FILTERS = [["all", "All"], ["todo", "To review"], ["in", "In play"], ["highlight", "Reel"]];
const FB_SPEEDS = [["0.25", "¼×"], ["0.5", "½×"], ["1", "1×"]];
const FB_ACTIVE = ["queued", "index", "previews"];

function fbTime(t, tenths = true) {
  if (t == null || !isFinite(t)) return "–";
  const m = Math.floor(t / 60), s = t - m * 60;
  return `${m}:${(tenths ? s.toFixed(1) : Math.floor(s).toString()).padStart(tenths ? 4 : 2, "0")}`;
}

function fbDay(day) {
  const d = new Date(day + "T12:00:00");
  return isNaN(d) ? day : d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

const FootballUI = {
  ready: false,
  films: [],
  film: null,          // the open film with its clips
  cur: null,           // current clip
  filter: "all",
  player: { name: "", number: "" },
  saveTimer: null,
  pollTimer: null,
  raf: 0,

  onShow(view) {
    if (view !== "football") { if (this.ready) this.v.pause(); return; }
    if (!this.ready) this.init();
    this.refresh();
  },

  init() {
    this.ready = true;
    this.v = $("#fbVideo");
    this.canvas = $("#fbSpot");
    this.filter = localStorage.getItem("fbFilter") || "all";
    const seg = (el, items) => (el.innerHTML = items.map(([v, l]) =>
      `<button type="button" role="radio" data-v="${esc(v)}" aria-checked="false">${esc(l)}</button>`).join(""));
    seg($("#fbPresent"), FB_PRESENT);
    seg($("#fbKind"), FB_KINDS);
    seg($("#fbKeep"), FB_KEEP);
    seg($("#fbFilter"), FB_FILTERS);
    seg($("#fbSpeed"), FB_SPEEDS);
    $("#fbPlays").innerHTML = FB_PLAYS.map(([group, plays]) =>
      `<span class="fb-chipgroup">${esc(group)}</span>` +
      plays.map(p => `<button type="button" data-play="${esc(p)}" aria-pressed="false">${esc(p)}</button>`).join("")).join("");
    $("#fbRating").innerHTML = [1, 2, 3, 4, 5].map(n =>
      `<button type="button" role="radio" data-n="${n}" aria-checked="false" title="${n} of 5">${icon("star")}</button>`).join("");

    // one-of-many choices: clicking the chosen one again clears it
    for (const [id, field] of [["#fbPresent", "present"], ["#fbKind", "kind"], ["#fbKeep", "keep"]]) {
      $(id).addEventListener("click", e => {
        const b = e.target.closest("[data-v]");
        if (!b || !this.cur) return;
        const r = this.cur.review;
        r[field] = r[field] === b.dataset.v ? "" : b.dataset.v;
        this.changed();
      });
    }
    $("#fbPlays").addEventListener("click", e => {
      const b = e.target.closest("[data-play]");
      if (!b || !this.cur) return;
      const r = this.cur.review, p = b.dataset.play;
      r.plays = r.plays.includes(p) ? r.plays.filter(x => x !== p) : [...r.plays, p];
      this.changed();
    });
    $("#fbRating").addEventListener("click", e => {
      const b = e.target.closest("[data-n]");
      if (b) this.rate(+b.dataset.n);
    });
    $("#fbNotes").addEventListener("input", () => {
      if (!this.cur) return;
      this.cur.review.notes = $("#fbNotes").value;
      this.changed(false);
    });
    $("#fbFilter").addEventListener("click", e => {
      const b = e.target.closest("[data-v]");
      if (!b) return;
      this.filter = b.dataset.v;
      localStorage.setItem("fbFilter", this.filter);
      this.renderList();
    });
    $("#fbSpeed").addEventListener("click", e => {
      const b = e.target.closest("[data-v]");
      if (b) this.setSpeed(+b.dataset.v);
    });

    // film list + clips
    $("#fbFilm").addEventListener("change", () => this.openFilm($("#fbFilm").value));
    $("#fbClips").addEventListener("click", e => {
      const b = e.target.closest(".fb-clip");
      if (b) this.select(b.dataset.id);
    });
    $("#fbClips").addEventListener("change", e => {
      const inp = e.target.closest("[data-day]");
      if (inp) this.saveGame(inp.dataset.day, inp.value);
    });
    $("#fbAdd").addEventListener("click", () => this.openAdd());
    $("#fbAddForm").addEventListener("submit", e => { e.preventDefault(); this.addFilm(); });
    $("#fbRescan").addEventListener("click", () => this.rescan());
    $("#fbForget").addEventListener("click", () => this.forget());
    for (const id of ["#fbPlayerName", "#fbPlayerNum"]) $(id).addEventListener("change", () => this.savePlayer());

    // player
    const v = this.v;
    $("#fbPlay").addEventListener("click", () => this.togglePlay());
    $("#fbBack").addEventListener("click", () => this.step(-1));
    $("#fbFwd").addEventListener("click", () => this.step(1));
    $("#fbPrevClip").addEventListener("click", () => this.move(-1));
    $("#fbNextClip").addEventListener("click", () => this.move(1));
    $("#fbSeek").addEventListener("input", () => {
      if (v.duration) v.currentTime = $("#fbSeek").value / 1000 * v.duration;
    });
    v.addEventListener("play", () => { this.playIcon(); this.loop(); });
    v.addEventListener("pause", () => { this.playIcon(); this.draw(); });
    v.addEventListener("timeupdate", () => this.tick());
    v.addEventListener("seeked", () => { this.tick(); this.draw(); });
    v.addEventListener("loadedmetadata", () => { this.v.playbackRate = this.speed || 1; this.tick(); this.marks(); this.draw(); });
    v.addEventListener("error", () => { if (this.cur && this.cur.preview) this.wait("This preview can't be played. Try “Look for new clips”."); });
    this.canvas.addEventListener("click", e => this.setSpot(e));
    $("#fbSpotClear").addEventListener("click", () => this.clearMark("spot"));
    $("#fbMomentClear").addEventListener("click", () => this.clearMark("moment"));
    $("#fbMarkMode").addEventListener("click", e => {
      const b = e.target.closest("[data-v]");
      if (b) this.setMode(b.dataset.v);
    });
    $("#fbIn").addEventListener("click", () => this.trim("in"));
    $("#fbOut").addEventListener("click", () => this.trim("out"));
    $("#fbTrimClear").addEventListener("click", () => this.trim("clear"));
    new ResizeObserver(() => this.draw()).observe($("#fbStage"));
    document.addEventListener("keydown", e => this.key(e));
    this.setSpeed(+(localStorage.getItem("fbSpeed") || 1));
  },

  // ---------------------------------------------------------------- loading
  async refresh() {
    try {
      const info = await api("/api/football/info");
      this.player = info.player || this.player;
      $("#fbPlayerName").value = this.player.name || "";
      $("#fbPlayerNum").value = this.player.number || "";
      this.ffmpeg = info.ffmpeg;
      this.films = await api("/api/football/collections");
    } catch (e) {
      this.empty(`Couldn't load the football page: ${esc(e.message)}`);
      return;
    }
    this.renderFilms();
    if (!this.films.length) {
      this.empty(this.ffmpeg
        ? `<h2>Start with a folder of game clips</h2><p class="hint">Point it at a folder with your videos (phone or camera). Every clip gets a quick preview so you can go through the plays one by one.</p><div><button class="btn primary" type="button" data-fb-add>${icon("plus")}Add a folder</button></div>`
        : `<h2>ffmpeg is missing</h2><p class="hint">The football page needs ffmpeg in <code>tools\\ffmpeg\\bin</code> to read videos.</p>`);
      return;
    }
    const want = this.film ? this.film.id : localStorage.getItem("fbFilm");
    await this.openFilm(this.films.some(f => f.id === want) ? want : this.films[0].id);
  },

  empty(html) {
    $("#fbMain").hidden = true;
    $("#fbForget").hidden = true;
    $("#fbRescan").hidden = true;
    const el = $("#fbEmpty");
    el.hidden = false;
    el.innerHTML = html;
    const b = $("[data-fb-add]", el);
    if (b) b.addEventListener("click", () => this.openAdd());
  },

  renderFilms() {
    $("#fbFilm").innerHTML = this.films.map(f => `<option value="${esc(f.id)}">${esc(f.name)} · ${f.clips} clips</option>`).join("")
      || `<option value="">No film yet</option>`;
    $("#fbFilm").disabled = !this.films.length;
    if (this.film) $("#fbFilm").value = this.film.id;
  },

  async openFilm(id, keepCurrent = false) {
    if (!id) return;
    await this.flush();
    let film;
    try { film = await api(`/api/football/collections/${encodeURIComponent(id)}`); }
    catch (e) { this.empty(`Couldn't open this film: ${esc(e.message)}`); return; }
    const curId = keepCurrent && this.cur ? this.cur.id : localStorage.getItem("fbClip:" + id);
    this.film = film;
    localStorage.setItem("fbFilm", id);
    $("#fbFilm").value = id;
    $("#fbEmpty").hidden = true;
    $("#fbMain").hidden = false;
    $("#fbForget").hidden = false;
    $("#fbRescan").hidden = false;
    this.renderList();
    this.showJob(film.job);
    const pick = film.items.find(c => c.id === curId)
      || film.items.find(c => c.preview && !this.reviewed(c)) || film.items[0];
    if (pick) this.select(pick.id, !keepCurrent);
    else { this.cur = null; this.wait("No videos found in this folder yet."); }
    this.watchJob();
  },

  reviewed(c) { return !!(c.review.present || c.review.keep); },

  visible(c) {
    const r = c.review;
    switch (this.filter) {
      case "todo": return !this.reviewed(c);
      case "in": return r.present === "yes";
      case "highlight": return r.keep === "highlight";
      default: return true;
    }
  },

  renderList() {
    const f = this.film;
    if (!f) return;
    $$("#fbFilter [data-v]").forEach(b => b.setAttribute("aria-checked", String(b.dataset.v === this.filter)));
    const items = f.items, done = items.filter(c => this.reviewed(c)).length;
    const reel = items.filter(c => c.review.keep === "highlight"), reelSec = reel.reduce((s, c) => s + this.span(c), 0);
    $("#fbCounts").textContent = `${done} of ${items.length} reviewed · ${reel.length} for the reel (${fbTime(reelSec, false)})`
      + (f.duplicates ? ` · ${f.duplicates} duplicate${f.duplicates > 1 ? "s" : ""} hidden` : "");
    const days = new Map();
    for (const c of items) if (this.visible(c)) (days.get(c.day) || days.set(c.day, []).get(c.day)).push(c);
    let html = "";
    for (const [day, clips] of days) {
      const all = items.filter(c => c.day === day);
      html += `<div class="fb-day"><div class="fb-day-top"><span class="fb-day-date">${esc(fbDay(day))}</span><span class="hint">${all.filter(c => this.reviewed(c)).length}/${all.length}</span></div>`
        + `<input data-day="${esc(day)}" value="${esc(f.games[day] || "")}" placeholder="Name this game, e.g. JV vs …" aria-label="Game name for ${esc(fbDay(day))}"></div>`
        + clips.map(c => this.rowHTML(c)).join("");
    }
    $("#fbClips").innerHTML = html || `<p class="hint fb-none">Nothing here with this filter.</p>`;
  },

  span(c) {
    const r = c.review, a = r.t_in ?? 0, b = r.t_out ?? c.duration;
    return Math.max(0, b - a);
  },

  rowHTML(c) {
    const r = c.review, cls = ["fb-clip"];
    if (this.cur && this.cur.id === c.id) cls.push("cur");
    if (r.keep === "skip") cls.push("skipped");
    const thumb = c.thumb ? `style="background-image:url('/api/football/clips/${c.id}/thumb')"` : "";
    const badges = [
      r.present === "yes" ? `<span class="fb-b in" title="In the play">${esc(this.numberTag())}</span>` : "",
      r.keep === "highlight" ? `<span class="fb-b reel" title="Highlight reel">reel</span>` : "",
      r.keep === "training" ? `<span class="fb-b" title="Training clip">training</span>` : "",
      r.rating ? `<span class="fb-b stars" title="${r.rating} of 5">${"★".repeat(r.rating)}</span>` : "",
    ].join("");
    const title = c.label || r.plays.join(", ") || c.name;
    return `<button type="button" class="${cls.join(" ")}" data-id="${c.id}" title="${esc(c.name)}">`
      + `<span class="fb-thumb" ${thumb}><span>${fbTime(c.duration, false)}</span></span>`
      + `<span class="fb-ctext"><span class="fb-cname">${esc(title)}</span><span class="fb-cmeta">${esc([(c.recorded || "").slice(11, 16), title !== c.name ? c.name : "", c.error ? "problem" : ""].filter(Boolean).join(" · "))}</span></span>`
      + `<span class="fb-badges">${badges}${this.reviewed(c) ? "" : `<span class="fb-dot" title="Not reviewed yet"></span>`}</span></button>`;
  },

  updateRow(c) {
    const el = $(`.fb-clip[data-id="${c.id}"]`);
    if (el) el.outerHTML = this.rowHTML(c);
    const f = this.film, items = f.items, done = items.filter(x => this.reviewed(x)).length;
    const reel = items.filter(x => x.review.keep === "highlight");
    $("#fbCounts").textContent = `${done} of ${items.length} reviewed · ${reel.length} for the reel (${fbTime(reel.reduce((s, x) => s + this.span(x), 0), false)})`
      + (f.duplicates ? ` · ${f.duplicates} duplicate${f.duplicates > 1 ? "s" : ""} hidden` : "");
  },

  numberTag() { return this.player.number ? "#" + this.player.number : "in"; },

  playerLabel() {
    const { name, number } = this.player;
    return name && number ? `${name} (#${number})` : number ? `#${number}` : name || "your player";
  },

  // ---------------------------------------------------------------- one clip
  async select(id, autoplay = true) {
    const c = this.film.items.find(x => x.id === id);
    if (!c) return;
    if (this.cur && this.cur.id === id && this.v.src) {    // same clip (e.g. the list was reloaded): keep playing
      this.cur = c;
      this.updateRow(c);
      this.fillForm();
      return;
    }
    await this.flush();
    const prev = this.cur;
    this.cur = c;
    localStorage.setItem("fbClip:" + this.film.id, id);
    if (prev) { const old = this.film.items.find(x => x.id === prev.id); if (old) this.updateRow(old); }
    this.updateRow(c);
    const row = $(`.fb-clip[data-id="${id}"]`);
    if (row) row.scrollIntoView({ block: "nearest" });
    $("#fbClipName").textContent = `${c.name} · ${c.width || "?"}×${c.height || "?"}${c.fps ? ` · ${Math.round(c.fps)} fps` : ""}`;
    this.fillForm();
    if (c.preview) {
      $("#fbWait").hidden = true;
      this.v.src = `/api/football/clips/${c.id}/video`;
      this.v.load();
      if (c.review.t_in != null) this.v.addEventListener("loadedmetadata", () => (this.v.currentTime = c.review.t_in), { once: true });
      if (autoplay) this.v.play().catch(() => {});
    } else {
      this.v.removeAttribute("src");
      this.v.load();
      this.wait(c.error ? `This video couldn't be read: ${esc(c.error)}` : "Making a preview of this clip… it appears here by itself.");
    }
    this.draw();
  },

  wait(text) {
    const w = $("#fbWait");
    w.hidden = false;
    w.innerHTML = text;
  },

  fillForm() {
    const c = this.cur, r = c.review;
    if (this.modeFor !== c.id) { this.modeFor = c.id; this.setMode(r.spot_t == null ? "spot" : r.moment_t == null ? "moment" : "spot"); }
    $("#fbPresentQ").textContent = `Is ${this.playerLabel()} in this play?`;
    const pick = (id, val) => $$(`${id} [data-v]`).forEach(b => b.setAttribute("aria-checked", String(b.dataset.v === val)));
    pick("#fbPresent", r.present);
    pick("#fbKind", r.kind);
    pick("#fbKeep", r.keep);
    $$("#fbPlays [data-play]").forEach(b => {
      const on = r.plays.includes(b.dataset.play);
      b.setAttribute("aria-pressed", String(on));
      b.classList.toggle("on", on);
    });
    $$("#fbRating [data-n]").forEach(b => {
      b.setAttribute("aria-checked", String(+b.dataset.n === r.rating));
      b.classList.toggle("on", +b.dataset.n <= r.rating);
    });
    if ($("#fbNotes").value !== r.notes) $("#fbNotes").value = r.notes || "";
    $("#fbInT").textContent = r.t_in != null ? fbTime(r.t_in) : "0:00.0";
    $("#fbOutT").textContent = r.t_out != null ? fbTime(r.t_out) : "end";
    $("#fbSpotInfo").textContent = r.spot_t != null ? `Spotlight at ${fbTime(r.spot_t)}` : "Spotlight: not set (pause just before the snap)";
    $("#fbMomentInfo").textContent = r.moment_t != null ? `Key moment at ${fbTime(r.moment_t)}` : "Key moment: not set (the hit, catch or cut)";
    $("#fbSaved").textContent = r.updated_at ? "Saved" : "";
    $("#fbSaved").className = "status-line grow";
    this.marks();
  },

  changed(refill = true) {
    if (refill) this.fillForm();
    this.updateRow(this.cur);
    $("#fbSaved").textContent = "Saving…";
    clearTimeout(this.saveTimer);
    const c = this.cur;
    this.saveTimer = setTimeout(() => this.save(c), refill ? 150 : 600);
  },

  async save(c) {
    this.saveTimer = null;
    const { present, kind, plays, rating, keep, notes, t_in, t_out, spot_t, spot_x, spot_y, moment_t, moment_x, moment_y } = c.review;
    try {
      const r = await api(`/api/football/clips/${c.id}/review`, { method: "PUT", body: { present, kind, plays, rating, keep, notes, t_in, t_out, spot_t, spot_x, spot_y, moment_t, moment_x, moment_y } });
      c.review.updated_at = r.updated_at;
      if (this.cur === c) { $("#fbSaved").textContent = "Saved"; $("#fbSaved").className = "status-line grow good"; }
    } catch (e) {
      if (this.cur === c) { $("#fbSaved").textContent = `Not saved: ${e.message}`; $("#fbSaved").className = "status-line grow bad"; }
    }
  },

  async flush() {
    if (this.saveTimer && this.cur) { clearTimeout(this.saveTimer); await this.save(this.cur); }
  },

  rate(n) {
    if (!this.cur) return;
    this.cur.review.rating = this.cur.review.rating === n ? 0 : n;
    this.changed();
  },

  move(d) {
    if (!this.film || !this.cur) return;
    const list = this.film.items.filter(c => this.visible(c) || c.id === this.cur.id);
    const i = list.findIndex(c => c.id === this.cur.id);
    const next = list[i + d];
    if (next) this.select(next.id);
  },

  // ---------------------------------------------------------------- player
  togglePlay() {
    if (!this.v.src) return;
    if (this.v.paused) {
      const r = this.cur && this.cur.review;
      if (r && r.t_out != null && this.v.currentTime >= r.t_out - 0.05) this.v.currentTime = r.t_in ?? 0;
      this.v.play().catch(() => {});
    } else this.v.pause();
  },

  playIcon() { $("#fbPlay").innerHTML = icon(this.v.paused ? "play" : "pause"); },

  step(frames) {
    if (!this.v.src) return;
    this.v.pause();
    const fps = (this.cur && this.cur.fps) || 30;
    this.v.currentTime = Math.max(0, Math.min(this.v.duration || 0, this.v.currentTime + frames / fps));
  },

  setSpeed(s) {
    this.speed = [0.25, 0.5, 1].includes(s) ? s : 1;
    localStorage.setItem("fbSpeed", this.speed);
    this.v.playbackRate = this.v.defaultPlaybackRate = this.speed;
    $$("#fbSpeed [data-v]").forEach(b => b.setAttribute("aria-checked", String(+b.dataset.v === this.speed)));
  },

  tick() {
    const v = this.v, d = v.duration || 0;
    $("#fbTime").textContent = `${fbTime(v.currentTime)} / ${fbTime(d)}`;
    if (d && document.activeElement !== $("#fbSeek")) $("#fbSeek").value = Math.round(v.currentTime / d * 1000);
    const r = this.cur && this.cur.review;   // stop at the trim end while playing
    if (r && r.t_out != null && !v.paused && v.currentTime >= r.t_out) { v.pause(); v.currentTime = r.t_out; }
  },

  loop() {
    cancelAnimationFrame(this.raf);
    const frame = () => {
      this.draw();
      this.tick();
      if (!this.v.paused) this.raf = requestAnimationFrame(frame);
    };
    this.raf = requestAnimationFrame(frame);
  },

  marks() {
    const c = this.cur, d = (c && c.duration) || this.v.duration || 0, el = $("#fbMarks");
    if (!c || !d) { el.innerHTML = ""; return; }
    const r = c.review, pct = t => `${Math.max(0, Math.min(100, t / d * 100))}%`;
    const a = r.t_in ?? 0, b = r.t_out ?? d;
    el.innerHTML = (r.t_in != null || r.t_out != null ? `<span class="fb-trim" style="left:${pct(a)};width:calc(${pct(b)} - ${pct(a)})"></span>` : "")
      + (r.spot_t != null ? `<span class="fb-spotmark" style="left:${pct(r.spot_t)}" title="Spotlight"></span>` : "")
      + (r.moment_t != null ? `<span class="fb-momentmark" style="left:${pct(r.moment_t)}" title="Key moment"></span>` : "");
  },

  trim(which) {
    if (!this.cur) return;
    const r = this.cur.review, t = Math.round(this.v.currentTime * 100) / 100;
    if (which === "in") { r.t_in = t; if (r.t_out != null && r.t_out <= t) r.t_out = null; }
    else if (which === "out") { r.t_out = t; if (r.t_in != null && r.t_in >= t) r.t_in = null; }
    else { r.t_in = null; r.t_out = null; }
    this.changed();
  },

  // where the picture sits inside the <video> box (object-fit: contain)
  box() {
    const v = this.v, W = v.clientWidth, H = v.clientHeight, vw = v.videoWidth || 16, vh = v.videoHeight || 9;
    const s = Math.min(W / vw, H / vh), w = vw * s, h = vh * s;
    return { x: (W - w) / 2, y: (H - h) / 2, w, h, W, H };
  },

  // what a click on the video marks: the spotlight (at the snap) or the key moment (zoomed slow-motion replay)
  setMode(m) {
    this.mode = m === "moment" ? "moment" : "spot";
    $$("#fbMarkMode [data-v]").forEach(b => b.setAttribute("aria-checked", String(b.dataset.v === this.mode)));
  },

  setSpot(e) {
    if (!this.cur || !this.v.src || !this.v.videoWidth) return;
    this.v.pause();
    const rect = this.canvas.getBoundingClientRect(), b = this.box();
    const x = (e.clientX - rect.left - b.x) / b.w, y = (e.clientY - rect.top - b.y) / b.h;
    if (x < 0 || x > 1 || y < 0 || y > 1) return;
    const k = this.mode === "moment" ? "moment" : "spot";
    Object.assign(this.cur.review, { [k + "_t"]: Math.round(this.v.currentTime * 100) / 100, [k + "_x"]: +x.toFixed(4), [k + "_y"]: +y.toFixed(4) });
    if (k === "spot" && this.cur.review.moment_t == null) this.setMode("moment");   // next click: the key moment
    this.changed();
    this.draw();
  },

  clearMark(k) {
    if (!this.cur) return;
    Object.assign(this.cur.review, { [k + "_t"]: null, [k + "_x"]: null, [k + "_y"]: null });
    this.setMode(k);
    this.changed();
    this.draw();
  },

  draw() {
    const cv = this.canvas, dpr = window.devicePixelRatio || 1, b = this.box();
    if (cv.width !== Math.round(b.W * dpr) || cv.height !== Math.round(b.H * dpr)) {
      cv.width = Math.round(b.W * dpr);
      cv.height = Math.round(b.H * dpr);
    }
    const g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, b.W, b.H);
    const r = this.cur && this.cur.review;
    if (!r || !this.v.videoWidth) return;
    for (const k of ["spot", "moment"]) {
      const t = r[k + "_t"];
      if (t == null) continue;
      const dt = Math.abs(this.v.currentTime - t);
      const alpha = this.v.paused ? (dt < 0.6 ? 1 : 0.3) : Math.max(0, 1 - dt / 0.9);
      if (alpha <= 0) continue;
      const x = b.x + r[k + "_x"] * b.w, y = b.y + r[k + "_y"] * b.h, rad = Math.max(18, b.h * 0.075);
      const col = k === "spot" ? "#ffd23f" : "#2fd3a6";
      g.globalAlpha = alpha;
      g.lineWidth = 3;
      g.strokeStyle = col;
      g.fillStyle = col;
      g.shadowColor = "rgba(0,0,0,.65)";
      g.shadowBlur = 6;
      g.setLineDash(k === "spot" ? [] : [7, 5]);
      g.beginPath(); g.arc(x, y, rad, 0, Math.PI * 2); g.stroke();
      g.setLineDash([]);
      g.font = "600 13px Inter, sans-serif";
      g.textAlign = "center";
      if (k === "spot") {
        g.beginPath(); g.moveTo(x, y - rad - 22); g.lineTo(x, y - rad - 6); g.stroke();
        g.beginPath(); g.moveTo(x - 6, y - rad - 12); g.lineTo(x, y - rad - 5); g.lineTo(x + 6, y - rad - 12); g.stroke();
        g.fillText(this.player.number ? "#" + this.player.number : "", x, y - rad - 27);
      } else {
        g.fillText("KEY MOMENT", x, y + rad + 17);
      }
      g.shadowBlur = 0;
    }
    g.globalAlpha = 1;
  },

  key(e) {
    if (state.view !== "football" || !this.cur || e.ctrlKey || e.metaKey || e.altKey) return;
    if (document.querySelector("dialog[open]")) return;
    const t = e.target;
    if (t.closest && t.closest("input, textarea, select, [contenteditable]")) return;
    const k = e.key.toLowerCase(), r = this.cur.review;
    const set = (field, val) => { r[field] = r[field] === val ? "" : val; this.changed(); };
    let done = true;
    if (k === " ") this.togglePlay();
    else if (k === "arrowleft") e.shiftKey ? (this.v.currentTime = Math.max(0, this.v.currentTime - 1)) : this.step(-1);
    else if (k === "arrowright") e.shiftKey ? (this.v.currentTime = Math.min(this.v.duration || 0, this.v.currentTime + 1)) : this.step(1);
    else if (k === "arrowup") this.move(-1);
    else if (k === "arrowdown") this.move(1);
    else if (k === "i") this.trim("in");
    else if (k === "o") this.trim("out");
    else if (k >= "1" && k <= "5") this.rate(+k);
    else if (k === "0") { r.rating = 0; this.changed(); }
    else if (k === "h") set("keep", "highlight");
    else if (k === "t") set("keep", "training");
    else if (k === "x") set("keep", "skip");
    else if (k === "y") set("present", "yes");
    else if (k === "n") set("present", "no");
    else if (k === "u") set("present", "unsure");
    else if (k === "s") this.setMode("spot");
    else if (k === "m") this.setMode("moment");
    else done = false;
    if (done) e.preventDefault();
  },

  // ---------------------------------------------------------------- films, games, player
  openAdd() {
    $("#fbAddStatus").textContent = "";
    $("#fbAddDialog").showModal();
    $("#fbAddFolder").focus();
  },

  async addFilm() {
    const folder = $("#fbAddFolder").value.trim(), name = $("#fbAddName").value.trim();
    if (!folder) return;
    $("#fbAddStatus").textContent = "Adding…";
    $("#fbAddStatus").className = "status-line grow";
    try {
      const film = await api("/api/football/collections", { method: "POST", body: { folder, name } });
      $("#fbAddDialog").close();
      $("#fbAddFolder").value = "";
      $("#fbAddName").value = "";
      this.film = null;
      localStorage.setItem("fbFilm", film.id);
      await this.refresh();
    } catch (e) {
      $("#fbAddStatus").textContent = e.message;
      $("#fbAddStatus").className = "status-line grow bad";
    }
  },

  async rescan() {
    if (!this.film) return;
    try { this.showJob(await api(`/api/football/collections/${this.film.id}/rescan`, { method: "POST" })); this.watchJob(true); }
    catch (e) { $("#fbJob").textContent = e.message; }
  },

  async forget() {
    if (!this.film) return;
    if (!confirm(`Forget “${this.film.name}”?\n\nThis removes your notes and the previews for this film. The video files in\n${this.film.folder}\nare not touched.`)) return;
    try {
      await api(`/api/football/collections/${this.film.id}`, { method: "DELETE" });
      this.film = null;
      this.cur = null;
      this.v.removeAttribute("src");
      this.v.load();
      await this.refresh();
    } catch (e) { $("#fbJob").textContent = e.message; }
  },

  async saveGame(day, title) {
    try {
      await api(`/api/football/collections/${this.film.id}/games/${day}`, { method: "PUT", body: { title } });
      this.film.games[day] = title;
    } catch (e) { $("#fbJob").textContent = `Game name not saved: ${e.message}`; }
  },

  async savePlayer() {
    const seq = (this.playerSeq = (this.playerSeq || 0) + 1);
    try {
      const p = await api("/api/football/player", { method: "PUT", body: { name: $("#fbPlayerName").value, number: $("#fbPlayerNum").value } });
      if (seq !== this.playerSeq) return;          // a newer save is on its way
      this.player = p;
      // show the cleaned number ("#7" -> "7"), but never overwrite a field that is being typed in
      if (document.activeElement !== $("#fbPlayerNum") && $("#fbPlayerNum").value !== p.number) $("#fbPlayerNum").value = p.number;
      if (this.cur) this.fillForm();
      this.renderList();
      this.draw();
    } catch (e) { $("#fbJob").textContent = `Player not saved: ${e.message}`; }
  },

  showJob(job) {
    const el = $("#fbJob");
    if (!job) { el.textContent = ""; return; }
    if (job.stage === "queued") el.textContent = "Getting ready…";
    else if (job.stage === "index") el.textContent = `Reading the folder… ${job.done}/${job.total || "?"}`;
    else if (job.stage === "previews") el.textContent = `Making previews ${job.done}/${job.total}. You can start reviewing the ready ones.`;
    else if (job.stage === "error") el.textContent = `Problem: ${job.error}`;
    else el.textContent = "";
  },

  watchJob(force = false) {
    clearTimeout(this.pollTimer);
    const active = this.film && this.film.job && FB_ACTIVE.includes(this.film.job.stage);
    if (!active && !force) return;
    let lastPreviews = this.film.previews;
    const poll = async () => {
      if (!this.film || state.view !== "football") return;
      let films;
      try { films = await api("/api/football/collections"); } catch { this.pollTimer = setTimeout(poll, 4000); return; }
      const f = films.find(x => x.id === this.film.id);
      if (!f) return;
      this.films = films;
      this.showJob(f.job);
      const running = f.job && FB_ACTIVE.includes(f.job.stage);
      if (f.previews !== lastPreviews || !running) {
        lastPreviews = f.previews;
        const scroll = $("#fbClips").scrollTop;
        await this.openFilm(this.film.id, true);
        $("#fbClips").scrollTop = scroll;
        this.renderFilms();
        if (this.cur && this.cur.preview && !this.v.src) { const id = this.cur.id; this.cur = null; this.select(id, false); }
      }
      if (running) this.pollTimer = setTimeout(poll, 2500);
      else this.showJob(f.job);
    };
    this.pollTimer = setTimeout(poll, 1500);
  },
};

window.FootballUI = FootballUI;
if (state.view === "football") FootballUI.onShow("football");
