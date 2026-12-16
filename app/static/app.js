"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const state = {
  personas: [],
  meta: null,
  personaId: null,
  conversationId: null,
  messages: [],
  streaming: null, // AbortController while a reply is being generated
  editingId: null,
  speak: localStorage.getItem("speak") === "1",
  view: "chat",
};
const icon = name => `<svg class="ic"><use href="#i-${name}"/></svg>`;

// ------------------------------------------------------------------ api
async function api(path, opts = {}) {
  const raw = opts.body instanceof ArrayBuffer || opts.body instanceof Blob;
  const res = await fetch(path, {
    headers: opts.body && !raw ? { "Content-Type": "application/json" } : {},
    ...opts,
    body: opts.body && !raw && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

// POST, then read a stream of JSON lines; onEvent(ev) for each
async function ndjson(path, body, onEvent, signal) {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl); buf = buf.slice(nl + 1);
      if (line.trim()) onEvent(JSON.parse(line));
    }
  }
}

// ------------------------------------------------------------------ markdown (small, safe)
function esc(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function inline(s) {
  const codes = [];
  s = s.replace(/`([^`\n]+)`/g, (_, c) => { codes.push(c); return `\u0001${codes.length - 1}\u0001`; });
  s = s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
       .replace(/(^|[^*\w])\*(?!\s)(.+?)\*(?!\w)/g, "$1<em>$2</em>")
       .replace(/(^|\W)_(?!\s)(.+?)_(?!\w)/g, "$1<em>$2</em>")
       .replace(/~~(.+?)~~/g, "<del>$1</del>")
       .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  return s.replace(/\u0001(\d+)\u0001/g, (_, i) => `<code>${codes[+i]}</code>`);
}

function renderMarkdown(src) {
  const blocks = [];
  src = src.replace(/```([\w+#.-]*)[^\n]*\n?([\s\S]*?)(?:```|$)/g, (_, lang, code) => {
    blocks.push({ lang, code: code.replace(/\n$/, "") });
    return `\n\u0000${blocks.length - 1}\u0000\n`;
  });
  const lines = esc(src).split("\n");
  const out = [];
  let para = [], list = null;
  const flushPara = () => { if (para.length) { out.push(`<p>${inline(para.join("<br>"))}</p>`); para = []; } };
  const flushList = () => { if (list) { out.push(`<${list.type}>${list.items.map(i => `<li>${inline(i)}</li>`).join("")}</${list.type}>`); list = null; } };
  for (const line of lines) {
    let m;
    if ((m = line.match(/^\u0000(\d+)\u0000$/))) {
      flushPara(); flushList();
      const b = blocks[+m[1]];
      out.push(`<div class="codeblock">${b.lang ? `<span class="lang">${esc(b.lang)}</span>` : ""}<pre><code>${esc(b.code)}</code></pre><button class="copy" type="button">Copy</button></div>`);
    } else if (!line.trim()) {
      flushPara(); flushList();
    } else if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
      flushPara(); flushList();
      out.push(`<h${m[1].length <= 2 ? 3 : 4}>${inline(m[2])}</h${m[1].length <= 2 ? 3 : 4}>`);
    } else if ((m = line.match(/^\s*[-*•]\s+(.*)$/))) {
      flushPara();
      if (!list || list.type !== "ul") { flushList(); list = { type: "ul", items: [] }; }
      list.items.push(m[1]);
    } else if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      flushPara();
      if (!list || list.type !== "ol") { flushList(); list = { type: "ol", items: [] }; }
      list.items.push(m[1]);
    } else if ((m = line.match(/^&gt;\s?(.*)$/))) {
      flushPara(); flushList();
      out.push(`<blockquote>${inline(m[1])}</blockquote>`);
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara(); flushList();
  return out.join("");
}

// ------------------------------------------------------------------ helpers
const persona = (id = state.personaId) => state.personas.find(p => p.id === id);

function setStatus(text, kind = "") {
  const el = $("#status");
  el.textContent = text;
  el.className = "status " + kind;
}

function autoGrow() {
  const t = $("#input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, 220) + "px";
}

function scrollToBottom(force = false) {
  const box = $("#messages");
  if (force || box.scrollHeight - box.scrollTop - box.clientHeight < 160) box.scrollTop = box.scrollHeight;
}

// ------------------------------------------------------------------ views
function showView(name) {
  if (!["chat", "voices", "read", "scenes", "images", "videos", "football"].includes(name)) name = "chat";
  state.view = name;
  $$(".view").forEach(v => (v.hidden = v.dataset.view !== name));
  $$(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === name));
  $("#app").classList.toggle("on-chat", name === "chat");
  if (location.hash.slice(1) !== name) history.replaceState(null, "", "#" + name);
  if (window.VoiceUI) VoiceUI.onShow(name);
  if (window.ImageUI) ImageUI.onShow(name);
  if (window.VideoUI) VideoUI.onShow(name);
  if (window.FootballUI) FootballUI.onShow(name);
  if (name === "chat") $("#input").focus();
}
$$(".nav-item").forEach(b => b.addEventListener("click", () => showView(b.dataset.view)));
window.addEventListener("hashchange", () => showView(location.hash.slice(1)));

