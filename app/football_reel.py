"""Highlight reel renderer for the Football page. Builds one MP4 from reviewed plays with ffmpeg:

  title card → per play: the action (from its trim), a 1-second freeze with a spotlight at the snap (or, without a
  spotlight, a ring around the player at the key moment), a caption, and an optional zoomed slow-motion replay of the
  key moment → end card.

Marks are fractions of the displayed source frame (0..1), as the review page stores them. The original videos are only
read. Every part is encoded with the same settings and joined without re-encoding; a silent stereo track is added so
every player and upload site accepts the file. Pictures (cards, rings, captions) are drawn with Pillow using the
bundled fonts.
"""
import math
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import football
from .config import CACHE_DIR, STATIC_DIR

FONT_BOLD = STATIC_DIR / "fonts" / "SpaceGrotesk.ttf"
FONT_TEXT = STATIC_DIR / "fonts" / "Inter.ttf"
RATE = "60000/1001"


@dataclass
class Play:
    path: str
    duration: float
    t_in: float | None = None
    t_out: float | None = None
    spot: tuple[float, float, float] | None = None        # (time, x, y)
    moment: tuple[float, float, float] | None = None      # (time, x, y)
    caption: str = ""                                      # e.g. "INTERCEPTION"
    subcaption: str = ""                                   # e.g. "JV · OCT 12, 2026"
    replay: bool = False
    number: str = ""                                       # jersey number shown over the ring
    crop: tuple[int, int, int, int] | None = None          # (x, y, w, h) of the displayed source to use first
    source_size: tuple[int, int] = (1920, 1080)            # displayed size (after rotation)
    fit: bool | None = None    # keep the whole picture + blurred fill; None = only when the shape differs from the reel


@dataclass
class Style:
    size: tuple[int, int] = (1920, 1080)
    navy: tuple = (12, 27, 54)
    gold: tuple = (242, 182, 50)
    ring: tuple = (255, 210, 63)
    freeze_s: float = 1.1
    replay_before: float = 1.3
    replay_after: float = 1.0
    replay_speed: float = 0.4
    zoom: float = 2.0
    caption_s: float = 2.6
    crf: int = 18
    extra: dict = field(default_factory=dict)


# ------------------------------------------------------------------ drawing

def _font(path: Path, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(path), size)
    if weight:
        try:                       # variable fonts: set the weight axis, keep the others (e.g. optical size) at default
            axes = f.get_variation_axes()
            f.set_variation_by_axes([weight if str(a.get("name", b"")).lower().find("weight") >= 0 else a["default"]
                                     for a in axes])
        except (OSError, AttributeError, ValueError):
            pass
    return f


def _ring(d: ImageDraw.ImageDraw, x: float, y: float, r: float, number: str, st: Style, arrow: bool = True):
    for w, col in ((12, (0, 0, 0, 110)), (6, st.ring + (255,))):
        d.ellipse([x - r, y - r, x + r, y + r], outline=col, width=w)
        if arrow:
            d.line([x, y - r - 70, x, y - r - 14], fill=col, width=w)
            d.line([x - 18, y - r - 34, x, y - r - 12, x + 18, y - r - 34], fill=col, width=w, joint="curve")
    if arrow and number:
        d.text((x, y - r - 96), f"#{number}", font=_font(FONT_BOLD, 44, 700), fill=st.ring + (255,), anchor="mm",
               stroke_width=4, stroke_fill=(0, 0, 0, 170))


def spotlight_png(path: Path, x: float, y: float, number: str, st: Style, dim: bool = True) -> None:
    W, H = st.size
    r = H * 0.075
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if dim:
        mask = Image.new("L", (W, H), 120)                       # darken everything except a soft circle
        ImageDraw.Draw(mask).ellipse([x - r * 1.25, y - r * 1.25, x + r * 1.25, y + r * 1.25], fill=0)
        mask = mask.filter(ImageFilter.GaussianBlur(14))
        im.paste((0, 0, 0, 255), (0, 0), mask)
    _ring(ImageDraw.Draw(im), x, y, r, number, st)
    im.save(path)


def tag_png(path: Path, text: str, st: Style) -> None:
    W, H = st.size
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f = _font(FONT_BOLD, 40, 700)
    w = d.textlength(text, font=f)
    d.rounded_rectangle([48, 44, 48 + w + 44, 44 + 66], radius=10, fill=st.gold + (235,))
    d.text((48 + 22, 44 + 33), text, font=f, fill=st.navy + (255,), anchor="lm")
    im.save(path)


