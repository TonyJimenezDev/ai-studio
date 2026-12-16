"""Football page: game film review. Folders of clips ("films") are indexed in place, each clip gets a small preview
copy + thumbnail, and every play gets review notes (is the player in it, what happened, rating, keep/skip, trim and
spotlight spot). Server side of static/football.js.

The original videos are only ever READ (ffprobe/ffmpeg input). Previews (720p H.264, browsers can't play camera
.MOV files with PCM audio) and thumbnails go to data/football/{proxies,thumbs}; notes to data/football/football.db.
Everything about the athlete stays in data/ (git-ignored). ffmpeg: tools/ffmpeg/bin (git-ignored) or config ffmpeg_dir.
"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import images
from .config import CONFIG, DATA_DIR, ROOT

FB_DIR = DATA_DIR / "football"
PROXY_DIR = FB_DIR / "proxies"
THUMB_DIR = FB_DIR / "thumbs"
DB_PATH = FB_DIR / "football.db"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".3gp", ".wmv", ".mpg", ".mpeg", ".webm"}
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0            # CREATE_NO_WINDOW
LOW_PRIORITY = 0x00004000 if sys.platform == "win32" else 0         # BELOW_NORMAL_PRIORITY_CLASS: games and other apps come first
PRESENT = ("", "yes", "no", "unsure")
KINDS = ("", "offense", "defense", "special", "warmup", "other")
KEEP = ("", "highlight", "training", "skip")
CAMERA_PREFIX = re.compile(r"^(PIC|IMG|VID|DSC|DSCF|MVI|MOV|GOPR|GX\d*|PXL|C)[_-]?\d+[_ -]*", re.I)

router = APIRouter(prefix="/api/football")
_db_lock = threading.RLock()
_db: sqlite3.Connection | None = None
_jobs: dict[str, dict] = {}          # collection id -> {"stage", "done", "total", "error", "started"}
_work_lock = threading.Lock()        # one indexing/preview job at a time (ffmpeg uses all CPU cores)
_stop = threading.Event()


# ------------------------------------------------------------------ storage

def db() -> sqlite3.Connection:
    global _db
    with _db_lock:
        if _db is None:
            FB_DIR.mkdir(parents=True, exist_ok=True)
            _db = sqlite3.connect(DB_PATH, check_same_thread=False)
            _db.row_factory = sqlite3.Row
            _db.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA foreign_keys=ON;
                PRAGMA secure_delete=ON;
                CREATE TABLE IF NOT EXISTS collections(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, folder TEXT NOT NULL, created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS clips(
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
                    path TEXT NOT NULL, name TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
                    recorded TEXT NOT NULL DEFAULT '', day TEXT NOT NULL DEFAULT '',
                    duration REAL NOT NULL DEFAULT 0, width INTEGER, height INTEGER, fps REAL,
                    size INTEGER NOT NULL DEFAULT 0, mtime REAL NOT NULL DEFAULT 0,
                    dup_of TEXT, missing INTEGER NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS idx_clips_col ON clips(collection_id, recorded, name);
                CREATE TABLE IF NOT EXISTS reviews(
                    clip_id TEXT PRIMARY KEY REFERENCES clips(id) ON DELETE CASCADE,
                    present TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT '', plays TEXT NOT NULL DEFAULT '[]',
                    rating INTEGER NOT NULL DEFAULT 0, keep TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
                    t_in REAL, t_out REAL, spot_t REAL, spot_x REAL, spot_y REAL,
                    moment_t REAL, moment_x REAL, moment_y REAL, updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS games(
                    collection_id TEXT NOT NULL REFERENCES collections(id) ON DELETE CASCADE, day TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '', PRIMARY KEY(collection_id, day));
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                """
            )
            _migrate(_db)
        return _db