// ------------------------------------------------------------------ avatar (see avatar.js)
const miniCache = new Map();
function miniFace(p) {  // static face for message rows, lists, etc.
  if (!p) return "💬";
  if (p.image_url) return pictureHTML(p, "head");
  const look = resolveLook(p);
  const key = p.id + JSON.stringify(look) + (p.traits && p.traits.warmth);
  if (!miniCache.has(key)) miniCache.set(key, faceSVG(look, { params: restingParams(p) }));
  return miniCache.get(key);
}

const TOOL_STATUS = {
  search_documents: "looking through your documents…", read_file: "reading a file…", write_file: "writing a file…",
  list_workspace: "looking at your files…", calculator: "doing the math…", current_datetime: "checking the time…",
  remember: "making a note…", generate_image: "making a picture…",
};

const companion = {
  face: null,
  listenTimer: null,
  init() {
    this.face = new Face().mount($("#portrait"), "bust").mount($("#avatar"), "head");
    this.showPanel(localStorage.getItem("hideFace") !== "1");
  },
  showPanel(show) {
    $("#app").classList.toggle("no-face", !show);
    $("#faceToggle").title = show ? "Hide the face panel" : "Show the face panel";
    $("#faceToggle").classList.toggle("on", show);
    localStorage.setItem("hideFace", show ? "" : "1");
  },
  setPersona(p) {
    if (this.face.picture && !p.image_url || p.id !== this.personaId) this.mood("content");
    this.personaId = p.id;
    this.face.setPersona(p);
    $("#compName").textContent = p.name;
    $("#compTagline").textContent = p.tagline || "";
    const v = $("#compVoice");
    if (p.voice) v.innerHTML = `${icon("wave")}<span>${esc(p.voice)}</span>`;
    else v.innerHTML = `${icon("wave")}<span>No voice yet ·</span><button type="button" data-voice-setup>give ${esc(p.name)} a voice</button>`;
  },
  // activity: idle | listening | thinking | talking | speaking; status: optional text for the status line
  set(activity, status) {
    this.face.setActivity(activity === "speaking" ? "talking" : activity);
    const el = $("#companion");
    for (const a of ["listening", "thinking", "talking", "speaking"]) el.classList.toggle(a, a === activity);
    $("#compStatus").textContent = status || { idle: "online", listening: "listening…", thinking: "thinking…", talking: "typing…", speaking: "speaking…" }[activity];
  },
  token(text) {
    if (this.face.activity !== "talking") this.set("talking");
    this.face.token(text);
  },
  mood(m) {
    const before = this.face.mood;
    this.face.setMood(m);
    if (m === "love" && before !== "love") this.hearts();
    const badge = $("#moodBadge"), emoji = this.face.picture && MOOD_EMOJI[m];
    clearTimeout(this.badgeTimer);
    badge.textContent = emoji || "";
    badge.classList.toggle("show", !!emoji);
    if (emoji) this.badgeTimer = setTimeout(() => badge.classList.remove("show"), 45000);
  },
  hearts() {
    if (reducedMotion.matches) return;
    for (let i = 0; i < 4; i++) {
      const h = document.createElement("span");
      h.textContent = "♥";
      h.style.left = 30 + Math.random() * 40 + "%";
      h.style.animationDelay = i * 180 + "ms";
      $("#fx").appendChild(h);
      setTimeout(() => h.remove(), 2600);
    }
  },
  userTyping(hasText) {
    if (state.streaming) return;
    clearTimeout(this.listenTimer);
    if (!hasText) { this.set("idle"); return; }
    if (this.face.activity !== "listening") this.set("listening");
    this.listenTimer = setTimeout(() => { if (this.face.activity === "listening") this.set("idle"); }, 4000);
  },
};
$("#faceToggle").addEventListener("click", () => companion.showPanel($("#app").classList.contains("no-face")));
$("#companion").addEventListener("click", e => { if (e.target.closest("[data-voice-setup]")) openPersonaEditor(state.personaId, true); });

// ------------------------------------------------------------------ speaker toggle
function renderSpeak() {
  const b = $("#speakToggle"), p = persona();
  b.classList.toggle("on", state.speak);
  b.innerHTML = icon(state.speak ? "speaker" : "mute");
  b.title = !state.speak ? "Speak replies out loud" : p && !p.voice
    ? `Speaker on, but ${p.name} has no voice yet (Personalities → Voice)` : "Stop speaking replies";
}
$("#speakToggle").addEventListener("click", () => {
  state.speak = !state.speak;
  localStorage.setItem("speak", state.speak ? "1" : "");
  if (!state.speak) Speech.stop();
  Speech.unlock();
  renderHeader();
  const p = persona();
  if (state.speak && p && !p.voice) setStatus(`${p.name} has no voice yet. Pick one in Personalities → Voice.`, "bad");
});

