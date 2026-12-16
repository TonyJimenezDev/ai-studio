"use strict";
// Video page: describe a short clip (optionally starting from a picture) and Wan 2.2 makes it on this computer
// (server side: app/videos.py, the same private engine as the Images page).
// Uses $, $$, api, ndjson, esc, icon, state, setStatus, showView from app.js.

const VID_CHIPS = [
  ["Tracking shot", "the camera slowly tracks beside the subject"],
  ["Static camera", "static camera, no camera movement"],
  ["Push in", "the camera slowly pushes in toward the subject"],
  ["Orbit", "the camera slowly orbits around the subject"],
  ["Slow motion", "slow motion"],
  ["Cinematic", "cinematic lighting, shallow depth of field"],
  ["Realistic", "realistic footage, natural light"],
  ["Anime", "anime style animation"],
];
// measured on a 12 GB card (RTX 3080 Ti), 2026-12-16: Draft 2 s 54 s (80 s with the engine starting), Full 2 s 121 s,
// Full 5 s 581 s; Draft 5 s estimated from those (frames x pixels)
const VID_TIMES = { "draft-short": "about 1 minute", "draft-normal": "about 3 minutes",
  "full-short": "about 2 minutes", "full-normal": "about 10 minutes" };

const VideoUI = {
  ready: false,
  info: null,
  ctrl: null,          // AbortController of the running job
  gallery: [],
  current: null,       // video shown in the viewer
  start: null,         // starting picture: {picture: name, url} or {data: dataURL, url}
  opts: { shape: "landscape", quality: "draft", length: "short" },

  onShow(view) {
    if (view !== "videos") return;
    if (!this.ready) this.init();
    this.refreshInfo();
    this.loadGallery();
  },

  init() {
    this.ready = true;
    try { Object.assign(this.opts, JSON.parse(localStorage.getItem("vidOpts") || "{}")); } catch { /* defaults */ }
    $("#vidChips").innerHTML = VID_CHIPS.map(([label, text]) =>
      `<button type="button" data-add="${esc(text)}" title="${esc(text)}">${esc(label)}</button>`).join("");
    $("#vidChips").addEventListener("click", e => {
      const b = e.target.closest("[data-add]");
      if (b) this.addToPrompt(b.dataset.add);
    });
    $("#vidGo").addEventListener("click", () => (this.ctrl ? this.stop() : this.make()));
    $("#vidImprove").addEventListener("click", () => this.improve());
    $("#vidEngineStop").addEventListener("click", () => this.stopEngine());
    $("#vidPrompt").addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!this.ctrl) this.make(); }
    });
    $("#vidGallery").addEventListener("click", e => {
      const t = e.target.closest("[data-name]");
      if (t) this.open(t.dataset.name);
    });
    // starting picture
    $("#vidPickPicture").addEventListener("click", () => this.openPicker());
    $("#vidPickerGrid").addEventListener("click", e => {
      const t = e.target.closest("[data-name]");
      if (!t) return;
      this.setStart({ picture: t.dataset.name, url: t.dataset.url });
      $("#vidPicker").close();
    });
    $("#vidUploadBtn").addEventListener("click", () => $("#vidUpload").click());
    $("#vidUpload").addEventListener("change", e => this.upload(e.target.files[0]));
    $("#vidStartClear").addEventListener("click", () => this.setStart(null));
    // viewer
    $("#vvMore").addEventListener("click", () => this.reuse(false, true));
    $("#vvReuse").addEventListener("click", () => this.reuse(true, false));
    $("#vvCopy").addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(this.current.prompt || ""); $("#vvCopy").lastChild.textContent = "Copied"; }
      catch { /* clipboard blocked */ }
      setTimeout(() => ($("#vvCopy").lastChild.textContent = "Copy description"), 1500);
    });
    $("#vvDelete").addEventListener("click", () => this.remove(this.current));
    $("#vidViewer").addEventListener("close", () => $("#vvVideo").pause());
  },

  // ---------- options
  seg(el, items, key) {
    el.className = "seg " + (["", "", "two", "three", "four"][items.length] || "");
    el.innerHTML = items.map(([k, label, title]) =>
      `<button type="button" role="radio" data-k="${k}" title="${esc(title || "")}">${esc(label)}</button>`).join("");
    const mark = () => $$("button", el).forEach(b => b.setAttribute("aria-checked", String(b.dataset.k === String(this.opts[key]))));
    el.onclick = e => {
      const b = e.target.closest("button[data-k]");
      if (!b) return;
      this.opts[key] = b.dataset.k;
      localStorage.setItem("vidOpts", JSON.stringify(this.opts));
      mark();
      this.showTime();
    };
    mark();
  },

  showTime() {
    const t = VID_TIMES[`${this.opts.quality}-${this.opts.length}`];
    $("#vidTime").textContent = t ? `Takes ${t}. The graphics card is fully busy meanwhile.` : "";
  },

  async refreshInfo() {
    try {
      const i = this.info = await api("/api/videos/info");
      this.seg($("#vidShape"), i.shapes.map(s => [s.key, s.label, ""]), "shape");
      this.seg($("#vidQuality"), i.qualities.map(q => [q.key, q.label, `${q.width} × ${q.height}`]), "quality");
      this.seg($("#vidLength"), i.lengths.map(l => [l.key, l.label, `${l.frames} frames`]), "length");
      this.showTime();
      $("#vidLicence").textContent = i.licence;
      $("#vidGo").disabled = !i.available && !this.ctrl;
      if (!i.available) this.status(i.reason, "bad");
      this.showEngine(i);
    } catch (err) { this.status(err.message, "bad"); }
  },

  showEngine(i) {
    $("#vidEngine").textContent = i.engine_running
      ? `The engine is on. It closes after ${i.idle_minutes} minutes without use.`
      : "The engine is off. It starts by itself when you make a video.";
    $("#vidEngineStop").hidden = !i.engine_running || !!this.ctrl;
  },

  async stopEngine() {
    try {
      await api("/api/images/engine/stop", { method: "POST" });
      this.status("Engine closed.", "good");
    } catch (err) { this.status(err.message, "bad"); }
    this.refreshInfo();
  },

  status(text, kind = "") {
    const el = $("#vidStatus");
    el.textContent = text || "";
    el.className = "status-line" + (kind ? " " + kind : "");
  },

  addToPrompt(text) {
    const box = $("#vidPrompt");
    const cur = box.value.trim().replace(/[,.]\s*$/, "");
    if (cur.toLowerCase().includes(text.toLowerCase())) return;
    box.value = cur ? `${cur}, ${text}` : text;
    box.focus();
  },

  // ---------- starting picture
  setStart(s) {
    this.start = s;
    const pv = $("#vidStartPreview");
    pv.hidden = !s;
    $("#vidStartClear").hidden = !s;
    if (s) $("img", pv).src = s.url;
    $("#vidUpload").value = "";
  },

  startFromPicture(it) {          // from the Images page viewer
    showView("videos");
    this.setStart({ picture: it.name, url: it.url });
    if (!$("#vidPrompt").value.trim() && it.prompt) $("#vidPrompt").value = it.prompt;
    $("#vidPrompt").focus();
    this.status("The video will start from this picture. Describe what should move, then press Make video.");
  },

  async openPicker() {
    const grid = $("#vidPickerGrid");
    grid.innerHTML = `<div class="hint">Loading…</div>`;
    $("#vidPicker").showModal();
    try {
      const pics = await api("/api/images");
      grid.innerHTML = pics.length ? "" : `<div class="hint">No pictures yet. Make some on the Images page, or upload one.</div>`;
      for (const p of pics) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "img-tile";
        b.dataset.name = p.name;
        b.dataset.url = p.url;
        b.title = p.prompt || p.name;
        b.innerHTML = `<img src="${p.url}" alt="" loading="lazy">`;
        grid.appendChild(b);
      }
    } catch (err) { grid.innerHTML = `<div class="hint">${esc(err.message)}</div>`; }
  },

  upload(file) {
    if (!file) return;
    if (file.size > 25 * 1024 * 1024) { this.status("That picture is too big (25 MB at most).", "bad"); return; }
    const r = new FileReader();
    r.onload = () => this.setStart({ data: r.result, url: r.result });
    r.onerror = () => this.status("Couldn't read that file.", "bad");
    r.readAsDataURL(file);
  },

  // ---------- improve the description with the chat model
  async improve() {
    const text = $("#vidPrompt").value.trim();
    if (!text) { this.status("Write a few words first, then improve them.", "bad"); return; }
    const b = $("#vidImprove");
    b.disabled = true;
    $("#vidImproveInfo").textContent = "Writing a detailed description… (the chat model loads first, ~10–20 s)";
    try {
      const r = await api("/api/videos/improve", { method: "POST", body: { text } });
      $("#vidPrompt").dataset.before = text;
      $("#vidPrompt").value = r.prompt;
      $("#vidImproveInfo").innerHTML = `Done. Edit it as you like, or <a href="#" id="vidUndo">go back to yours</a>.`;
      $("#vidUndo").onclick = e => {
        e.preventDefault();
        $("#vidPrompt").value = $("#vidPrompt").dataset.before || "";
        $("#vidImproveInfo").textContent = "Back to your own description.";
      };
    } catch (err) {
      $("#vidImproveInfo").textContent = err.message;
    } finally { b.disabled = false; }
  },

  // ---------- make a video
  async make() {
    const prompt = $("#vidPrompt").value.trim();
    if (!prompt) { this.status("Describe the video first.", "bad"); $("#vidPrompt").focus(); return; }
    const seedText = $("#vidSeed").value.trim();
    if (seedText && !/^\d{1,15}$/.test(seedText)) { this.status("The seed must be a whole number (or empty for random).", "bad"); return; }
    const body = {
      prompt, negative: $("#vidNegative").value.trim(), shape: this.opts.shape, quality: this.opts.quality,
      length: this.opts.length, seed: seedText ? +seedText : null,
      start_picture: this.start && this.start.picture ? this.start.picture : null,
      start_data: this.start && this.start.data ? this.start.data : null,
    };
    this.ctrl = new AbortController();
    const go = $("#vidGo");
    go.innerHTML = `${icon("stop")}Stop`;
    go.classList.remove("primary");
    $("#vidEngineStop").hidden = true;
    const prog = $("#vidProg"), bar = $("div", prog);
    prog.hidden = false; bar.style.width = "2%";
    const t0 = Date.now();
    let stage = "Starting…", made = null, failed = null;
    const ph = this.addPlaceholder();
    const fmt = s => (s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`);
    const tick = setInterval(() => this.status(`${stage} · ${fmt(Math.round((Date.now() - t0) / 1000))}`, "busy"), 1000);
    this.status(stage, "busy");
    try {
      await ndjson("/api/videos/generate", body, ev => {
        if (ev.type === "stage") stage = ev.text;
        else if (ev.type === "progress") {
          stage = ev.value >= ev.max ? "Finishing: turning it into video frames…" : `Making the video · step ${ev.value} of ${ev.max}`;
          bar.style.width = `${Math.max(2, (ev.value / Math.max(1, ev.max)) * 95)}%`;
        } else if (ev.type === "video") {
          made = ev.item;
          this.gallery.unshift(ev.item);
          ph.replaceWith(this.tile(ev.item));
          this.updateCount();
        } else if (ev.type === "error") failed = ev.message;
      }, this.ctrl.signal);
    } catch (err) {
      if (err.name !== "AbortError") failed = err.message;
    } finally {
      clearInterval(tick);
      if (ph.isConnected) ph.remove();
      const secs = Math.round((Date.now() - t0) / 1000);
      if (failed) this.status(failed, "bad");
      else if (this.ctrl && this.ctrl.signal.aborted) this.status("Stopped.");
      else if (made) this.status(`Done in ${fmt(secs)}. Click it to watch.`, "good");
      else this.status("Stopped.");
      this.ctrl = null;
      go.innerHTML = `${icon("film")}Make video`;
      go.classList.add("primary");
      prog.hidden = true;
      this.refreshInfo();
    }
  },

  stop() {
    if (this.ctrl) this.ctrl.abort();
  },

  // ---------- gallery
  async loadGallery() {
    try {
      this.gallery = await api("/api/videos");
      const box = $("#vidGallery");
      const pending = $$(".img-tile.pending", box);
      box.innerHTML = "";
      pending.forEach(p => box.appendChild(p));
      if (!this.gallery.length && !pending.length) box.innerHTML = `<div class="hint">No videos yet. Describe one above.</div>`;
      for (const it of this.gallery) box.appendChild(this.tile(it));
      this.updateCount();
    } catch (err) { this.status(err.message, "bad"); }
  },

  updateCount() {
    const n = this.gallery.length;
    $("#vidCountInfo").textContent = n ? `${n} video${n === 1 ? "" : "s"}` : "";
    const empty = $("#vidGallery > .hint");
    if (empty && n) empty.remove();
  },

  tile(it) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "img-tile vid-tile";
    b.dataset.name = it.name;
    b.title = it.prompt || it.name;
    b.innerHTML = `<video src="${it.url}#t=0.1" muted preload="metadata"></video><span class="vid-badge">${icon("play")}</span>`;
    return b;
  },

  addPlaceholder() {
    const d = document.createElement("div");
    d.className = "img-tile pending";
    d.innerHTML = `<span>${icon("film")}making…</span>`;
    const empty = $("#vidGallery > .hint");
    if (empty) empty.remove();
    $("#vidGallery").prepend(d);
    return d;
  },

  // ---------- viewer
  async open(name) {
    let it = this.gallery.find(g => g.name === name);
    if (!it) {
      try { this.gallery = await api("/api/videos"); } catch { /* offline */ }
      it = this.gallery.find(g => g.name === name);
    }
    if (!it) return;
    this.current = it;
    const v = $("#vvVideo");
    v.src = it.url;
    $("#vvDownload").href = it.url;
    $("#vvDownload").setAttribute("download", it.name);
    $("#vvPrompt").textContent = it.prompt || "(no description saved)";
    $("#vvStart").hidden = !it.start_url;
    if (it.start_url) $("#vvStart img").src = it.start_url;
    const q = (this.info && this.info.qualities.find(x => x.key === it.quality)) || null;
    const bits = [];
    if (it.width) bits.push(`${it.width} × ${it.height}`);
    if (it.frames) bits.push(`${(it.frames / (it.fps || 24)).toFixed(1)} s`);
    if (it.quality) bits.push(q ? q.label : it.quality);
    if (it.seed != null) bits.push(`seed ${it.seed}`);
    if (it.seconds) bits.push(`made in ${Math.round(it.seconds)} s`);
    bits.push(new Date(it.created * 1000).toLocaleString());
    if (it.negative) bits.push(`left out: ${it.negative}`);
    $("#vvMeta").textContent = bits.join(" · ");
    $("#vidViewer").showModal();
    v.play().catch(() => { /* autoplay blocked: the controls are there */ });
  },

  async reuse(keepSeed, start) {
    const it = this.current;
    if (!it) return;
    $("#vidViewer").close();
    if (state.view !== "videos") showView("videos");
    $("#vidPrompt").value = it.prompt || "";
    $("#vidNegative").value = it.negative || "";
    $("#vidSeed").value = keepSeed && it.seed != null ? it.seed : "";
    for (const k of ["shape", "quality", "length"]) if (it[k]) this.opts[k] = it[k];
    localStorage.setItem("vidOpts", JSON.stringify(this.opts));
    this.setStart(null);
    if (it.start_url) {          // the saved starting picture goes back in (sent again like an upload)
      try {
        const blob = await (await fetch(it.start_url)).blob();
        const data = await new Promise((ok, bad) => {
          const fr = new FileReader();
          fr.onload = () => ok(fr.result);
          fr.onerror = bad;
          fr.readAsDataURL(blob);
        });
        this.setStart({ data, url: data });
      } catch { this.status("The starting picture of that video couldn't be loaded.", "bad"); }
    }
    this.refreshInfo();
    if (keepSeed) $('[data-view="videos"] details.img-more').open = true;
    $("#vidPrompt").scrollIntoView({ behavior: "smooth", block: "center" });
    if (start && !this.ctrl) this.make();
  },

  async remove(it) {
    if (!it || !confirm("Delete this video (and its description and starting picture)? This can't be undone.")) return;
    try {
      await api(`/api/videos/file/${encodeURIComponent(it.name)}`, { method: "DELETE" });
      $("#vidViewer").close();
      this.gallery = this.gallery.filter(g => g.name !== it.name);
      const t = $(`#vidGallery [data-name="${CSS.escape(it.name)}"]`);
      if (t) t.remove();
      this.updateCount();
    } catch (err) { alert(err.message); }
  },
};
window.VideoUI = VideoUI;
// the page may already be open (reload on #videos): app.js ran showView before this file loaded
if (state.view === "videos") VideoUI.onShow("videos");