def caption_png(path: Path, caption: str, sub: str, st: Style) -> None:
    W, H = st.size
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    f1, f2 = _font(FONT_BOLD, 50, 700), _font(FONT_TEXT, 30, 600)
    w = max(d.textlength(caption, font=f1), d.textlength(sub, font=f2)) + 70
    x0, y1 = 48, H - 60
    y0 = y1 - (128 if sub else 84)
    d.rounded_rectangle([x0, y0, x0 + w, y1], radius=12, fill=st.navy + (225,))
    d.rectangle([x0, y0, x0 + 10, y1], fill=st.gold + (255,))
    d.text((x0 + 36, y0 + 18), caption, font=f1, fill=(255, 255, 255, 255))
    if sub:
        d.text((x0 + 38, y0 + 82), sub, font=f2, fill=st.gold + (255,))
    im.save(path)


def card_png(path: Path, lines: list[tuple[str, int, str]], st: Style) -> None:
    """lines: (text, size, 'bold'|'text'|'gold')"""
    W, H = st.size
    im = Image.new("RGB", (W, H), st.navy)
    d = ImageDraw.Draw(im)
    for i in range(H):                                          # soft vertical gradient
        k = i / H
        d.line([(0, i), (W, i)], fill=tuple(int(c * (1.15 - 0.35 * k)) for c in st.navy))
    d.rectangle([0, H - 14, W, H], fill=st.gold)
    total = sum(int(s * 1.35) for _, s, _ in lines)
    y = (H - total) / 2
    for text, size, kind in lines:
        f = _font(FONT_BOLD if kind != "text" else FONT_TEXT, size, 700 if kind != "text" else 500)
        col = st.gold if kind == "gold" else (255, 255, 255)
        d.text((W / 2, y + size * 0.675), text, font=f, fill=col, anchor="mm")
        y += int(size * 1.35)
    im.save(path)


# ------------------------------------------------------------------ ffmpeg

def _ff(args: list[str], timeout: float = 600) -> None:
    exe = football.tool("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg not found")
    r = football._run([exe, "-hide_banner", "-v", "error", "-y", *args], timeout)
    if r.returncode != 0:
        raise RuntimeError(football._ff_error(r.stderr, "ffmpeg failed"))


def _enc(st: Style) -> list[str]:
    return ["-an", "-c:v", "libx264", "-preset", "medium", "-crf", str(st.crf), "-pix_fmt", "yuv420p",
            "-r", RATE, "-g", "60", "-video_track_timescale", "60000"]


def render_card(png: Path, out: Path, seconds: float, st: Style) -> None:
    fade = min(0.4, seconds / 4)
    _ff(["-loop", "1", "-t", f"{seconds:.3f}", "-framerate", RATE, "-i", str(png),
         "-vf", f"fade=in:st=0:d={fade},fade=out:st={seconds - fade:.3f}:d={fade},format=yuv420p", *_enc(st), str(out)])


def _area(p: Play) -> tuple[int, int, int, int]:
    """The part of the displayed source that is used: (x, y, w, h)."""
    return p.crop or (0, 0, p.source_size[0], p.source_size[1])


def _fits(p: Play, st: Style) -> bool:
    if p.fit is not None:
        return p.fit
    _, _, cw, ch = _area(p)
    return abs(cw / ch - st.size[0] / st.size[1]) > 0.02


def _placement(p: Play, st: Style) -> tuple[float, float, float, float]:
    """Where the used area lands in the reel frame: (x, y, w, h)."""
    W, H = st.size
    _, _, cw, ch = _area(p)
    if not _fits(p, st):
        return 0.0, 0.0, float(W), float(H)
    k = min(W / cw, H / ch)
    fw, fh = round(cw * k / 2) * 2, round(ch * k / 2) * 2
    return (W - fw) / 2, (H - fh) / 2, fw, fh


def _norm(p: Play, st: Style, label: str) -> list[str]:
    """Filter chains that turn the source into the reel's frame as [label]: optional crop, then either a plain scale
    (same shape) or the whole picture centred on a blurred, darkened copy of itself (other shapes)."""
    W, H = st.size
    pre = f"crop={p.crop[2]}:{p.crop[3]}:{p.crop[0]}:{p.crop[1]}," if p.crop else ""
    if not _fits(p, st):
        return [f"[0:v]{pre}scale={W}:{H}:flags=lanczos,setsar=1[{label}]"]
    ox, oy, fw, fh = _placement(p, st)
    return [f"[0:v]{pre}split=2[nb][nf]",
            f"[nb]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=28,eq=brightness=-0.12[nbb]",
            f"[nf]scale={fw}:{fh}:flags=lanczos[nff]",
            f"[nbb][nff]overlay={ox:.0f}:{oy:.0f},setsar=1[{label}]"]