// ------------------------------------------------------------------ header & persona select
function renderHeader() {
  const p = persona();
  if (!p) return;
  companion.setPersona(p);
  $("#personaTagline").textContent = p.tagline || "";
  const fast = VoiceUI?.quality === "fast" && state.speak && p.voice;
  $("#modelBadge").textContent = (fast ? `${state.meta?.fast_chat_model || "qwen3:8b"} (fast voice)` : p.model) +
    (p.think ? " · thinks first" : "") + (p.voice ? ` · voice: ${p.voice}` : "");
  $(".pill-toggle").style.display = p.auto_documents ? "none" : "";
  $("#input").placeholder = `Message ${p.name}…`;
  const sel = $("#personaSelect");
  sel.innerHTML = state.personas.map(x => `<option value="${esc(x.id)}">${esc(x.name)}</option>`).join("");
  sel.value = p.id;
  renderSpeak();
}

// ------------------------------------------------------------------ conversations
async function loadConversations() {
  const list = await api("/api/conversations");
  const el = $("#convList");
  if (!list.length) { el.innerHTML = `<div class="hint" style="padding:6px 8px">No chats yet.</div>`; return; }
  el.innerHTML = list.map(c => {
    const p = persona(c.persona_id);
    return `<div class="conv-item ${c.id === state.conversationId ? "active" : ""}" data-id="${esc(c.id)}" title="Double-click to rename">
      <span class="avatar xs">${miniFace(p)}</span><span class="title">${esc(c.title)}</span>
      <button class="del" data-del="${esc(c.id)}" title="Delete">${icon("trash")}</button></div>`;
  }).join("");
}

$("#convList").addEventListener("click", async e => {
  const del = e.target.closest("[data-del]");
  if (del) {
    e.stopPropagation();
    if (!confirm("Delete this conversation?")) return;
    await api(`/api/conversations/${del.dataset.del}`, { method: "DELETE" });
    if (del.dataset.del === state.conversationId) newChat();
    loadConversations();
    return;
  }
  const item = e.target.closest(".conv-item");
  if (item) openConversation(item.dataset.id);
});

$("#convList").addEventListener("dblclick", async e => {
  const item = e.target.closest(".conv-item");
  if (!item) return;
  const title = prompt("Rename conversation:", $(".title", item).textContent);
  if (title && title.trim()) {
    await api(`/api/conversations/${item.dataset.id}`, { method: "PATCH", body: { title } });
    loadConversations();
  }
});

async function openConversation(id) {
  if (state.streaming) state.streaming.abort();
  Speech.stop();
  const c = await api(`/api/conversations/${id}`);
  state.conversationId = id;
  if (persona(c.persona_id)) state.personaId = c.persona_id;
  state.messages = c.messages;
  companion.mood("content");
  renderHeader();
  renderMessages();
  loadConversations();
  scrollToBottom(true);
}

function newChat() {
  if (state.streaming) state.streaming.abort();
  Speech.stop();
  state.conversationId = null;
  state.messages = [];
  companion.mood("content");
  renderHeader();
  renderMessages();
  loadConversations();
  showView("chat");
}

$("#newChatBtn").addEventListener("click", newChat);

// after Storage › "Delete all" (chats/memories/documents): drop the open chat from the screen if it's gone
window.afterDataPurge = async () => {
  const list = await api("/api/conversations").catch(() => null);
  if (list && state.conversationId && !list.some(c => c.id === state.conversationId)) {
    if (state.streaming) state.streaming.abort();
    state.conversationId = null;
    state.messages = [];
    renderHeader();
    renderMessages();
  }
  loadConversations();
};
$("#personaSelect").addEventListener("change", e => { state.personaId = e.target.value; newChat(); });

// ------------------------------------------------------------------ messages
const PIC_URL = /\/api\/images\/file\/[\w-]+\.png/;

