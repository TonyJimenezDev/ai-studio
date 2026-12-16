"use strict";
// Images page: describe a picture and MOSS-Image paints it on this computer (server side: app/images.py).
// Uses $, $$, api, ndjson, esc, icon, state, setStatus, showView from app.js.

const IMG_CHIPS = [
  ["Full body", "full body shot, standing, the whole figure visible from head to toe"],
  ["Character sheet", "character reference sheet showing the same character from the front, the side and the back, neutral standing pose, plain light grey background"],
  ["Face close-up", "close-up portrait of the face, looking at the camera, soft even lighting"],
  ["Outfit details", "detailed view of the clothing, fabrics and materials, even studio lighting"],
  ["Plain background", "plain light grey studio background"],
  ["Photo", "realistic photograph, natural light, 50mm lens"],
  ["Concept art", "digital painting, concept art"],
  ["Anime", "anime style illustration"],
];

const ImageUI = {
  ready: false,
  info: null,
  ctrl: null,          // AbortController of the running job
  gallery: [],
  current: null,       // picture shown in the viewer
  opts: { size: "square", quality: "normal", count: 1 },

  onShow(view) {
    if (view !== "images") return;
    if (!this.ready) this.init();
    this.refreshInfo();
    this.loadGallery();
  },

  init() {
    this.ready = true;
    try { Object.assign(this.opts, JSON.parse(localStorage.getItem("imgOpts") || "{}")); } catch { /* defaults */ }
    $("#imgChips").innerHTML = IMG_CHIPS.map(([label, text]) =>
      `<button type="button" data-add="${esc(text)}" title="${esc(text)}">${esc(label)}</button>`).join("");
    $("#imgChips").addEventListener("click", e => {
      const b = e.target.closest("[data-add]");
      if (b) this.addToPrompt(b.dataset.add);
    });
    $("#imgGuide").addEventListener("input", () => ($("#imgGuideOut").textContent = $("#imgGuide").value));
    $("#imgGuideOut").textContent = $("#imgGuide").value;
    $("#imgGo").addEventListener("click", () => (this.ctrl ? this.stop() : this.make()));
    $("#imgImprove").addEventListener("click", () => this.improve());
    $("#imgEngineStop").addEventListener("click", () => this.stopEngine());
    $("#imgPrompt").addEventListener("keydown", e => {
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); if (!this.ctrl) this.make(); }
    });
    $("#imgGallery").addEventListener("click", e => {
      const t = e.target.closest("[data-name]");
      if (t) this.open(t.dataset.name);
    });
    // pictures in chat messages open in the viewer (fall back to a new tab if the picture is gone)
    document.addEventListener("click", e => {
      const a = e.target.closest(".gen-pic");
      if (!a) return;
      e.preventDefault();
      this.open(a.getAttribute("href").split("/").pop(), a.getAttribute("href"));
    });
    $("#ivMore").addEventListener("click", () => this.reuse(false, true));
    $("#ivReuse").addEventListener("click", () => this.reuse(true, false));
    $("#ivCopy").addEventListener("click", async () => {
      try { await navigator.clipboard.writeText(this.current.prompt || ""); $("#ivCopy").lastChild.textContent = "Copied"; }
      catch { /* clipboard blocked */ }
      setTimeout(() => ($("#ivCopy").lastChild.textContent = "Copy description"), 1500);
    });
    $("#ivDelete").addEventListener("click", () => this.remove(this.current));
    $("#ivVideo").addEventListener("click", () => {
      const it = this.current;
      $("#imgViewer").close();
      if (it && window.VideoUI) VideoUI.startFromPicture(it);
    });
  },

  // ---------- options
  seg(el, items, key) {
    el.innerHTML = items.map(([k, label, title]) =>
      `<button type="button" role="radio" data-k="${k}" title="${esc(title || "")}">${esc(label)}</button>`).join("");
    const mark = () => $$("button", el).forEach(b => b.setAttribute("aria-checked", String(b.dataset.k === String(this.opts[key]))));
    el.onclick = e => {
      const b = e.target.closest("button[data-k]");
      if (!b) return;
      this.opts[key] = key === "count" ? +b.dataset.k : b.dataset.k;
      localStorage.setItem("imgOpts", JSON.stringify(this.opts));
      mark();
    };
    mark();
  },

  async refreshInfo() {
    try {
      const i = this.info = await api("/api/images/info");
      this.seg($("#imgSize"), i.sizes.map(s => [s.key, s.label, `${s.width} × ${s.height}`]), "size");
      this.seg($("#imgQuality"), i.qualities.map(q => [q.key, q.label, `${q.steps} steps`]), "quality");
      this.seg($("#imgCount"), [1, 2, 3, 4].map(n => [n, String(n), `${n} picture${n > 1 ? "s" : ""}`]), "count");
      $("#imgLicence").textContent = i.licence;
      $("#imgGo").disabled = !i.available && !this.ctrl;
      if (!i.available) this.status(i.reason, "bad");
      this.showEngine(i);
    } catch (err) { this.status(err.message, "bad"); }
  },

  showEngine(i) {
    $("#imgEngine").textContent = i.engine_running
      ? `Picture engine is on. It closes after ${i.idle_minutes} minutes without use.`
      : "Picture engine is off. It starts by itself when you make a picture.";
    $("#imgEngineStop").hidden = !i.engine_running || !!this.ctrl;
  },

  async stopEngine() {
    try {
      await api("/api/images/engine/stop", { method: "POST" });
      this.status("Picture engine closed.", "good");
    } catch (err) { this.status(err.message, "bad"); }
    this.refreshInfo();
  },

  status(text, kind = "") {
    const el = $("#imgStatus");
    el.textContent = text || "";
    el.className = "status-line" + (kind ? " " + kind : "");
  },

  addToPrompt(text) {
    const box = $("#imgPrompt");
    const cur = box.value.trim().replace(/[,.]\s*$/, "");
    if (cur.toLowerCase().includes(text.toLowerCase())) return;
    box.value = cur ? `${cur}, ${text}` : text;
    box.focus();
  },

  // ---------- improve the description with the chat model
  async improve() {
    const text = $("#imgPrompt").value.trim();
    if (!text) { this.status("Write a few words first, then improve them.", "bad"); return; }
    const b = $("#imgImprove");
    b.disabled = true;
    $("#imgImproveInfo").textContent = "Writing a detailed description… (the chat model loads first, ~10–20 s)";
    try {
      const r = await api("/api/images/improve", { method: "POST", body: { text } });
      $("#imgPrompt").dataset.before = text;
      $("#imgPrompt").value = r.prompt;
      $("#imgImproveInfo").innerHTML = `Done. Edit it as you like, or <a href="#" id="imgUndo">go back to yours</a>.`;
      $("#imgUndo").onclick = e => {
        e.preventDefault();
        $("#imgPrompt").value = $("#imgPrompt").dataset.before || "";
        $("#imgImproveInfo").textContent = "Back to your own description.";
      };
    } catch (err) {
      $("#imgImproveInfo").textContent = err.message;
    } finally { b.disabled = false; }
  },

  // ---------- make pictures
  async make() {
    const prompt = $("#imgPrompt").value.trim();
    if (!prompt) { this.status("Describe the picture first.", "bad"); $("#imgPrompt").focus(); return; }
    const seedText = $("#imgSeed").value.trim();
    if (seedText && !/^\d{1,15}$/.test(seedText)) { this.status("The seed must be a whole number (or empty for random).", "bad"); return; }
    const body = {
      prompt, negative: $("#imgNegative").value.trim(), size: this.opts.size, quality: this.opts.quality,
      count: this.opts.count, seed: seedText ? +seedText : null, guidance: +$("#imgGuide").value,
    };
    this.ctrl = new AbortController();
    const go = $("#imgGo");
    go.innerHTML = `${icon("stop")}Stop`;
    go.classList.remove("primary");
    $("#imgEngineStop").hidden = true;
    const prog = $("#imgProg"), bar = $("div", prog);
    prog.hidden = false; bar.style.width = "2%";
    const t0 = Date.now();
    let stage = "Starting…", made = 0, failed = null;
    const placeholders = [];
    for (let i = 0; i < body.count; i++) placeholders.push(this.addPlaceholder());
    const tick = setInterval(() => this.status(`${stage} · ${Math.round((Date.now() - t0) / 1000)} s`, "busy"), 1000);
    this.status(stage, "busy");
    try {
      await ndjson("/api/images/generate", body, ev => {
        if (ev.type === "stage") stage = ev.text;
        else if (ev.type === "progress") {
          stage = `Painting${ev.count > 1 ? ` picture ${ev.index + 1} of ${ev.count}` : ""} · step ${ev.value} of ${ev.max}`;
          bar.style.width = `${Math.max(2, ((ev.index + ev.value / Math.max(1, ev.max)) / ev.count) * 100)}%`;
        } else if (ev.type === "image") {
          made++;
          const ph = placeholders.shift();
          this.gallery.unshift(ev.item);
          if (ph) ph.replaceWith(this.tile(ev.item)); else $("#imgGallery").prepend(this.tile(ev.item));
          this.updateCount();
        } else if (ev.type === "error") failed = ev.message;
      }, this.ctrl.signal);
    } catch (err) {
      if (err.name !== "AbortError") failed = err.message;
    } finally {
      clearInterval(tick);
      placeholders.forEach(p => p.remove());
      const secs = Math.round((Date.now() - t0) / 1000);
      if (failed) this.status(failed, "bad");
      else if (this.ctrl && this.ctrl.signal.aborted) this.status(made ? `Stopped after ${made} picture${made > 1 ? "s" : ""}.` : "Stopped.");
      else this.status(`Done: ${made} picture${made === 1 ? "" : "s"} in ${secs} s. Click one to see it big.`, "good");
      this.ctrl = null;
      go.innerHTML = `${icon("image")}Make picture`;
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
      this.gallery = await api("/api/images");
      const box = $("#imgGallery");
      const pending = $$(".img-tile.pending", box);
      box.innerHTML = "";
      pending.forEach(p => box.appendChild(p));
      if (!this.gallery.length && !pending.length) box.innerHTML = `<div class="hint">No pictures yet. Describe one above.</div>`;
      for (const it of this.gallery) box.appendChild(this.tile(it));
      this.updateCount();
    } catch (err) { this.status(err.message, "bad"); }
  },

  updateCount() {
    const n = this.gallery.length;
    $("#imgCountInfo").textContent = n ? `${n} picture${n === 1 ? "" : "s"}` : "";
    const empty = $("#imgGallery > .hint");
    if (empty && n) empty.remove();
  },

  tile(it) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "img-tile";
    b.dataset.name = it.name;
    b.title = it.prompt || it.name;
    b.innerHTML = `<img src="${it.url}" alt="" loading="lazy">`;
    return b;
  },

  addPlaceholder() {
    const d = document.createElement("div");
    d.className = "img-tile pending";
    d.innerHTML = `<span>${icon("image")}painting…</span>`;
    const box = $("#imgGallery");
    const empty = $("#imgGallery > .hint");
    if (empty) empty.remove();
    box.prepend(d);
    return d;
  },

  // ---------- viewer
  async open(name, fallbackUrl) {
    let it = this.gallery.find(g => g.name === name);
    if (!it) {
      try { this.gallery = await api("/api/images"); } catch { /* offline */ }
      it = this.gallery.find(g => g.name === name);
    }
    if (!it) { if (fallbackUrl) window.open(fallbackUrl, "_blank"); return; }
    if (!this.ready) this.init();
    this.current = it;
    $("#ivImg").src = it.url;
    $("#ivOpen").href = it.url;
    $("#ivDownload").href = it.url;
    $("#ivDownload").setAttribute("download", it.name);
    $("#ivPrompt").textContent = it.prompt || "(no description saved)";
    const q = (this.info && this.info.qualities.find(x => x.key === it.quality)) || null;
    const bits = [];
    if (it.width) bits.push(`${it.width} × ${it.height}`);
    if (it.quality) bits.push(`${q ? q.label : it.quality} (${it.steps} steps)`);
    if (it.seed != null) bits.push(`seed ${it.seed}`);
    if (it.seconds) bits.push(`${Math.round(it.seconds)} s`);
    bits.push(new Date(it.created * 1000).toLocaleString());
    if (it.negative) bits.push(`left out: ${it.negative}`);
    $("#ivMeta").textContent = bits.join(" · ");
    $("#imgViewer").showModal();
  },

  reuse(keepSeed, start) {
    const it = this.current;
    if (!it) return;
    $("#imgViewer").close();
    if (state.view !== "images") showView("images");
    $("#imgPrompt").value = it.prompt || "";
    $("#imgNegative").value = it.negative || "";
    $("#imgSeed").value = keepSeed && it.seed != null ? it.seed : "";
    if (it.guidance) { $("#imgGuide").value = it.guidance; $("#imgGuideOut").textContent = it.guidance; }
    if (it.size) this.opts.size = it.size;
    if (it.quality) this.opts.quality = it.quality;
    localStorage.setItem("imgOpts", JSON.stringify(this.opts));
    this.refreshInfo();
    if (keepSeed) $("details.img-more").open = true;
    $("#imgPrompt").scrollIntoView({ behavior: "smooth", block: "center" });
    if (start && !this.ctrl) this.make();
  },

  async remove(it) {
    if (!it || !confirm("Delete this picture? This can't be undone.")) return;
    try {
      await api(`/api/images/file/${encodeURIComponent(it.name)}`, { method: "DELETE" });
      $("#imgViewer").close();
      this.gallery = this.gallery.filter(g => g.name !== it.name);
      const t = $(`#imgGallery [data-name="${CSS.escape(it.name)}"]`);
      if (t) t.remove();
      this.updateCount();
    } catch (err) { alert(err.message); }
  },
};
window.ImageUI = ImageUI;
// the page may already be open (reload on #images): app.js ran showView before this file loaded
if (state.view === "images") ImageUI.onShow("images");