def _to_frame(p: Play, x: float, y: float, st: Style) -> tuple[float, float]:
    """Mark (fractions of the displayed source) -> pixel in the reel frame."""
    sw, sh = p.source_size
    cx, cy, cw, ch = _area(p)
    ox, oy, fw, fh = _placement(p, st)
    return ox + (x * sw - cx) / cw * fw, oy + (y * sh - cy) / ch * fh


def render_play(p: Play, out: Path, work: Path, st: Style) -> float:
    """One play -> out (video only). Returns its length in seconds."""
    W, H = st.size
    dur = p.duration
    first = p.spot[0] if p.spot else (p.moment[0] if p.moment else 0.0)
    s = p.t_in if p.t_in is not None else max(0.0, first - (1.0 if p.spot else 5.0))
    e = p.t_out if p.t_out is not None else dur            # untrimmed plays run to the end of the clip
    s, e = max(0.0, min(s, dur - 0.2)), max(min(e, dur), s + 0.2)
    inputs = ["-i", p.path]
    parts, chains, n = [], [], 1

    def png_input(path: Path):
        nonlocal n
        inputs.extend(["-loop", "1", "-framerate", RATE, "-i", str(path)])
        n += 1
        return f"[{n - 1}:v]"

    cap = png_input(work / "caption.png") if p.caption else None
    if p.caption:
        caption_png(work / "caption.png", p.caption, p.subcaption, st)
    splits = 3 if (p.replay and p.moment) else 2
    chains += _norm(p, st, "nrm")
    chains.append(f"[nrm]split={splits}" + "".join(f"[v{i}]" for i in range(splits)))
    length = 0.0
    if p.spot and s - 0.05 <= p.spot[0] < e - 0.1:
        tf = max(p.spot[0], s + 0.05)                          # a spotlight on the first frame is fine
        x, y = _to_frame(p, p.spot[1], p.spot[2], st)
        spotlight_png(work / "spot.png", x, y, p.number, st)
        sp = png_input(work / "spot.png")
        a = tf - s
        chains.append(f"[v0]trim=start={s:.3f}:end={tf:.3f},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={st.freeze_s}[a0]")
        chains.append(f"[a0]{sp}overlay=0:0:enable='gte(t,{a:.3f})':shortest=1[a1]")
        last = "a1"
        if cap:
            chains.append(f"[a1]{cap}overlay=0:0:enable='lt(t,{st.caption_s})':shortest=1[a2]")
            last = "a2"
        chains.append(f"[v1]trim=start={tf:.3f}:end={e:.3f},setpts=PTS-STARTPTS[b0]")
        blast = "b0"
        if p.moment and not p.replay and tf < p.moment[0] < e:   # no replay: ring at the key moment, at normal speed
            mx, my = _to_frame(p, p.moment[1], p.moment[2], st)
            spotlight_png(work / "ring.png", mx, my, p.number, st, dim=False)
            rg = png_input(work / "ring.png")
            m = p.moment[0] - tf
            chains.append(f"[b0]{rg}overlay=0:0:enable='between(t,{max(0, m - 0.7):.3f},{m + 0.25:.3f})':shortest=1[b1]")
            blast = "b1"
        parts += [f"[{last}]", f"[{blast}]"]
        length += a + st.freeze_s + (e - tf)
    else:
        chains.append(f"[v0]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[a0]")
        last = "a0"
        if p.moment and s < p.moment[0] < e:                    # no spotlight: ring around the player at the key moment
            x, y = _to_frame(p, p.moment[1], p.moment[2], st)
            spotlight_png(work / "ring.png", x, y, p.number, st, dim=False)
            rg = png_input(work / "ring.png")
            m = p.moment[0] - s
            chains.append(f"[a0]{rg}overlay=0:0:enable='between(t,{max(0, m - 0.7):.3f},{m + 0.25:.3f})':shortest=1[a1]")
            last = "a1"
        if cap:
            chains.append(f"[{last}]{cap}overlay=0:0:enable='lt(t,{st.caption_s})':shortest=1[a2]")
            last = "a2"
        chains.append("[v1]nullsink")
        parts.append(f"[{last}]")
        length += e - s
    if p.replay and p.moment:
        mt, mx, my = p.moment
        rs, re_ = max(0.0, mt - st.replay_before), min(dur, mt + st.replay_after)
        px, py = _to_frame(p, mx, my, st)
        cw, ch = W / st.zoom, H / st.zoom
        cx, cy = min(max(px - cw / 2, 0), W - cw), min(max(py - ch / 2, 0), H - ch)
        rx, ry = (px - cx) * st.zoom, (py - cy) * st.zoom
        k = 1 / st.replay_speed
        spotlight_png(work / "rring.png", rx, ry, p.number, st, dim=False)
        tag_png(work / "rtag.png", "REPLAY", st)
        rr, rt = png_input(work / "rring.png"), png_input(work / "rtag.png")
        hit = (mt - rs) * k
        chains.append(f"[v{splits - 1}]trim=start={rs:.3f}:end={re_:.3f},setpts=(PTS-STARTPTS)*{k:.4f},"
                      f"crop={int(cw)}:{int(ch)}:{int(cx)}:{int(cy)},scale={W}:{H}:flags=lanczos,"
                      f"unsharp=5:5:0.6,setsar=1[r0]")
        chains.append(f"[r0]{rt}overlay=0:0:shortest=1[r1]")
        chains.append(f"[r1]{rr}overlay=0:0:enable='between(t,{max(0, hit - 0.9):.3f},{hit + 0.6:.3f})':shortest=1[r2]")
        parts.append("[r2]")
        length += (re_ - rs) * k
    chains.append("".join(parts) + f"concat=n={len(parts)}:v=1:a=0,fps={RATE},format=yuv420p[out]")
    _ff([*inputs, "-filter_complex", ";".join(chains), "-map", "[out]", *_enc(st), str(out)],
        timeout=max(300, length * 40))
    return length