function extrasHTML(meta) {
  if (!meta) return "";
  const chips = [], pics = [];
  for (const t of meta.tools || []) {
    if (t.name === "generate_image") {
      const url = (String(t.result || "").match(PIC_URL) || [])[0];
      if (url) pics.push(`<a class="gen-pic" href="${url}" target="_blank" rel="noopener" title="${esc(t.args.description || "")}"><img src="${url}" alt="picture" loading="lazy"></a>`);
      else chips.push(`<span class="chip bad" title="${esc(t.result || "")}">picture failed</span>`);
      continue;
    }
    const label = t.name === "remember" ? `remembered: ${t.args.fact || ""}`
      : t.name === "search_documents" ? `searched: ${t.args.query || ""}`
      : t.name === "write_file" ? `wrote ${t.args.path || ""}`
      : t.name === "read_file" ? `read ${t.args.path || ""}`
      : t.name.replace(/_/g, " ");
    chips.push(`<span class="chip" title="${esc(t.result || "")}">${esc(label)}</span>`);
  }
  if (meta.sources && meta.sources.length) chips.push(`<span class="chip">sources: ${esc(meta.sources.join(", "))}</span>`);
  return (pics.length ? `<div class="gen-pics">${pics.join("")}</div>` : "")
    + (chips.length ? `<div class="extras">${chips.join("")}</div>` : "");
}

function thoughtsHTML(text, open = false) {
  if (!text) return "";
  return `<details class="thoughts"${open ? " open" : ""}><summary>Thoughts</summary><div>${esc(text)}</div></details>`;
}

function messageEl(m, isLast) {
  const row = document.createElement("div");
  row.className = `msg-row ${m.role}`;
  if (m.role === "user") {
    row.innerHTML = `<div class="bubble"></div>`;
    $(".bubble", row).textContent = m.content;
    return row;
  }
  const p = persona();
  row.innerHTML = `<span class="avatar">${miniFace(p)}</span>
    <div class="col">
      ${thoughtsHTML(m.meta && m.meta.thinking)}
      <div class="bubble">${renderMarkdown(m.content)}</div>
      ${extrasHTML(m.meta)}
      <div class="msg-actions">
        ${p && p.voice ? `<button data-act="play">${icon("play")}Play</button>` : ""}
        <button data-act="copy">${icon("copy")}Copy</button>
        ${isLast ? `<button data-act="regen">${icon("retry")}Try again</button>` : ""}
      </div>
    </div>`;
  row.dataset.raw = m.content;
  return row;
}

function renderMessages() {
  const box = $("#messages");
  box.innerHTML = "";
  if (!state.messages.length) {
    const p = persona();
    box.innerHTML = `<div class="welcome"><div class="avatar">${miniFace(p)}</div>
      <h2>${esc(p ? p.name : "")}</h2><div>${esc(p && p.tagline || "")}</div>
      <p class="hint">Say hi. Everything runs on your own computer, and nothing leaves it.</p></div>`;
    return;
  }
  const lastAssistant = state.messages.map(m => m.role).lastIndexOf("assistant");
  state.messages.forEach((m, i) => box.appendChild(messageEl(m, i === lastAssistant && i === state.messages.length - 1)));
}

$("#messages").addEventListener("click", e => {
  const copy = e.target.closest(".codeblock .copy");
  if (copy) {
    navigator.clipboard.writeText($("code", copy.parentElement).textContent);
    copy.textContent = "Copied"; setTimeout(() => (copy.textContent = "Copy"), 1200);
    return;
  }
  const act = e.target.closest("[data-act]");
  if (!act) return;
  const row = act.closest(".msg-row");
  if (act.dataset.act === "copy") {
    navigator.clipboard.writeText(row.dataset.raw || "");
    act.lastChild.textContent = "Copied"; setTimeout(() => (act.lastChild.textContent = "Copy"), 1200);
  } else if (act.dataset.act === "regen") {
    send({ regenerate: true });
  } else if (act.dataset.act === "play") {
    const p = persona();
    if (Speech.row === row) { Speech.stop(); return; }
    Speech.replay(row.dataset.raw || "", p.voice, row);
  }
});