def _migrate(c: sqlite3.Connection) -> None:
    """Key moments (2026-12-09). Before, a play had one mark: some were put at the snap (a spotlight), some on the big
    moment (the hit, the catch). A mark in the first 30 % of the play (its trim, else the clip) stays the spotlight;
    a later one becomes the key moment (zoomed slow-motion replay)."""
    cols = {r[1] for r in c.execute("PRAGMA table_info(reviews)")}
    if "moment_t" in cols:
        return
    c.executescript("""
        ALTER TABLE reviews ADD COLUMN moment_t REAL;
        ALTER TABLE reviews ADD COLUMN moment_x REAL;
        ALTER TABLE reviews ADD COLUMN moment_y REAL;
    """)
    rows = c.execute("""SELECT r.clip_id, r.spot_t, r.t_in, r.t_out, cl.duration FROM reviews r
                        JOIN clips cl ON cl.id=r.clip_id WHERE r.spot_t IS NOT NULL""").fetchall()
    for clip_id, t, a, b, dur in rows:
        a = a or 0.0
        b = b if b is not None else (dur or 0.0)
        if b > a and (t - a) / (b - a) > 0.3:
            c.execute("""UPDATE reviews SET moment_t=spot_t, moment_x=spot_x, moment_y=spot_y,
                         spot_t=NULL, spot_x=NULL, spot_y=NULL WHERE clip_id=?""", (clip_id,))
    c.commit()


def _q(sql: str, args=()) -> list[sqlite3.Row]:
    with _db_lock:
        return db().execute(sql, args).fetchall()


def _x(sql: str, args=()) -> None:
    with _db_lock:
        c = db()
        c.execute(sql, args)
        c.commit()


def clip_id(path: Path) -> str:
    return hashlib.sha1(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()[:16]


def tool(name: str) -> str | None:
    """ffmpeg / ffprobe: config ffmpeg_dir, else tools/ffmpeg/bin, else PATH."""
    exe = name + (".exe" if sys.platform == "win32" else "")
    for d in (CONFIG.get("ffmpeg_dir"), ROOT / "tools" / "ffmpeg" / "bin"):
        if d and (Path(d) / exe).is_file():
            return str(Path(d) / exe)
    return shutil.which(name)


def nice_label(stem: str) -> str:
    """'PIC_0107_GoodRead_QBStop' -> 'Good Read QB Stop'; plain camera names -> ''."""
    rest = CAMERA_PREFIX.sub("", stem, count=1) if CAMERA_PREFIX.match(stem) else ("" if re.fullmatch(r"[\d_ ()-]+", stem) else stem)
    rest = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", rest.replace("_", " ").replace("-", " "))
    return re.sub(r"\s+", " ", rest).strip()


# ------------------------------------------------------------------ ffmpeg helpers

def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                         creationflags=NO_WINDOW | LOW_PRIORITY)
    job = images._kill_with_us(p.pid)        # dies with AI Studio, however it exits
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
    finally:
        if job:
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(job))
    return subprocess.CompletedProcess(cmd, p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"))


def _ff_error(stderr: str, default: str) -> str:
    """Last ffmpeg message without its '[mov,mp4 @ 0000...]' prefix, e.g. 'moov atom not found'."""
    lines = [re.sub(r"^\[[^\]]*\]\s*", "", l).strip() for l in (stderr or "").splitlines()]
    lines = [l for l in lines if l]
    msg = lines[-1] if lines else default
    return {"moov atom not found": "the file is incomplete or damaged (moov atom not found)",
            "Invalid data found when processing input": "not a video ffmpeg can read"}.get(msg, msg)[:200]


def _ratio(s) -> float | None:
    try:
        a, b = str(s).split("/")
        return round(float(a) / float(b), 3) if float(b) else None
    except (ValueError, TypeError):
        return None


def _when(tags: dict, path: Path) -> str:
    raw = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or ""
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)[T ](\d\d:\d\d:\d\d)", raw)
    if m and int(m.group(1)) > 1990:       # phones sometimes write 1970 or nothing
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}"
    return name_date(path.stem) or datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")


def name_date(stem: str) -> str:
    """Date (+ time) from file names like VID-20250101-WA0001, PXL_20250101_120000000,
    'WhatsApp Video 2025-01-01 at 1.00.00 PM'. WhatsApp removes the recording time from the file itself."""
    m = re.search(r"(?<!\d)(20\d\d)[-_]?(0[1-9]|1[0-2])[-_]?(0[1-9]|[12]\d|3[01])(?!\d{3})"
                  r"(?:[-_ ](?:at )?(\d{1,2})[._:]?(\d\d)[._:]?(\d\d)(?:\d*)\s*([AP]M)?)?", stem, re.I)
    if not m:
        return ""
    y, mo, d, hh, mm, ss, ampm = m.groups()
    h = int(hh) if hh else 0
    if ampm and ampm.upper() == "PM" and h < 12:
        h += 12
    if ampm and ampm.upper() == "AM" and h == 12:
        h = 0
    if h > 23 or (mm and int(mm) > 59) or (ss and int(ss) > 59):
        h, mm, ss = 0, None, None
    return f"{y}-{mo}-{d} {h:02d}:{mm or '00'}:{ss or '00'}"