def build(plays: list[Play], out: Path, title: list | None, end: list | None, st: Style | None = None,
          on_progress=lambda done, total: None) -> dict:
    st = st or Style()
    out = Path(out)
    work = CACHE_DIR / "reel_parts" / out.stem          # pieces on the fast drive; only the finished file goes to out
    out.parent.mkdir(parents=True, exist_ok=True)
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    segs, total = [], 0.0
    steps = len(plays) + (1 if title else 0) + (1 if end else 0)
    done = 0
    if title:
        card_png(work / "title.png", title, st)
        render_card(work / "title.png", work / "000_title.mp4", 3.5, st)
        segs.append(work / "000_title.mp4")
        total += 3.5
        done += 1
        on_progress(done, steps)
    for i, p in enumerate(plays, 1):
        pw = work / f"p{i:02d}"
        pw.mkdir()
        seg = work / f"{i:03d}_play.mp4"
        total += render_play(p, seg, pw, st)
        segs.append(seg)
        done += 1
        on_progress(done, steps)
    if end:
        card_png(work / "end.png", end, st)
        render_card(work / "end.png", work / "999_end.mp4", 4.5, st)
        segs.append(work / "999_end.mp4")
        total += 4.5
        done += 1
        on_progress(done, steps)
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{s.as_posix()}'\n" for s in segs), encoding="utf-8")
    _ff(["-f", "concat", "-safe", "0", "-i", str(lst), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
         "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
         "-movflags", "+faststart", str(out)])
    shutil.rmtree(work, ignore_errors=True)
    return {"file": str(out), "seconds": round(total, 1), "plays": len(plays)}


# ------------------------------------------------------------------ vertical shorts (YouTube Shorts, X, Reels)

SHORT_SIZE = (1080, 1920)
SHORT_BAND_Y = 640


def _lines(d: ImageDraw.ImageDraw, lines: list, cx: float, y: float, st: Style) -> float:
    for text, size, kind in lines:
        if text:
            f = _font(FONT_BOLD if kind != "text" else FONT_TEXT, size, 700 if kind != "text" else 560)
            col = st.gold if kind == "gold" else (255, 255, 255)
            d.text((cx, y + size * 0.6), text, font=f, fill=col + (255,), anchor="mm",
                   stroke_width=4, stroke_fill=(0, 0, 0, 150))
        y += int(size * 1.3)
    return y


def _height(lines: list) -> int:
    return sum(int(s * 1.3) for _, s, _ in lines)