// ------------------------------------------------------------------ sending / streaming
async function send({ regenerate = false } = {}) {
  if (state.streaming) { state.streaming.abort(); Speech.stop(); return; }
  const input = $("#input");
  const text = input.value.trim();
  if (!regenerate && !text) return;
  Speech.stop();
  Speech.unlock();
  const p = persona();
  const speak = state.speak && !!p.voice;

  if (regenerate) {
    while (state.messages.length && state.messages[state.messages.length - 1].role !== "user") state.messages.pop();
  } else {
    state.messages.push({ role: "user", content: text });
    input.value = ""; autoGrow();
  }
  renderMessages();

  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.innerHTML = `<span class="avatar">${miniFace(p)}</span>
    <div class="col"><div class="thoughts-slot"></div><div class="bubble typing"></div><div class="extras-slot"></div></div>`;
  $("#messages").appendChild(row);
  scrollToBottom(true);
  const bubble = $(".bubble", row);
  const reply = { role: "assistant", content: "", meta: { thinking: "", tools: [], sources: [] } };
  let raf = null, finalized = false;
  const paint = () => {
    raf = null;
    if (finalized) return;
    bubble.innerHTML = renderMarkdown(reply.content);
    $(".thoughts-slot", row).innerHTML = thoughtsHTML(reply.meta.thinking, !reply.content);
    $(".extras-slot", row).innerHTML = extrasHTML(reply.meta);
    scrollToBottom();
  };
  const schedule = () => { if (!raf) raf = requestAnimationFrame(paint); };

  const ctrl = new AbortController();
  state.streaming = ctrl;
  $("#sendBtn").classList.add("stop");
  $("#sendBtn").innerHTML = icon("stop");
  $("#sendBtn").title = "Stop";
  clearTimeout(companion.listenTimer);
  companion.set("thinking");
  let error = null, moodCheck = 0, liveRow = row;
  if (speak) Speech.begin(row);

  const finalizeText = () => {   // text is complete (speech may continue): show the final message row
    if (finalized) return;
    finalized = true;
    companion.mood(detectMood(reply.content));
    if (!Speech.active) companion.set("idle");
    if (reply.content.trim()) {
      reply.content = reply.content.trim();
      state.messages.push(reply);
      renderMessages();
      liveRow = $("#messages").lastElementChild;
      if (speak) Speech.attach(liveRow);
    } else {
      bubble.classList.remove("typing");
      if (!error) row.remove();
    }
    scrollToBottom(true);
  };

  try {
    await ndjson("/api/chat", {
      persona_id: state.personaId, conversation_id: state.conversationId, message: text,
      use_documents: $("#useDocs").checked, regenerate, speak,
    }, ev => {
      if (ev.type === "conversation") {
        const isNew = state.conversationId !== ev.id;
        state.conversationId = ev.id;
        if (isNew) loadConversations();
      } else if (ev.type === "token") {
        reply.content += ev.text; schedule();
        if (!Speech.playing) companion.token(ev.text);
        if (++moodCheck % 12 === 0) companion.mood(detectMood(reply.content));
      }
      else if (ev.type === "thinking") { reply.meta.thinking += ev.text; schedule(); }
      else if (ev.type === "tool_start") {
        companion.set("thinking", TOOL_STATUS[ev.name]);
        if (ev.name === "generate_image") setStatus("Making a picture… (about a minute)", "busy");
      }
      else if (ev.type === "tool") {
        reply.meta.tools.push(ev); schedule(); companion.set("thinking", TOOL_STATUS[ev.name]);
        if (ev.name === "generate_image") setStatus("");
      }
      else if (ev.type === "sources") { reply.meta.sources = ev.docs; schedule(); }
      else if (ev.type === "text_done") { finalizeText(); }
      else if (ev.type === "audio") { Speech.enqueue(ev.url); }
      else if (ev.type === "notice") { setStatus(ev.text, "bad"); }
      else if (ev.type === "error") { error = ev.message; }
    }, ctrl.signal);
  } catch (e) {
    if (e.name !== "AbortError") error = e.message;
    else Speech.stop();
  } finally {
    state.streaming = null;
    $("#sendBtn").classList.remove("stop");
    $("#sendBtn").innerHTML = icon("send");
    $("#sendBtn").title = "Send (Enter)";
    Speech.end();
  }
  finalizeText();
  if (error) {
    companion.mood("concerned"); companion.set("idle", "something went wrong");
    const note = document.createElement("div");
    note.className = "msg-row assistant";
    note.innerHTML = `<span class="avatar">!</span><div class="error-note"></div>`;
    $(".error-note", note).textContent = error;
    $("#messages").appendChild(note);
    scrollToBottom(true);
  } else if (!Speech.active) companion.set("idle");
  loadConversations();
  $("#input").focus();
}

$("#composer").addEventListener("submit", e => { e.preventDefault(); send(); });
$("#input").addEventListener("input", () => { autoGrow(); companion.userTyping(!!$("#input").value.trim()); });
$("#input").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!state.streaming) send(); }
});
$("#useDocs").addEventListener("change", e => localStorage.setItem("useDocs", e.target.checked ? "1" : ""));

// ------------------------------------------------------------------ dialogs
$$("[data-open]").forEach(b => b.addEventListener("click", () => {
  const id = b.dataset.open;
  if (id === "personaDialog") openPersonaEditor(state.personaId);
  if (id === "memoriesDialog") loadMemories();
  if (id === "docsDialog") loadDocs();
  $("#" + id).showModal();
}));
$$("[data-close]").forEach(b => b.addEventListener("click", () => b.closest("dialog").close()));

// ---------- personality editor
function renderPersonaList() {
  $("#personaList").innerHTML = state.personas.map(p => `
    <div class="persona-item ${p.id === state.editingId ? "active" : ""}" data-pid="${esc(p.id)}">
      <span class="avatar">${miniFace(p)}</span>
      <div><div>${esc(p.name)}</div><small>${esc(p.tagline || "")}</small>
      ${p.voice ? `<span class="pv">${icon("wave")}${esc(p.voice)}</span>` : ""}</div>
    </div>`).join("");
}

