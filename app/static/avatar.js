"use strict";
// Animated companion face, drawn as inline SVG with no libraries. See docs/architecture.md → "Avatar".
//
//   faceSVG(look, opts)  → SVG markup (static, or live when opts.live)
//   new Face(el, mode)   → live, animated face; drive it with setPersona / setActivity / setMood / token
//   detectMood(text)     → expression name guessed from a reply (emoji + keywords, no model call)

const LOOK_OPTIONS = {
  hair_style: [["short", "Short"], ["long", "Long"], ["bob", "Bob"], ["bun", "Bun"], ["curly", "Curly"],
               ["spiky", "Spiky"], ["buzz", "Buzz cut"], ["none", "None"]],
  accessory: [["none", "None"], ["glasses", "Glasses"], ["round-glasses", "Round glasses"],
              ["headphones", "Headphones"], ["beanie", "Beanie"], ["flower", "Flower"]],
};
const LOOK_PALETTES = {
  skin: ["#ffe0c7", "#f6cfa8", "#e8b48a", "#c98e62", "#a66d43", "#7a4a2a", "#4f2f1c"],
  hair: ["#2b1d16", "#4a2f22", "#7a4a2a", "#b5562d", "#d9a55b", "#eadbb0", "#8d8d8d", "#e9e9e9", "#3d4f8f", "#c05a8a"],
  eyes: ["#3b2a20", "#5a3d2b", "#2f6d8a", "#3f7a4f", "#6b6b6b", "#8a6a2a"],
  outfit: ["#6f9e7c", "#33415c", "#7d5ba6", "#c0563f", "#d9a03f", "#3f7f8f", "#444444", "#e6e1d6"],
  background: ["#cfe3d4", "#c9d6ea", "#e6dcf2", "#f6dcc8", "#f2e6b8", "#cde8e8", "#e8d0d6", "#dddddd"],
};
const LOOK_COLOR_KEYS = ["skin", "hair", "eyes", "outfit", "background"];

// Expression parameters. smile −1…1, open 0…1, brow (raise) −1…1, worry 0…1 (inner brows up),
// eye (openness, >1 = wide), squint 0…1 (happy ^ ^ eyes), blush 0…1, look −1…1, wink/smirk 0…1.
const EXPR_DEFAULTS = { smile: .3, open: 0, brow: 0, worry: 0, eye: 1, squint: 0, blush: .15,
                        lookX: 0, lookY: 0, wink: 0, smirk: 0 };
const EXPRESSIONS = {
  content:   {},
  happy:     { smile: .85, open: .06, brow: .25, squint: .3, blush: .45 },
  laugh:     { smile: 1, open: .55, brow: .35, squint: 1, blush: .6 },
  love:      { smile: .8, brow: .2, squint: .85, blush: 1 },
  playful:   { smile: .65, brow: .15, blush: .3, wink: 1, smirk: .7 },
  surprised: { smile: .05, open: .6, brow: 1, eye: 1.15, blush: .2 },
  sad:       { smile: -.45, brow: .1, worry: 1, eye: .82, blush: .1, lookY: .35 },
  concerned: { smile: -.25, brow: .15, worry: .7, eye: .95 },
  thinking:  { smile: 0, brow: .35, eye: .95, lookX: .55, lookY: -.75, smirk: .45 },
};