def short_overlay_png(path: Path, hook: list, sub: list, footer: list, band: tuple[int, int], st: Style) -> None:
    """Text of a vertical short: the hook at the top, an optional line just above the video band (e.g. the date of
    this play), the name block below the band. The band itself stays clear."""
    W, H = SHORT_SIZE
    y0, y1 = band
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    room = y0 - (_height(sub) + 40 if sub else 0)
    _lines(d, hook, W / 2, max(80, (room - _height(hook)) / 2), st)
    if sub:
        _lines(d, sub, W / 2, y0 - _height(sub) - 28, st)
    d.rectangle([W * 0.3, y1 + 70, W * 0.7, y1 + 76], fill=st.gold + (255,))
    _lines(d, footer, W / 2, y1 + 70 + max(40, (H - y1 - 70 - _height(footer)) / 2 - 40), st)
    im.save(path)


def _short_band(p: Play, out: Path, work: Path, hook: list, sub: list, footer: list, st: Style) -> float:
    """The play (16:9, spotlight / key-moment ring, no caption, no replay) as a band on a blurred copy of itself."""
    from dataclasses import replace
    W, H = SHORT_SIZE
    land = work / (out.stem + "_land.mp4")
    pw = work / (out.stem + "_p")
    pw.mkdir()
    length = render_play(replace(p, replay=False, caption=""), land, pw, st)
    bh = round(W * st.size[1] / st.size[0] / 2) * 2
    by = SHORT_BAND_Y
    short_overlay_png(work / (out.stem + "_frame.png"), hook, sub, footer, (by, by + bh), replace(st, size=SHORT_SIZE))
    _ff(["-i", str(land), "-loop", "1", "-framerate", RATE, "-i", str(work / (out.stem + "_frame.png")),
         "-filter_complex",
         f"[0:v]split[a][b];[a]scale=-2:{H},crop={W}:{H},gblur=sigma=30,eq=brightness=-0.28[bg];"
         f"[b]scale={W}:{bh}:flags=lanczos[fg];[bg][fg]overlay=0:{by}[c];[c][1:v]overlay=0:0:shortest=1,format=yuv420p[o]",
         "-map", "[o]", *_enc(st), str(out)])
    return length


def _short_replay(p: Play, out: Path, work: Path, st: Style) -> float:
    """Full-height 9:16 window of the picture around the key moment, slow, with the ring and a REPLAY tag."""
    from dataclasses import replace
    vst = replace(st, size=SHORT_SIZE)
    W, H = SHORT_SIZE
    mt, mx, my = p.moment
    rs, re_ = max(0.0, mt - st.replay_before), min(p.duration, mt + st.replay_after)
    ox, oy, fw, fh = _placement(p, st)
    px, py = _to_frame(p, mx, my, st)
    cw = round(fh * W / H / 2) * 2
    cx = min(max(px - cw / 2, ox), ox + fw - cw)
    k = 1 / st.replay_speed
    spotlight_png(work / (out.stem + "_ring.png"), (px - cx) * W / cw, (py - oy) * H / fh, p.number, vst, dim=False)
    tag_png(work / (out.stem + "_tag.png"), "REPLAY", vst)
    hit = (mt - rs) * k
    chains = _norm(p, st, "nrm") + [
        f"[nrm]trim=start={rs:.3f}:end={re_:.3f},setpts=(PTS-STARTPTS)*{k:.4f},"
        f"crop={cw}:{int(fh)}:{int(cx)}:{int(oy)},scale={W}:{H}:flags=lanczos,unsharp=5:5:0.6,setsar=1[r0]",
        "[r0][1:v]overlay=0:0:shortest=1[r1]",
        f"[r1][2:v]overlay=0:0:enable='between(t,{max(0, hit - 0.9):.3f},{hit + 0.6:.3f})':shortest=1,"
        f"fps={RATE},format=yuv420p[o]"]
    _ff(["-i", p.path, "-loop", "1", "-framerate", RATE, "-i", str(work / (out.stem + "_tag.png")), "-loop", "1",
         "-framerate", RATE, "-i", str(work / (out.stem + "_ring.png")), "-filter_complex", ";".join(chains),
         "-map", "[o]", *_enc(st), str(out)])
    return (re_ - rs) * k