$("#personaList").addEventListener("click", e => {
  const item = e.target.closest("[data-pid]");
  if (item) openPersonaEditor(item.dataset.pid);
});

function openPersonaEditor(pid, focusVoice = false) {
  const m = state.meta;
  const p = pid ? persona(pid) : null;
  const data = p || {
    name: "", avatar: "🙂", tagline: "", model: m.models[0] || "qwen3:14b", temperature: 0.8,
    context_length: 8192, think: false, human_like: true,
    traits: Object.fromEntries(m.traits.map(t => [t.key, 5])),
    personality: "", speaking_style: "", backstory: "", extra_instructions: "",
    tools: ["remember", "current_datetime"], voice: "",
  };
  state.editingId = p ? p.id : null;
  renderPersonaList();
  setLookControls(resolveLook(data, p ? null : "new-" + Math.random()));
  setFrameControls({ x: 50, y: 40, zoom: 2, ...(data.image_frame || {}) });
  lookEditor.persona = data;
  lookEditor.moodIndex = -1;
  lookEditor.face.setMood("content");
  $("#lookMood").textContent = "click to try expressions";
  const f = $("#personaForm");
  for (const k of ["name", "avatar", "tagline", "personality", "speaking_style", "backstory", "extra_instructions"]) f.elements[k].value = data[k] || "";
  const models = [...new Set([...(m.models || []), data.model])];
  $("#modelSelect").innerHTML = models.map(x => `<option>${esc(x)}</option>`).join("");
  f.elements.model.value = data.model;
  const ctx = f.elements.context_length;
  if (![...ctx.options].some(o => +o.value === data.context_length)) ctx.add(new Option(`${data.context_length} tokens`, data.context_length));
  ctx.value = String(data.context_length);
  f.elements.temperature.value = data.temperature;
  $("#tempValue").textContent = data.temperature;
  f.elements.think.checked = data.think;
  f.elements.human_like.checked = data.human_like;
  f.elements.auto_documents.checked = !!data.auto_documents;
  $("#traitSliders").innerHTML = m.traits.map(t => `
    <div class="trait">
      <div class="top"><span>${esc(t.label)}</span><span class="hint" data-tv="${t.key}">${data.traits[t.key] ?? 5}</span></div>
      <input type="range" min="0" max="10" step="1" data-trait="${t.key}" value="${data.traits[t.key] ?? 5}" aria-label="${esc(t.label)}">
      <div class="ends"><span>${esc(t.low)}</span><span>${esc(t.high)}</span></div>
    </div>`).join("");
  $("#toolChecks").innerHTML = m.tools.map(t => `
    <label class="check"><input type="checkbox" data-tool="${t.name}" ${data.tools.includes(t.name) ? "checked" : ""}> ${esc(t.description)}</label>`).join("");
  $("#deletePersonaBtn").style.visibility = p ? "visible" : "hidden";
  updateLookPreview();
  $("#personaSaved").textContent = "";
  if (window.VoiceUI) VoiceUI.fillPersonaVoice(data);
  const dlg = $("#personaDialog");
  if (!dlg.open) dlg.showModal();
  if (focusVoice) setTimeout(() => $("#voiceSet").scrollIntoView({ behavior: "smooth", block: "start" }), 50);
}

$("#traitSliders").addEventListener("input", e => {
  const k = e.target.dataset.trait;
  if (k) { $(`[data-tv="${k}"]`).textContent = e.target.value; updateLookPreview(); }
});

// ---------- appearance editor
const lookEditor = { face: null, persona: null, moodIndex: -1 };
const PREVIEW_MOODS = ["happy", "laugh", "love", "playful", "surprised", "sad", "thinking", "content"];