def probe(path: Path) -> dict:
    exe = tool("ffprobe")
    if not exe:
        raise RuntimeError("ffprobe not found (tools/ffmpeg/bin)")
    r = _run([exe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    j = json.loads(r.stdout or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise RuntimeError(_ff_error(r.stderr, "no video in this file"))
    fmt = j.get("format", {})
    rot = 0
    for sd in v.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    rot = rot or int((v.get("tags") or {}).get("rotate", 0) or 0)
    w, h = v.get("width"), v.get("height")
    if abs(rot) in (90, 270):
        w, h = h, w
    tags = {**(fmt.get("tags") or {}), **(v.get("tags") or {})}
    return {"duration": float(fmt.get("duration") or v.get("duration") or 0), "width": w, "height": h,
            "fps": _ratio(v.get("avg_frame_rate")), "recorded": _when(tags, path)}


def proxy_path(cid: str) -> Path:
    return PROXY_DIR / f"{cid}.mp4"


def thumb_path(cid: str) -> Path:
    return THUMB_DIR / f"{cid}.jpg"


def make_preview(src: Path, cid: str, duration: float) -> None:
    """720p H.264 + AAC copy for the browser (keyframe every 0.5 s for quick seeking, frame rate kept for slow motion)."""
    exe = tool("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg not found (tools/ffmpeg/bin)")
    PROXY_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    out, tmp = proxy_path(cid), PROXY_DIR / f"{cid}.tmp.mp4"
    scale = "scale='if(gte(iw,ih),-2,min(720,iw))':'if(gte(iw,ih),min(720,ih),-2)'"   # short side 720 (portrait too)
    r = _run([exe, "-hide_banner", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
              "-vf", scale, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
              "-g", "30", "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(tmp)],
             timeout=duration * 6 + 120)
    if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(_ff_error(r.stderr, "ffmpeg failed"))
    os.replace(tmp, out)
    r = _run([exe, "-hide_banner", "-v", "error", "-y", "-ss", f"{max(0.0, duration * 0.35):.2f}", "-i", str(out),
              "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "4", str(thumb_path(cid))], 60)
    if r.returncode != 0:
        thumb_path(cid).unlink(missing_ok=True)


# ------------------------------------------------------------------ indexing + preview job

def _videos(folder: Path) -> list[Path]:
    found = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        found += [Path(dirpath) / f for f in sorted(filenames) if Path(f).suffix.lower() in VIDEO_EXT]
    return found


def index_collection(col_id: str, progress=lambda done, total: None) -> dict:
    row = _q("SELECT folder FROM collections WHERE id=?", (col_id,))
    if not row:
        raise KeyError(col_id)
    folder = Path(row[0]["folder"])
    files = _videos(folder)
    known = {r["id"]: r for r in _q("SELECT id, size, mtime FROM clips WHERE collection_id=?", (col_id,))}
    seen, added = set(), 0
    for i, f in enumerate(files):
        if _stop.is_set():
            break
        progress(i, len(files))
        cid = clip_id(f)
        seen.add(cid)
        st = f.stat()
        old = known.get(cid)
        if old and old["size"] == st.st_size and abs(old["mtime"] - st.st_mtime) < 2:
            _x("UPDATE clips SET missing=0 WHERE id=?", (cid,))
            continue
        try:
            info, err = probe(f), ""
        except Exception as e:      # unreadable file: listed with the error, never fatal
            info, err = {"duration": 0, "width": None, "height": None, "fps": None,
                         "recorded": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")}, str(e)
        if old:                     # file changed: old preview is stale
            proxy_path(cid).unlink(missing_ok=True)
            thumb_path(cid).unlink(missing_ok=True)
        _x("""INSERT INTO clips(id, collection_id, path, name, label, recorded, day, duration, width, height, fps,
                                size, mtime, missing, error)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)
              ON CONFLICT(id) DO UPDATE SET path=excluded.path, name=excluded.name, label=excluded.label,
                recorded=excluded.recorded, day=excluded.day, duration=excluded.duration, width=excluded.width,
                height=excluded.height, fps=excluded.fps, size=excluded.size, mtime=excluded.mtime, missing=0,
                error=excluded.error""",
           (cid, col_id, str(f), f.name, nice_label(f.stem), info["recorded"], info["recorded"][:10], info["duration"],
            info["width"], info["height"], info["fps"], st.st_size, st.st_mtime, err))
        added += 1
    if not _stop.is_set():
        for cid in set(known) - seen:
            _x("UPDATE clips SET missing=1 WHERE id=?", (cid,))
    _mark_duplicates(col_id)
    progress(len(files), len(files))
    return {"files": len(files), "new_or_changed": added, "missing": len(set(known) - seen)}


def _mark_duplicates(col_id: str) -> None:
    """Same size + same length = the same recording saved twice (e.g. a renamed copy). Keep the named one."""
    rows = _q("SELECT id, name, label, size, duration FROM clips WHERE collection_id=? AND missing=0", (col_id,))
    groups: dict = {}
    for r in rows:
        groups.setdefault((r["size"], round(r["duration"], 1)), []).append(r)
    with _db_lock:
        c = db()
        c.execute("UPDATE clips SET dup_of=NULL WHERE collection_id=?", (col_id,))
        for g in groups.values():
            if len(g) > 1 and g[0]["size"]:
                keep = sorted(g, key=lambda r: (not r["label"], r["name"]))[0]
                for r in g:
                    if r["id"] != keep["id"]:
                        c.execute("UPDATE clips SET dup_of=? WHERE id=?", (keep["id"], r["id"]))
        c.commit()


def _job(col_id: str) -> None:
    st = _jobs[col_id]
    try:
        with _work_lock:
            st["stage"] = "index"
            index_collection(col_id, lambda d, t: st.update(done=d, total=t))
            todo = [r for r in _q("""SELECT id, path, duration FROM clips WHERE collection_id=? AND missing=0
                                       AND dup_of IS NULL AND error='' ORDER BY recorded, name""", (col_id,))
                    if not proxy_path(r["id"]).exists()]
            st.update(stage="previews", done=0, total=len(todo))
            for i, r in enumerate(todo):
                if _stop.is_set():
                    break
                try:
                    make_preview(Path(r["path"]), r["id"], r["duration"])
                except Exception as e:
                    _x("UPDATE clips SET error=? WHERE id=?", (f"preview: {e}"[:300], r["id"]))
                st["done"] = i + 1
        st["stage"] = "done"
    except Exception as e:
        st.update(stage="error", error=str(e)[:300])
    finally:
        st["finished"] = time.time()


def start_job(col_id: str) -> dict:
    cur = _jobs.get(col_id)
    if cur and cur["stage"] in ("queued", "index", "previews"):
        return cur
    _jobs[col_id] = st = {"stage": "queued", "done": 0, "total": 0, "error": "", "started": time.time()}
    threading.Thread(target=_job, args=(col_id,), daemon=True, name=f"football-{col_id}").start()
    return st


def shutdown() -> None:
    _stop.set()


# ------------------------------------------------------------------ views

def _review(r: sqlite3.Row | None) -> dict:
    if r is None:
        return {"present": "", "kind": "", "plays": [], "rating": 0, "keep": "", "notes": "", "t_in": None,
                "t_out": None, "spot_t": None, "spot_x": None, "spot_y": None, "moment_t": None, "moment_x": None,
                "moment_y": None, "updated_at": None}
    d = dict(r)
    d.pop("clip_id", None)
    try:
        d["plays"] = json.loads(d["plays"] or "[]")
    except ValueError:
        d["plays"] = []
    return d


def collection_summary(col: sqlite3.Row) -> dict:
    cid = col["id"]
    counts = _q("""SELECT COUNT(*) n,
                          SUM(CASE WHEN r.updated_at IS NOT NULL AND (r.present<>'' OR r.keep<>'') THEN 1 ELSE 0 END) reviewed,
                          SUM(CASE WHEN r.keep='highlight' THEN 1 ELSE 0 END) highlights
                   FROM clips c LEFT JOIN reviews r ON r.clip_id=c.id
                   WHERE c.collection_id=? AND c.missing=0 AND c.dup_of IS NULL""", (cid,))[0]
    ids = [r["id"] for r in _q("SELECT id FROM clips WHERE collection_id=? AND missing=0 AND dup_of IS NULL", (cid,))]
    return {"id": cid, "name": col["name"], "folder": col["folder"], "clips": counts["n"] or 0,
            "reviewed": counts["reviewed"] or 0, "highlights": counts["highlights"] or 0,
            "previews": sum(1 for i in ids if proxy_path(i).exists()), "job": _jobs.get(cid)}


def get_player() -> dict:
    r = _q("SELECT value FROM settings WHERE key='player'")
    try:
        return json.loads(r[0]["value"]) if r else {"name": "", "number": ""}
    except ValueError:
        return {"name": "", "number": ""}


# ------------------------------------------------------------------ routes

class NewCollection(BaseModel):
    name: str = ""
    folder: str


class Player(BaseModel):
    name: str = ""
    number: str = ""


class Game(BaseModel):
    title: str = ""


class Review(BaseModel):
    present: str = ""
    kind: str = ""
    plays: list[str] = []
    rating: int = 0
    keep: str = ""
    notes: str = ""
    t_in: float | None = None
    t_out: float | None = None
    spot_t: float | None = None
    spot_x: float | None = None
    spot_y: float | None = None
    moment_t: float | None = None
    moment_x: float | None = None
    moment_y: float | None = None


@router.get("/info")
def info():
    return {"ffmpeg": bool(tool("ffmpeg") and tool("ffprobe")), "player": get_player()}


@router.put("/player")
def set_player(p: Player):
    v = {"name": p.name.strip()[:60], "number": re.sub(r"\D", "", p.number)[:3]}
    _x("INSERT INTO settings(key, value) VALUES('player', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
       (json.dumps(v),))
    return v


@router.get("/collections")
def list_collections():
    return [collection_summary(c) for c in _q("SELECT * FROM collections ORDER BY created_at")]


@router.post("/collections")
def add_collection(body: NewCollection):
    folder = Path(body.folder.strip().strip('"')).expanduser()
    if not folder.is_dir():
        raise HTTPException(400, f"Folder not found: {folder}")
    folder = folder.resolve()
    if not tool("ffprobe"):
        raise HTTPException(500, "ffmpeg is missing (tools/ffmpeg/bin)")
    dup = _q("SELECT * FROM collections WHERE lower(folder)=lower(?)", (str(folder),))
    if dup:
        return collection_summary(dup[0])
    cid = hashlib.sha1(f"{folder}|{time.time()}".encode()).hexdigest()[:12]
    _x("INSERT INTO collections(id, name, folder, created_at) VALUES(?,?,?,?)",
       (cid, (body.name.strip() or folder.name)[:80], str(folder), time.time()))
    start_job(cid)
    return collection_summary(_q("SELECT * FROM collections WHERE id=?", (cid,))[0])


@router.post("/collections/{cid}/rescan")
def rescan(cid: str):
    if not _q("SELECT 1 FROM collections WHERE id=?", (cid,)):
        raise HTTPException(404, "No such film")
    return start_job(cid)


@router.delete("/collections/{cid}")
def delete_collection(cid: str):
    """Forgets the film: notes, previews and thumbnails. The video files themselves are never touched."""
    job = _jobs.get(cid)
    if job and job["stage"] in ("queued", "index", "previews"):
        raise HTTPException(409, "Still preparing this film; try again when it's done")
    ids = [r["id"] for r in _q("SELECT id FROM clips WHERE collection_id=?", (cid,))]
    _x("DELETE FROM collections WHERE id=?", (cid,))
    for i in ids:
        proxy_path(i).unlink(missing_ok=True)
        thumb_path(i).unlink(missing_ok=True)
    _jobs.pop(cid, None)
    with _db_lock:   # deleted notes are overwritten (secure_delete); also empty the journal's old copies
        try:
            db().execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
    return {"ok": True, "forgot": len(ids)}


@router.get("/collections/{cid}")
def get_collection(cid: str):
    col = _q("SELECT * FROM collections WHERE id=?", (cid,))
    if not col:
        raise HTTPException(404, "No such film")
    reviews = {r["clip_id"]: r for r in _q(
        "SELECT r.* FROM reviews r JOIN clips c ON c.id=r.clip_id WHERE c.collection_id=?", (cid,))}
    clips = []
    for c in _q("""SELECT * FROM clips WHERE collection_id=? AND missing=0 AND dup_of IS NULL
                   ORDER BY recorded, name""", (cid,)):
        d = {k: c[k] for k in ("id", "name", "label", "recorded", "day", "duration", "width", "height", "fps", "error")}
        d["preview"] = proxy_path(c["id"]).exists()
        d["thumb"] = thumb_path(c["id"]).exists()
        d["review"] = _review(reviews.get(c["id"]))
        clips.append(d)
    games = {r["day"]: r["title"] for r in _q("SELECT day, title FROM games WHERE collection_id=?", (cid,))}
    dups = _q("SELECT COUNT(*) n FROM clips WHERE collection_id=? AND dup_of IS NOT NULL AND missing=0", (cid,))[0]["n"]
    return {**collection_summary(col[0]), "games": games, "items": clips, "duplicates": dups}


@router.put("/collections/{cid}/games/{day}")
def set_game(cid: str, day: str, body: Game):
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", day) or not _q("SELECT 1 FROM collections WHERE id=?", (cid,)):
        raise HTTPException(404, "No such game day")
    _x("""INSERT INTO games(collection_id, day, title) VALUES(?,?,?)
          ON CONFLICT(collection_id, day) DO UPDATE SET title=excluded.title""", (cid, day, body.title.strip()[:120]))
    return {"day": day, "title": body.title.strip()[:120]}


@router.put("/clips/{cid}/review")
def save_review(cid: str, r: Review):
    if not _q("SELECT 1 FROM clips WHERE id=?", (cid,)):
        raise HTTPException(404, "No such clip")
    if r.present not in PRESENT or r.kind not in KINDS or r.keep not in KEEP:
        raise HTTPException(400, "Unknown choice")
    plays = [p.strip()[:40] for p in r.plays if p.strip()][:20]
    if any(v is not None and not 0 <= v <= 1 for v in (r.spot_x, r.spot_y, r.moment_x, r.moment_y)):
        raise HTTPException(400, "Spot must be inside the picture")
    _x("""INSERT INTO reviews(clip_id, present, kind, plays, rating, keep, notes, t_in, t_out, spot_t, spot_x, spot_y,
                              moment_t, moment_x, moment_y, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(clip_id) DO UPDATE SET present=excluded.present, kind=excluded.kind, plays=excluded.plays,
            rating=excluded.rating, keep=excluded.keep, notes=excluded.notes, t_in=excluded.t_in, t_out=excluded.t_out,
            spot_t=excluded.spot_t, spot_x=excluded.spot_x, spot_y=excluded.spot_y, moment_t=excluded.moment_t,
            moment_x=excluded.moment_x, moment_y=excluded.moment_y, updated_at=excluded.updated_at""",
       (cid, r.present, r.kind, json.dumps(plays), max(0, min(5, r.rating)), r.keep, r.notes[:4000],
        r.t_in, r.t_out, r.spot_t, r.spot_x, r.spot_y, r.moment_t, r.moment_x, r.moment_y, time.time()))
    return _review(_q("SELECT * FROM reviews WHERE clip_id=?", (cid,))[0])


@router.get("/clips/{cid}/video")
def clip_video(cid: str):
    p = proxy_path(cid)
    if not re.fullmatch(r"[0-9a-f]{16}", cid) or not p.exists():
        raise HTTPException(404, "Preview not ready yet")
    return FileResponse(p, media_type="video/mp4", headers={"Cache-Control": "no-cache"})


@router.get("/clips/{cid}/thumb")
def clip_thumb(cid: str):
    p = thumb_path(cid)
    if not re.fullmatch(r"[0-9a-f]{16}", cid) or not p.exists():
        raise HTTPException(404, "No thumbnail yet")
    return FileResponse(p, media_type="image/jpeg")