def render_short(plays, out: Path, hook: list, footer: list, end: list | None, st: Style | None = None) -> dict:
    """A 9:16 short from one play or several. plays: a Play, or a list of (Play, sub_lines) where sub_lines is shown
    just above that play's band (e.g. [("OCT 12 · ends the game with it", 40, "gold")]). Each play is followed by a
    full-height slow-motion replay of its key moment when play.replay is set. Optional end card."""
    from dataclasses import replace
    st = st or Style()
    if isinstance(plays, Play):
        plays = [(plays, [])]
    out = Path(out)
    work = CACHE_DIR / "reel_parts" / out.stem
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    segs, total = [], 0.0
    for i, (p, sub) in enumerate(plays, 1):
        seg = work / f"{i:02d}_play.mp4"
        total += _short_band(p, seg, work, hook, sub, footer, st)
        segs.append(seg)
        if p.replay and p.moment:
            seg = work / f"{i:02d}_replay.mp4"
            total += _short_replay(p, seg, work, st)
            segs.append(seg)
    if end:
        vst = replace(st, size=SHORT_SIZE)
        card_png(work / "end.png", end, vst)
        render_card(work / "end.png", work / "99_end.mp4", 2.2, vst)
        segs.append(work / "99_end.mp4")
        total += 2.2
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{s.as_posix()}'\n" for s in segs), encoding="utf-8")
    _ff(["-f", "concat", "-safe", "0", "-i", str(lst), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
         "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
         "-movflags", "+faststart", str(out)])
    shutil.rmtree(work, ignore_errors=True)
    return {"file": str(out), "seconds": round(total, 1), "plays": len(plays)}


# ------------------------------------------------------------------ story videos (chapters between plays)

def story_text_png(path: Path, lines: list, st: Style, align: str = "center") -> None:
    """Big chapter text on a transparent frame (bold white, gold, or regular text lines)."""
    W, H = st.size
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    y = (H - _height(lines)) / 2
    x = W / 2 if align == "center" else W * 0.09
    for text, size, kind in lines:
        if text:
            f = _font(FONT_BOLD if kind != "text" else FONT_TEXT, size, 700 if kind != "text" else 520)
            col = st.gold if kind == "gold" else (255, 255, 255)
            d.text((x, y + size * 0.6), text, font=f, fill=col + (255,), anchor="mm" if align == "center" else "lm",
                   stroke_width=3, stroke_fill=(0, 0, 0, 120))
        y += int(size * 1.3)
    im.save(path)


def render_story_card(out: Path, lines: list, seconds: float, st: Style, bg: Play | None = None,
                      bg_start: float = 0.0, work: Path | None = None, align: str = "center") -> float:
    """A chapter card: text over a slowed, blurred, darkened stretch of a clip (or the navy card colour)."""
    W, H = st.size
    work = work or out.parent
    txt = work / (out.stem + "_text.png")
    story_text_png(txt, lines, st, align)
    fade = 0.45
    if bg is None:
        src = ["-f", "lavfi", "-i", f"color=c=0x{st.navy[0]:02x}{st.navy[1]:02x}{st.navy[2]:02x}:s={W}x{H}:r={RATE}:d={seconds}"]
        base = "[0:v]null[bgv]"
    else:
        need = seconds / 2 + 0.2                            # played at half speed
        s0 = max(0.0, min(bg_start, bg.duration - need))
        src = ["-i", bg.path]
        base = (";".join(_norm(bg, st, "nb0")) + f";[nb0]trim=start={s0:.3f}:duration={need:.3f},setpts=(PTS-STARTPTS)*2,"
                f"gblur=sigma=14,eq=brightness=-0.32:saturation=0.8,fps={RATE}[bgv]")
    chain = (f"{base};[bgv]trim=duration={seconds:.3f},setpts=PTS-STARTPTS[b];[b][1:v]overlay=0:0:shortest=1,"
             f"fade=in:st=0:d={fade},fade=out:st={seconds - fade:.3f}:d={fade},format=yuv420p[o]")
    _ff([*src, "-loop", "1", "-framerate", RATE, "-i", str(txt), "-filter_complex", chain, "-map", "[o]",
         "-t", f"{seconds:.3f}", *_enc(st), str(out)])
    return seconds