function readLook() {
  const look = {};
  $$("[data-look]").forEach(el => (look[el.dataset.look] = el.value));
  return look;
}
function setLookControls(look) { $$("[data-look]").forEach(el => (el.value = look[el.dataset.look])); }
function readFrame() { return Object.fromEntries($$("[data-frame]").map(i => [i.dataset.frame, +i.value])); }
function updateLookPreview() {
  const traits = Object.fromEntries($$("[data-trait]").map(i => [i.dataset.trait, +i.value]));
  const p = { ...lookEditor.persona, traits, image_frame: readFrame() };
  lookEditor.face.setPersona(p, resolveLook({ look: readLook() }));
  const hasPic = !!p.image_url;
  $("#appearance").classList.toggle("has-pic", hasPic);
  $("#picRemove").hidden = !hasPic;
  $("#picLabel span").textContent = hasPic ? "Change picture…" : "Use a picture…";
}
function setFrameControls(f) { $$("[data-frame]").forEach(i => (i.value = f[i.dataset.frame])); }
async function afterPictureChange(saved) {
  lookEditor.persona = { ...lookEditor.persona, image_url: saved.image_url };
  updateLookPreview();
  await loadPersonas();
  renderPersonaList();
  renderHeader();
  renderMessages();
  loadConversations();
}
function initLookEditor() {
  for (const [key, opts] of Object.entries(LOOK_OPTIONS))
    $(`[data-look="${key}"]`).innerHTML = opts.map(([v, label]) => `<option value="${v}">${esc(label)}</option>`).join("");
  $("#lookPalettes").innerHTML = Object.entries(LOOK_PALETTES).map(([k, colors]) =>
    `<datalist id="pal-${k}">${colors.map(c => `<option value="${c}"></option>`).join("")}</datalist>`).join("");
  lookEditor.face = new Face().mount($("#lookPreview"), "bust");
  $$("[data-frame]").forEach(el => el.addEventListener("input", updateLookPreview));
  $("#picUpload").addEventListener("change", async e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    if (!state.editingId) { alert("Save the new personality first, then add a picture."); return; }
    try {
      const saved = await api(`/api/personas/${state.editingId}/image?name=${encodeURIComponent(file.name)}`,
        { method: "POST", body: await file.arrayBuffer() });
      await afterPictureChange(saved);
      $("#personaSaved").textContent = "Picture saved. Adjust the framing, then Save.";
    } catch (err) { alert(err.message); }
  });
  $("#picRemove").addEventListener("click", async () => {
    if (!state.editingId || !confirm("Remove the picture and use the drawn face again?")) return;
    try { await afterPictureChange(await api(`/api/personas/${state.editingId}/image`, { method: "DELETE" })); }
    catch (err) { alert(err.message); }
  });
  $$("[data-look]").forEach(el => el.addEventListener("input", updateLookPreview));
  $("#lookRandom").addEventListener("click", () => { setLookControls(resolveLook(null, "r" + Math.random())); updateLookPreview(); });
  $("#lookPreview").addEventListener("click", () => {
    lookEditor.moodIndex = (lookEditor.moodIndex + 1) % PREVIEW_MOODS.length;
    const m = PREVIEW_MOODS[lookEditor.moodIndex];
    lookEditor.face.setMood(m);
    $("#lookMood").textContent = m === "content" ? "resting" : m;
  });
}
$("#personaForm").elements.temperature.addEventListener("input", e => ($("#tempValue").textContent = e.target.value));
$("#newPersonaBtn").addEventListener("click", () => { openPersonaEditor(null); $("#personaForm").elements.name.focus(); });

async function savePersona() {
  const f = $("#personaForm");
  const body = {
    name: f.elements.name.value, avatar: f.elements.avatar.value, tagline: f.elements.tagline.value,
    model: f.elements.model.value, temperature: parseFloat(f.elements.temperature.value),
    context_length: parseInt(f.elements.context_length.value, 10),
    think: f.elements.think.checked, human_like: f.elements.human_like.checked,
    auto_documents: f.elements.auto_documents.checked,
    personality: f.elements.personality.value, speaking_style: f.elements.speaking_style.value,
    backstory: f.elements.backstory.value, extra_instructions: f.elements.extra_instructions.value,
    traits: Object.fromEntries($$("[data-trait]").map(i => [i.dataset.trait, +i.value])),
    tools: $$("[data-tool]:checked").map(i => i.dataset.tool),
    look: readLook(),
    image_frame: readFrame(),
    voice: $("#pVoice").value,
  };
  const saved = state.editingId
    ? await api(`/api/personas/${state.editingId}`, { method: "PUT", body })
    : await api("/api/personas", { method: "POST", body });
  await loadPersonas();
  state.editingId = saved.id;
  renderPersonaList();
  renderHeader();
  renderMessages();
  if (window.VoiceUI) VoiceUI.refreshVoices();
  return saved;
}

$("#personaForm").addEventListener("submit", async e => {
  e.preventDefault();
  try {
    await savePersona();
    $("#personaSaved").textContent = "Saved. Applies from the next message.";
  } catch (err) { alert(err.message); }
});

$("#deletePersonaBtn").addEventListener("click", async () => {
  const p = persona(state.editingId);
  if (!p || !confirm(`Delete ${p.name}? Their conversations stay in the list.`)) return;
  try {
    await api(`/api/personas/${p.id}`, { method: "DELETE" });
    await loadPersonas();
    if (!persona(state.personaId)) { state.personaId = state.personas[0].id; newChat(); }
    openPersonaEditor(state.personas[0].id);
    renderHeader();
  } catch (err) { alert(err.message); }
});