// ------------------------------------------------------------------ look helpers
function seededRandom(str) {
  let h = 2166136261;
  for (const ch of String(str)) h = Math.imul(h ^ ch.codePointAt(0), 16777619);
  return () => {  // mulberry32
    h = (h + 0x6D2B79F5) | 0;
    let t = Math.imul(h ^ (h >>> 15), 1 | h);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function validLookValue(key, v) {
  if (LOOK_COLOR_KEYS.includes(key)) return typeof v === "string" && /^#[0-9a-f]{6}$/i.test(v);
  if (LOOK_OPTIONS[key]) return LOOK_OPTIONS[key].some(([k]) => k === v);
  return false;
}

// A full, safe look: the persona's saved values, with anything missing filled in from a seed.
function resolveLook(p, seed) {
  const rnd = seededRandom(seed || (p && (p.id || p.name)) || "friend");
  const pick = a => a[Math.floor(rnd() * a.length)];
  const look = {
    skin: pick(LOOK_PALETTES.skin), hair: pick(LOOK_PALETTES.hair),
    hair_style: pick(["short", "long", "bob", "bun", "curly", "spiky"]),
    eyes: pick(LOOK_PALETTES.eyes), outfit: pick(LOOK_PALETTES.outfit),
    background: pick(LOOK_PALETTES.background), accessory: rnd() < .6 ? "none" : pick(["glasses", "round-glasses", "flower", "headphones"]),
  };
  for (const [k, v] of Object.entries((p && p.look) || {})) if (validLookValue(k, v)) look[k] = v.toLowerCase ? v.toLowerCase() : v;
  return look;
}

function shade(hex, amt) {  // amt < 0 darkens, > 0 lightens
  const n = parseInt(hex.slice(1), 16), t = amt < 0 ? 0 : 255, a = Math.abs(amt);
  const c = [n >> 16, (n >> 8) & 255, n & 255].map(v => Math.round(v + (t - v) * a));
  return "#" + ((1 << 24) | (c[0] << 16) | (c[1] << 8) | c[2]).toString(16).slice(1);
}

// The persona's resting expression: warmer personas smile more.
function restingParams(p) {
  const warmth = p && p.traits ? +p.traits.warmth : 5;
  return { ...EXPR_DEFAULTS, smile: .12 + .04 * (isNaN(warmth) ? 5 : warmth) };
}

// ------------------------------------------------------------------ geometry
// Head: centre ≈ (100, 95), top 42, chin 148, sides 54/146. Eyes at y 101, x 81/119.
const f2 = n => (Math.round(n * 100) / 100).toString();
const eyeX = side => 100 + side * 19;  // side: -1 = viewer's left, 1 = viewer's right
const EYE_Y = 101;

function mouthD(p) {
  const cx = 100, cy = 126;
  const w = 9 + p.smile * 2.5 + p.open * 1.5;
  const lift = p.smile * 3.5;
  const ly = cy - lift + p.smirk * 1.5, ry = cy - lift - p.smirk * 3;
  const c = cy + p.smile * 6 - p.smirk;
  const up = c - p.open * 2, lo = c + p.open * 15 + .6;
  return `M${f2(cx - w)} ${f2(ly)} Q${cx} ${f2(up)} ${f2(cx + w)} ${f2(ry)} Q${cx} ${f2(lo)} ${f2(cx - w)} ${f2(ly)}Z`;
}

function browD(side, p) {
  const x = eyeX(side), y = 85 - p.brow * 5;
  const inner = x - side * 8, outer = x + side * 8;
  return `M${f2(outer)} ${f2(y + p.worry * 2)} Q${x} ${f2(y - 3 - p.brow)} ${f2(inner)} ${f2(y - p.worry * 5)}`;
}

function lidD(side, open) {  // upper lid line, follows the top of the eye's clip ellipse
  const x = eyeX(side), ry = 10 * open;
  return `M${f2(x - 8.6)} ${EYE_Y} Q${x} ${f2(EYE_Y - 2 * ry)} ${f2(x + 8.6)} ${EYE_Y}`;
}

const smooth = (a, b, v) => Math.max(0, Math.min(1, (v - a) / (b - a)));

// ------------------------------------------------------------------ hair & accessories
function curls(cx, cy, rad, from, to, step, r) {
  let s = "";
  for (let a = from; a <= to + .01; a += step) {
    const t = a * Math.PI / 180;
    s += `<circle cx="${f2(cx + rad * Math.cos(t))}" cy="${f2(cy + rad * Math.sin(t))}" r="${r}"/>`;
  }
  return s;
}

const HAIR = {
  none: { back: "", front: "" },
  short: {
    back: `<path d="M51 100C46 52 72 33 100 33C128 33 154 52 149 100Z"/>`,
    front: `<path d="M51 96C47 52 74 33 100 33C128 33 154 52 149 96C146 80 140 70 132 63C116 72 92 70 72 61C62 70 54 82 51 96Z"/>`,
  },
  long: {
    back: `<path d="M50 98C44 50 72 31 100 31C128 31 156 50 150 98C152 130 158 160 164 186C134 196 66 196 36 186C42 160 48 130 50 98Z"/>`,
    front: `<path d="M50 102C46 50 74 31 102 31C130 31 156 52 150 106C146 84 136 68 120 59C104 72 78 76 60 70C55 80 51 90 50 102Z"/>`,
  },
  bob: {
    back: `<path d="M48 98C44 50 72 32 100 32C128 32 156 50 152 98L154 136C146 142 136 142 130 138L70 138C64 142 54 142 46 136Z"/>`,
    front: `<path d="M48 104C44 50 72 32 100 32C128 32 156 50 152 104C150 92 149 83 147 76C128 71 72 71 53 76C51 83 50 92 48 104Z"/>`,
  },
  bun: {
    back: `<circle cx="100" cy="31" r="17"/>`,
    front: `<path d="M52 94C50 56 74 40 100 40C126 40 150 56 148 94C142 72 124 57 100 57C76 57 58 72 52 94Z"/>`,
  },
  curly: {
    back: curls(100, 94, 52, 145, 215, 17.5, 14) + curls(100, 94, 52, -35, 35, 17.5, 14),
    front: `<path d="M54 86C54 52 76 38 100 38C124 38 146 52 146 86C130 66 70 66 54 86Z"/>` + curls(100, 92, 46, 195, 345, 18.75, 14),
  },
  spiky: {
    back: "",
    front: `<path d="M51 92C48 60 58 45 70 38L67 24L82 33L88 19L100 31L111 17L118 32L133 23L132 39C144 48 152 64 149 92C142 74 130 66 116 64L108 70L98 62L86 70L76 62C64 68 55 78 51 92Z"/>`,
  },
  buzz: {
    back: "",
    front: `<path opacity=".88" d="M55 86C55 54 76 41 100 41C124 41 145 54 145 86C134 69 118 62 100 62C82 62 66 69 55 86Z"/>`,
  },
};

function accessorySVG(L) {
  switch (L.accessory) {
    case "glasses":
      return `<g fill="none" stroke="#2a2626" stroke-width="2.6"><rect x="67" y="90" width="28" height="22" rx="7" fill="#fff" fill-opacity=".14"/>
        <rect x="105" y="90" width="28" height="22" rx="7" fill="#fff" fill-opacity=".14"/><path d="M95 99Q100 96 105 99M67 97L55 94M133 97L145 94"/></g>`;
    case "round-glasses":
      return `<g fill="none" stroke="#6b4a2a" stroke-width="2.4"><circle cx="81" cy="101" r="13" fill="#fff" fill-opacity=".14"/>
        <circle cx="119" cy="101" r="13" fill="#fff" fill-opacity=".14"/><path d="M94 99Q100 95 106 99M68 99L55 95M132 99L145 95"/></g>`;
    case "headphones":
      return `<path d="M49 102C42 36 158 36 151 102" fill="none" stroke="#2f2f33" stroke-width="7" stroke-linecap="round"/>
        <rect x="41" y="88" width="15" height="28" rx="7" fill="#2f2f33"/><rect x="144" y="88" width="15" height="28" rx="7" fill="#2f2f33"/>
        <rect x="44" y="92" width="6" height="20" rx="3" fill="${shade(L.outfit, .2)}"/><rect x="150" y="92" width="6" height="20" rx="3" fill="${shade(L.outfit, .2)}"/>`;
    case "beanie":
      return `<path d="M48 80C48 38 74 25 100 25C126 25 152 38 152 80Z" fill="${shade(L.outfit, .15)}"/>
        <path d="M45 72Q100 62 155 72L155 86Q100 76 45 86Z" fill="${shade(L.outfit, -.15)}"/><circle cx="100" cy="24" r="8" fill="${shade(L.outfit, .35)}"/>`;
    case "flower": {
      let petals = "";
      for (let i = 0; i < 5; i++) {
        const a = (i * 72 - 90) * Math.PI / 180;
        petals += `<circle cx="${f2(137 + 6 * Math.cos(a))}" cy="${f2(58 + 6 * Math.sin(a))}" r="5.2"/>`;
      }
      return `<path d="M128 66Q122 70 118 68Q122 62 128 66Z" fill="#5f9e5a"/><g fill="#f6a5c0">${petals}</g><circle cx="137" cy="58" r="3.6" fill="#ffd45c"/>`;
    }
    default: return "";
  }
}

// ------------------------------------------------------------------ SVG
let faceUid = 0;

// mode "head" (round icon) or "bust" (head and shoulders). live: adds the parts the animator moves.
function faceSVG(look, { mode = "head", params = null, live = false } = {}) {
  const L = look, p = { ...EXPR_DEFAULTS, ...(params || {}) };
  const uid = live ? `fc${++faceUid}` : "";
  const hair = HAIR[L.hair_style] || HAIR.none;
  const skinDark = shade(L.skin, -.13), browColor = shade(L.hair, -.3);
  const vb = mode === "bust" ? "14 14 172 172" : "29 26 142 142";
  const sq = smooth(.5, .65, p.squint), wink = smooth(.3, .8, p.wink);
  const eye = (side, s) => {
    const x = eyeX(side), clip = live ? ` clip-path="url(#${uid}e${s})"` : "";
    const sqS = s ? Math.max(sq, wink) : sq;
    return `${live ? `<clipPath id="${uid}e${s}"><ellipse data-part="clip${s}" cx="${x}" cy="${EYE_Y}" rx="8.6" ry="10"/></clipPath>` : ""}
      <g data-part="eye${s}" opacity="${f2(1 - sqS)}"><g${clip}>
        <ellipse cx="${x}" cy="${EYE_Y}" rx="8.6" ry="${live ? 11.6 : 10}" fill="#fff"/>
        <g data-part="pupil${s}"><circle cx="${x}" cy="${EYE_Y + 1}" r="6.3" fill="${L.eyes}"/>
          <circle cx="${x}" cy="${EYE_Y + 1}" r="3.1" fill="#191514"/><circle cx="${x + 2.1}" cy="${EYE_Y - 1.6}" r="1.9" fill="#fff"/></g>
      </g>
      <path data-part="lid${s}" d="${lidD(side, 1)}" fill="none" stroke="#2a1d1a" stroke-width="2.4" stroke-linecap="round"/></g>
      <path data-part="squint${s}" d="M${x - 8} ${EYE_Y + 2}Q${x} ${EYE_Y - 8} ${x + 8} ${EYE_Y + 2}" fill="none" stroke="#2a1d1a" stroke-width="2.8" stroke-linecap="round" opacity="${f2(sqS)}"/>`;
  };
  return `<svg viewBox="${vb}" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">
  <rect x="0" y="0" width="200" height="220" fill="${L.background}"/>
  <circle cx="100" cy="96" r="80" fill="#fff" opacity=".2"/>
  <g data-part="headback" fill="${L.hair}">${hair.back}</g>
  <g data-part="body">
    <path d="M88 132L88 160Q100 167 112 160L112 132Z" fill="${skinDark}"/>
    <path d="M20 215C22 180 52 162 86 157Q100 170 114 157C148 162 178 180 180 215Z" fill="${L.outfit}"/>
    <path d="M86 157Q100 171 114 157" fill="none" stroke="${shade(L.outfit, -.22)}" stroke-width="3" stroke-linecap="round"/>
  </g>
  <g data-part="head">
    <ellipse cx="54" cy="101" rx="7.5" ry="11" fill="${L.skin}"/><ellipse cx="146" cy="101" rx="7.5" ry="11" fill="${L.skin}"/>
    <path d="M55 102Q51 101 53 96M145 102Q149 101 147 96" fill="none" stroke="${skinDark}" stroke-width="1.6" stroke-linecap="round"/>
    <path d="M54 92C54 58 74 42 100 42C126 42 146 58 146 92C146 124 126 148 100 148C74 148 54 124 54 92Z" fill="${L.skin}"/>
    <ellipse data-part="blush0" cx="69" cy="117" rx="8" ry="5" fill="#ff7a8a" opacity="${f2(p.blush * .55)}"/>
    <ellipse data-part="blush1" cx="131" cy="117" rx="8" ry="5" fill="#ff7a8a" opacity="${f2(p.blush * .55)}"/>
    <path d="M97.5 111Q100 114 102.5 111" fill="none" stroke="${skinDark}" stroke-width="2" stroke-linecap="round"/>
    ${eye(-1, 0)}${eye(1, 1)}
    <path data-part="brow0" d="${browD(-1, p)}" fill="none" stroke="${browColor}" stroke-width="3.2" stroke-linecap="round"/>
    <path data-part="brow1" d="${browD(1, p)}" fill="none" stroke="${browColor}" stroke-width="3.2" stroke-linecap="round"/>
    <path data-part="mouth" d="${mouthD(p)}" fill="#5b2330" stroke="#5b2330" stroke-width="2.4" stroke-linejoin="round"/>
    <g fill="${L.hair}">${hair.front}</g>
    ${accessorySVG(L)}
  </g>
</svg>`;
}

// ------------------------------------------------------------------ picture avatars
// A persona can use an uploaded picture instead of the drawn face. image_frame {x, y, zoom}: the point of
// the picture (percent) shown in the centre of the big portrait, and how far to zoom in. Round icons
// zoom in further and aim a little higher, at the face.
const MOOD_EMOJI = { happy: "😊", laugh: "😂", love: "🥰", playful: "😏", surprised: "😮", sad: "😢",
                     concerned: "😟", thinking: "🤔" };

function pictureFrame(p, mode) {
  const f = { x: 50, y: 40, zoom: 2, ...(p.image_frame || {}) };
  return mode === "head"
    ? { x: f.x, y: Math.max(0, f.y - 12 / f.zoom), zoom: f.zoom * 1.8 }
    : f;
}

function pictureHTML(p, mode = "head") {
  const f = pictureFrame(p, mode);
  const url = String(p.image_url).replace(/[^\w\/?=.&-]/g, "");
  return `<div class="pic" data-part="pic"><img src="${url}" alt="" draggable="false"
    style="width:${f2(f.zoom * 100)}%;transform:translate(-${f2(f.x)}%,-${f2(f.y)}%)"></div>`;
}

// ------------------------------------------------------------------ mood guessing
const MOOD_RULES = [
  ["laugh", 3, /\b(?:ha(?:ha)+h?|lol+|lmao|rofl|hehe+)\b|😂|🤣|😆/giu],
  ["love", 3, /❤|♥|💕|💖|💗|🥰|😍|😘|\baw+\b|\bso sweet\b|\badorable\b|\blove (?:you|that|this|it)\b/giu],
  ["sad", 3, /😢|😭|💔|🥺|😔|😞|\boh no\b|\b(?:i'?m|i am) (?:so |really )?sorry\b|\bsorry to hear\b|\bthat sucks\b|\bheartbreaking\b|\bthat'?s (?:rough|tough|hard|awful|terrible)\b|\bhugs?\b/giu],
  ["surprised", 2, /😮|😲|🤯|😱|\b(?:wow|whoa|woah|omg|no way)\b|\bwait,? what\b|\?!/giu],
  ["playful", 2, /😏|😜|😉|😛|🙃|\b(?:jk|just kidding|kidding)\b/giu],
  ["thinking", 1.5, /🤔|\bhmm+\b|\bi wonder\b|\bnot sure\b|\bgood question\b/giu],
  ["happy", 1, /😊|😄|😁|😀|🙂|☺|🎉|✨|\b(?:yay|awesome|amazing|congrats|congratulations|glad|nice|excited|love|great|fun)\b/giu],
];

function detectMood(text) {
  if (!text) return "content";
  const scores = {};
  for (const [mood, weight, re] of MOOD_RULES) scores[mood] = (text.match(re) || []).length * weight;
  scores.happy += Math.min(3, (text.match(/!/g) || []).length) * .4;
  let best = "content", top = .99;
  for (const [mood, s] of Object.entries(scores)) if (s > top) { best = mood; top = s; }
  return best;
}

// ------------------------------------------------------------------ live face
const FACES = new Set();
const reducedMotion = window.matchMedia ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

class Face {
  constructor() {
    this.mounts = [];          // [{el, mode, refs}]
    this.look = null;
    this.key = "";
    this.resting = { ...EXPR_DEFAULTS };
    this.cur = { ...EXPR_DEFAULTS };
    this.speed = 1;
    this.activity = "idle";    // idle | listening | thinking | talking
    this.mood = "content";
    this.moodAt = 0;
    this.lastToken = -1e9;
    this.phase = 0;
    this.talkOpen = 0;
    this.rot = 0;
    this.blinkAt = -1e9;
    this.nextBlink = performance.now() + 1500;
    this.glance = [0, 0];
    this.glanceUntil = 0;
    this.nextGlance = performance.now() + 3000;
    this.last = 0;
    FACES.add(this);
  }

  mount(el, mode = "head") {
    const m = { el, mode, refs: null };
    this.mounts.push(m);
    if (this.look) this.render(m);
    return this;
  }

  // persona: {id, name, look, traits}. A look override (editor preview) can be passed separately.
  setPersona(p, look) {
    this.look = look || resolveLook(p);
    this.resting = restingParams(p);
    const energy = p && p.traits ? +p.traits.energy : 5;
    this.speed = .8 + .045 * (isNaN(energy) ? 5 : energy);
    this.picture = p && p.image_url ? { image_url: p.image_url, image_frame: p.image_frame } : null;
    const key = JSON.stringify([this.look, this.picture]);
    if (key !== this.key) { this.key = key; this.mounts.forEach(m => this.render(m)); }
  }

  render(m) {
    if (this.picture) {
      m.el.innerHTML = pictureHTML(this.picture, m.mode);
      m.refs = { pic: m.el.querySelector(".pic") };
      return;
    }
    m.el.innerHTML = faceSVG(this.look, { mode: m.mode, params: this.cur, live: true });
    const q = part => m.el.querySelector(`[data-part="${part}"]`);
    m.refs = {
      head: q("head"), headback: q("headback"), body: q("body"), mouth: q("mouth"),
      clip: [q("clip0"), q("clip1")], lid: [q("lid0"), q("lid1")], pupil: [q("pupil0"), q("pupil1")],
      eye: [q("eye0"), q("eye1")], squint: [q("squint0"), q("squint1")], brow: [q("brow0"), q("brow1")],
      blush: [q("blush0"), q("blush1")],
    };
  }

  setActivity(a) {
    if (a === this.activity) return;
    this.activity = a;
    if (a !== "talking") this.lastToken = -1e9;
  }

  setMood(mood) {
    if (!EXPRESSIONS[mood]) mood = "content";
    if (mood !== this.mood) this.moodAt = performance.now();
    this.mood = mood;
  }

  token() {  // a chunk of reply text arrived: keep the mouth moving
    this.activity = "talking";
    this.lastToken = performance.now();
  }

  voice(level) {  // spoken audio is playing: open the mouth with its loudness (0..1)
    this.activity = "talking";
    this.audioLevel = Math.max(0, Math.min(1, level));
    this.audioAt = performance.now();
  }

  target(now) {
    if (this.mood !== "content" && now - this.moodAt > 45000) this.mood = "content";
    if (this.activity === "thinking") {
      const t = { ...EXPR_DEFAULTS, ...EXPRESSIONS.thinking };
      t.lookX += Math.sin(now / 900) * .15;
      return t;
    }
    const t = { ...this.resting, ...EXPRESSIONS[this.mood] };
    if (this.activity === "listening") {
      t.lookX = -.6; t.lookY = .35; t.brow += .15;
    } else if (this.activity === "talking") {
      t.lookX = Math.sin(now / 1300) * .12; t.lookY = 0;
    } else {  // idle: an occasional glance around
      if (now > this.glanceUntil) {
        if (now > this.nextGlance) {
          this.glance = [(Math.random() - .5) * 1.2, (Math.random() - .6) * .6];
          this.glanceUntil = now + 700 + Math.random() * 1300;
          this.nextGlance = this.glanceUntil + 2500 + Math.random() * 5000;
        } else this.glance = [0, 0];
      }
      t.lookX += this.glance[0]; t.lookY += this.glance[1];
    }
    return t;
  }

  tick(now) {
    const dt = Math.min(.05, Math.max(0, (now - (this.last || now)) / 1000));
    this.last = now;
    const visible = this.mounts.filter(m => m.refs && m.el.isConnected && m.el.offsetParent !== null);
    if (!visible.length) return;

    const tg = this.target(now);
    const k = 1 - Math.exp(-dt * 9), kFast = 1 - Math.exp(-dt * 16);
    for (const key in tg) this.cur[key] += (tg[key] - this.cur[key]) * (key === "lookX" || key === "lookY" ? kFast : k);

    if (now >= this.nextBlink) {
      this.blinkAt = now;
      this.nextBlink = now + (Math.random() < .15 ? 260 : 2200 + Math.random() * 4200);
    }
    const bt = (now - this.blinkAt) / 140;
    const blink = bt >= 0 && bt < 1 ? Math.sin(bt * Math.PI) : 0;

    if (now - (this.audioAt || -1e9) < 160) {          // lip-sync to the voice that's playing
      this.talkOpen += (.04 + this.audioLevel * .95 - this.talkOpen) * kFast;
      this.phase += dt * 6;
    } else if (now - this.lastToken < 280) {
      this.phase += dt * 15 * this.speed;
      const s = .5 + .3 * Math.sin(this.phase) + .2 * Math.sin(this.phase * 2.7 + 1.3);
      this.talkOpen += (.1 + s * .6 - this.talkOpen) * kFast;
    } else {
      this.talkOpen += (0 - this.talkOpen) * kFast;
      if (this.activity === "talking" && now - this.lastToken > 1500) this.activity = "idle";
    }

    const motion = reducedMotion.matches ? .2 : 1, t = now / 1000;
    let dy = Math.sin(t * 1.7 * this.speed) * 1.3 * motion;
    let rotTarget = 0;
    if (this.activity === "thinking") rotTarget = 4;
    else if (this.activity === "listening") rotTarget = -3;
    else if (this.activity === "talking") rotTarget = Math.sin(this.phase * .23) * 1.6;
    if (this.mood === "sad") dy += 2;
    if (this.mood === "laugh" && now - this.moodAt < 1600) dy -= Math.abs(Math.sin(now / 85)) * 2.2;
    this.rot += (rotTarget * motion - this.rot) * k;

    if (this.picture) {  // a picture can't change expression, so it moves instead
      const scale = 1.06 + Math.sin(t * 1.7 * this.speed) * .008 * motion;
      const lift = dy * .35 - this.talkOpen * 1.6 * motion;
      const tr = `translateY(${f2(lift)}%) rotate(${f2(this.rot * .6)}deg) scale(${f2(scale * 1000) / 1000})`;
      for (const m of visible) m.refs.pic.style.transform = tr;
      return;
    }
    const p = { ...this.cur, open: Math.max(this.cur.open, this.talkOpen) };
    for (const m of visible) this.apply(m.refs, p, dy, blink);
  }

  apply(r, p, dy, blink) {
    const tr = `translate(0 ${f2(dy)}) rotate(${f2(this.rot)} 100 140)`;
    r.head.setAttribute("transform", tr);
    r.headback.setAttribute("transform", tr);
    r.body.setAttribute("transform", `translate(0 ${f2(dy * .45)})`);
    const sq = smooth(.5, .65, p.squint), wink = smooth(.3, .8, p.wink);
    for (let s = 0; s < 2; s++) {
      const side = s ? 1 : -1;
      const sqS = s ? Math.max(sq, wink) : sq;
      const open = Math.max(.06, p.eye * (1 - blink));
      r.clip[s].setAttribute("ry", f2(10 * open));
      r.lid[s].setAttribute("d", lidD(side, open));
      r.pupil[s].setAttribute("transform", `translate(${f2(p.lookX * 3)} ${f2(p.lookY * 2.6)})`);
      r.eye[s].setAttribute("opacity", f2(1 - sqS));
      r.squint[s].setAttribute("opacity", f2(sqS));
      r.brow[s].setAttribute("d", browD(side, p));
      r.blush[s].setAttribute("opacity", f2(p.blush * .55));
    }
    r.mouth.setAttribute("d", mouthD(p));
  }
}

(function loop(now) {
  for (const f of FACES) f.tick(now);
  requestAnimationFrame(loop);
})(performance.now());