def join(segs: list[Path], out: Path) -> None:
    """Join parts encoded with the same settings (no re-encode) and add a silent stereo track."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    lst = Path(segs[0]).parent / "list.txt"
    lst.write_text("".join(f"file '{Path(s).as_posix()}'\n" for s in segs), encoding="utf-8")
    _ff(["-f", "concat", "-safe", "0", "-i", str(lst), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
         "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest",
         "-movflags", "+faststart", str(out)])


# ------------------------------------------------------------------ breakdowns (drawn arrows + labels on a freeze)

def _label(d: ImageDraw.ImageDraw, x: float, y: float, text: str, st: Style, size: int = 40, alpha: int = 255):
    f = _font(FONT_BOLD, size, 700)
    w = d.textlength(text, font=f)
    W, H = st.size
    x0 = min(max(x - w / 2 - 18, 10), W - w - 46)
    y0 = min(max(y - size * 0.75, 10), H - size * 1.6 - 10)
    d.rounded_rectangle([x0, y0, x0 + w + 36, y0 + size * 1.5], radius=10, fill=st.navy + (int(alpha * 0.9),))
    d.text((x0 + 18, y0 + size * 0.75), text, font=f, fill=st.gold + (alpha,), anchor="lm")


def _curve(a: tuple, b: tuple, bend: float = 0.18, n: int = 60) -> list[tuple[float, float]]:
    (x0, y0), (x1, y1) = a, b
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    cx, cy = mx - dy * bend, my + dx * bend - abs(dx) * 0.12          # arc a little upward
    return [((1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1, (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t * t * y1)
            for t in (i / n for i in range(n + 1))]


def camera_shift(p: Play, t0: float, t1: float, st: Style, work: Path, fps: int = 12) -> tuple[float, float, float]:
    """How far the picture moved between t0 and t1 (a camera pan), in reel-frame pixels: something that stays put on
    the field at (x, y) at t0 shows up near (x + dx, y + dy) at t1. Frame-to-frame phase correlation on small grey
    copies, added up. Also returns the weakest frame-to-frame match: below ~0.12 the estimate is not reliable.
    Zoom is not measured; check the result against fixed field markings when it matters."""
    import numpy as np
    sw, sh = 480, 270
    raw = work / "shift.gray"
    chains = _norm(p, st, "nrm") + [f"[nrm]trim=start={t0:.3f}:end={t1 + 0.01:.3f},setpts=PTS-STARTPTS,fps={fps},"
                                    f"scale={sw}:{sh},format=gray[o]"]
    _ff(["-i", p.path, "-filter_complex", ";".join(chains), "-map", "[o]", "-f", "rawvideo", str(raw)])
    fs = np.fromfile(raw, np.uint8).reshape(-1, sh, sw).astype(np.float32)
    raw.unlink()
    win = np.outer(np.hanning(sh), np.hanning(sw)).astype(np.float32)
    tx = ty = 0.0
    weakest = 1.0
    for a, b in zip(fs[:-1], fs[1:]):
        fa, fb_ = np.fft.fft2((a - a.mean()) * win), np.fft.fft2((b - b.mean()) * win)
        r = fa.conj() * fb_
        r = np.fft.ifft2(r / (np.abs(r) + 1e-6)).real
        y, x = np.unravel_index(np.argmax(r), r.shape)
        tx += x - sw if x > sw // 2 else x
        ty += y - sh if y > sh // 2 else y
        weakest = min(weakest, float(r.max()))
    k = st.size[0] / sw
    return tx * k, ty * k, weakest


def render_breakdown_freeze(p: Play, out: Path, work: Path, header: str, start_label: str, end_label: str,
                            st: Style, seconds: float = 3.6, end_xy: tuple | None = None,
                            vertical: bool = False, hook: list | None = None) -> float:
    """Freeze at the spotlight (snap): darkened frame, ring on the player, then an arrow drawn from where he stood to
    where he made the play, with two labels. end_xy: that end point in the snap frame's pixels (the key-moment mark
    corrected for camera pan, see camera_shift); default = the key-moment mark as it is. The arrow is a drawing of
    start -> end, not tracking. vertical=True: a 9:16 window around the arrow, full screen, hook text at the top
    (raises ValueError when the arrow does not fit in the window)."""
    from dataclasses import replace
    W, H = st.size
    snap = work / (out.stem + "_snap.png")
    chains = _norm(p, st, "nrm") + [f"[nrm]trim=start={p.spot[0]:.3f},setpts=PTS-STARTPTS[o]"]
    _ff(["-i", p.path, "-filter_complex", ";".join(chains), "-map", "[o]", "-frames:v", "1", str(snap)])
    base = Image.open(snap).convert("RGBA")
    sx, sy = _to_frame(p, p.spot[1], p.spot[2], st)
    mx, my = end_xy or _to_frame(p, p.moment[1], p.moment[2], st)
    vst = st
    if vertical:
        ox, oy, fw, fh = _placement(p, st)
        vw, vh = SHORT_SIZE
        cw = round(fh * vw / vh / 2) * 2
        if abs(mx - sx) > cw - 0.3 * cw:
            raise ValueError("the arrow does not fit in a vertical window")
        cx = min(max((sx + mx) / 2 - cw / 2, ox), ox + fw - cw)
        base = base.crop((int(cx), int(oy), int(cx) + cw, int(oy + fh))).resize(SHORT_SIZE, Image.LANCZOS)
        kx, ky = vw / cw, vh / fh
        sx, sy, mx, my = (sx - cx) * kx, (sy - oy) * ky, (mx - cx) * kx, (my - oy) * ky
        vst = replace(st, size=SHORT_SIZE)
        W, H = SHORT_SIZE
    over = work / (out.stem + "_dim.png")
    spotlight_png(over, sx, sy, p.number, vst)
    base = Image.alpha_composite(base, Image.open(over))
    if vertical and hook:
        _lines(ImageDraw.Draw(base), hook, W / 2, 150, vst)
    r = H * 0.075
    lab, line, head_len = (56, 16, 50) if vertical else (36, 10, 34)
    pts = _curve((sx + r * 0.9 * (1 if mx >= sx else -1), sy - r * 0.2), (mx, my))
    fps = 60000 / 1001
    frames = int(seconds * fps)
    seq = work / (out.stem + "_seq")
    seq.mkdir()
    for i in range(frames):
        t = i / fps
        im = base.copy()
        d = ImageDraw.Draw(im)
        if header and not vertical:
            _label(d, W / 2, 70, header, vst, 44)
        grow = min(1.0, max(0.0, (t - 0.8) / 1.2))
        grow = 1 - (1 - grow) ** 2                                   # ease out
        if grow > 0:
            k = max(2, int(len(pts) * grow))
            for w, col in ((line + 8, (0, 0, 0, 140)), (line, st.ring + (255,))):
                d.line(pts[:k], fill=col, width=w, joint="curve")
            _label(d, sx, sy + r + lab * 1.4, start_label, vst, lab, int(255 * min(1, (t - 0.8) / 0.3)))
        if grow >= 1:
            (ax, ay), (bx, by) = pts[-6], pts[-1]
            ang = math.atan2(by - ay, bx - ax)
            head = [(bx + 8 * math.cos(ang), by + 8 * math.sin(ang)),
                    (bx - head_len * math.cos(ang - 0.5), by - head_len * math.sin(ang - 0.5)),
                    (bx - head_len * math.cos(ang + 0.5), by - head_len * math.sin(ang + 0.5))]
            d.polygon(head, fill=st.ring + (255,), outline=(0, 0, 0, 160))
            _label(d, mx, my - r - lab * 1.1, end_label, vst, lab, int(255 * min(1, (t - 2.0) / 0.3)))
        im.convert("RGB").save(seq / f"f_{i:04d}.png")
    _ff(["-framerate", RATE, "-i", str(seq / "f_%04d.png"), "-vf", "format=yuv420p", *_enc(vst), str(out)])
    shutil.rmtree(seq, ignore_errors=True)
    return frames / fps


def short_from_landscape(land: Path, out: Path, work: Path, hook: list, sub: list, footer: list, st: Style) -> None:
    """Put an already rendered 16:9 part into the vertical short layout (band + text on a blurred copy)."""
    from dataclasses import replace
    W, H = SHORT_SIZE
    bh = round(W * st.size[1] / st.size[0] / 2) * 2
    by = SHORT_BAND_Y
    frame = work / (out.stem + "_frame.png")
    short_overlay_png(frame, hook, sub, footer, (by, by + bh), replace(st, size=SHORT_SIZE))
    _ff(["-i", str(land), "-loop", "1", "-framerate", RATE, "-i", str(frame), "-filter_complex",
         f"[0:v]split[a][b];[a]scale=-2:{H},crop={W}:{H},gblur=sigma=30,eq=brightness=-0.28[bg];"
         f"[b]scale={W}:{bh}:flags=lanczos[fg];[bg][fg]overlay=0:{by}[c];[c][1:v]overlay=0:0:shortest=1,format=yuv420p[o]",
         "-map", "[o]", *_enc(st), str(out)])