// ---------- memories
async function loadMemories() {
  const list = await api("/api/memories");
  $("#memoryList").innerHTML = list.length ? list.map(m => `
    <li data-mid="${m.id}"><span class="text">${esc(m.text)}</span>
      <button class="icon-btn" data-medit title="Edit">${icon("pencil")}</button>
      <button class="icon-btn" data-mdel title="Delete">${icon("trash")}</button></li>`).join("")
    : `<li class="empty">No memories yet. Tell your companion about yourself!</li>`;
}
$("#memoryForm").addEventListener("submit", async e => {
  e.preventDefault();
  const v = $("#memoryInput").value.trim();
  if (!v) return;
  await api("/api/memories", { method: "POST", body: { text: v } });
  $("#memoryInput").value = "";
  loadMemories();
});
$("#memoryList").addEventListener("click", async e => {
  const li = e.target.closest("[data-mid]");
  if (!li) return;
  const id = li.dataset.mid;
  if (e.target.closest("[data-mdel]")) {
    await api(`/api/memories/${id}`, { method: "DELETE" });
    loadMemories();
  } else if (e.target.closest("[data-medit]")) {
    const span = $(".text", li);
    const input = document.createElement("input");
    input.value = span.textContent;
    span.replaceWith(input);
    input.focus();
    const commit = async () => {
      if (input.value.trim()) await api(`/api/memories/${id}`, { method: "PUT", body: { text: input.value } });
      loadMemories();
    };
    input.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); input.blur(); } });
    input.addEventListener("blur", commit, { once: true });
  }
});

// ---------- documents
function fmtSize(n) { if (!n) return "0 KB"; return n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " KB"; }

async function loadDocs() {
  $("#docsPath").textContent = state.meta.paths.documents;
  if (!state.meta.embedding_model_installed) $("#docsStatus").textContent = "The embedding model isn't installed. Run: ollama pull nomic-embed-text";
  const list = await api("/api/documents");
  $("#docList").innerHTML = list.length ? list.map(d => `
    <li><span class="text">${esc(d.path)} <span class="hint">· ${fmtSize(d.size)} · ${d.indexed ? d.chunks + " passages" : "not scanned yet"}</span></span>
      <button class="icon-btn" data-ddel="${esc(d.path)}" title="Delete file">${icon("trash")}</button></li>`).join("")
    : `<li class="empty">No documents yet.</li>`;
}

async function reindex() {
  $("#docsStatus").textContent = "Scanning… (big PDFs can take a minute)";
  $("#reindexBtn").disabled = true;
  try {
    const r = await api("/api/documents/reindex", { method: "POST" });
    $("#docsStatus").textContent = `Done. ${r.indexed.length} scanned, ${r.unchanged} unchanged, ${r.removed.length} removed` +
      (r.errors.length ? `. Problems: ${r.errors.join("; ")}` : ".");
  } catch (e) { $("#docsStatus").textContent = "Error: " + e.message; }
  $("#reindexBtn").disabled = false;
  loadDocs();
}

$("#reindexBtn").addEventListener("click", reindex);
$("#docUpload").addEventListener("change", async e => {
  const files = [...e.target.files];
  for (const f of files) {
    $("#docsStatus").textContent = `Uploading ${f.name}…`;
    try {
      await api(`/api/documents/upload?name=${encodeURIComponent(f.name)}`, { method: "POST", body: await f.arrayBuffer() });
    } catch (err) { alert(`${f.name}: ${err.message}`); }
  }
  e.target.value = "";
  if (files.length) reindex();
});
$("#docList").addEventListener("click", async e => {
  const b = e.target.closest("[data-ddel]");
  if (!b || !confirm(`Delete ${b.dataset.ddel} from your documents folder?`)) return;
  await api(`/api/documents?path=${encodeURIComponent(b.dataset.ddel)}`, { method: "DELETE" });
  loadDocs();
});

// ------------------------------------------------------------------ startup
async function loadPersonas() {
  const r = await api("/api/personas");
  state.personas = r.personas;
  if (!state.personaId || !persona()) state.personaId = localStorage.getItem("persona") || r.default;
  if (!persona()) state.personaId = r.default;
}
$("#personaSelect").addEventListener("change", e => localStorage.setItem("persona", e.target.value));

async function init() {
  $("#useDocs").checked = !!localStorage.getItem("useDocs");
  companion.init();
  initLookEditor();
  try {
    [state.meta] = await Promise.all([api("/api/meta"), loadPersonas()]);
  } catch (e) {
    setStatus("Couldn't load the app: " + e.message, "bad");
    return;
  }
  if (window.VoiceUI && state.meta.voice_quality) { VoiceUI.quality = state.meta.voice_quality; VoiceUI.renderQuality(); }
  if (state.meta.ollama_ok) setStatus(`Ollama connected · ${state.meta.models.length} chat models`);
  else setStatus("Ollama isn't running. Start the Ollama app, then reload.", "bad");
  renderHeader();
  renderMessages();
  showView(location.hash.slice(1) || "chat");
  await loadConversations();
}

window.addEventListener("load", init);
