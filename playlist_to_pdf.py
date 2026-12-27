"""Turn lecture videos into validated PDF notes: screenshots beside the original captions.

    python playlist_to_pdf.py                                    asks what to do
    python playlist_to_pdf.py --url LINK     --output FOLDER     YouTube video or playlist
    python playlist_to_pdf.py --input FOLDER --output FOLDER     videos already on this computer
    python playlist_to_pdf.py --output FOLDER --verify           re-check finished PDFs

Windows only. One lecture at a time, each in its own process, with a checkpoint per stage in
WORKDIR/work/<id>/. PDFs are published into the output folder only after validation.
Original captions only: nothing is transcribed, summarised or sent to an AI service.
"""
import argparse
import ctypes
import hashlib
import html
import json
import logging
import msvcrt
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import numpy as np
    import pymupdf
    from fpdf import FPDF
    from PIL import Image, ImageFilter
except ImportError as error:
    raise SystemExit(f"Python package missing ({error.name}). Double-click Start.bat, "
                     "or run: pip install -r requirements.txt")

VERSION = 4
WORKERS = 2              # frame analysis and OCR
LECTURER_FILTER = True   # tuned on a teal-background NPTEL studio; see README
VIDEO_TYPES = (".mp4", ".mkv", ".webm", ".avi", ".m4v", ".mov")
QUIET = 0x08000000 | 0x00004000  # no window, below-normal priority
FONTS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
MAX_PAGES = 100
MAX_BYTES = 29 * 1024 * 1024
YDL_BASE = {"quiet": True, "no_warnings": True, "noprogress": True,
            "js_runtimes": {"node": {}}}
RETRY_WAITS = (5, 20, 60)

SW, SH = 384, 216        # size used to choose screenshots
BLOCK = 8
EDGE_MIN = 35            # this many uncovered edge pixels is new content
PHOTO_BLOCKS = 4         # this many differing textured blocks is new content
INSET_ACTIVITY = 0.35    # blocks changing this often are a moving webcam inset
INSET_MAX_AREA = 0.12    # larger than this is animation or demo: ignore nothing


def clock(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def safe_name(text):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text).strip(" .")[:80] or "video"


def retry(what, action):
    for wait in (*RETRY_WAITS, None):
        try:
            return action()
        except Exception as error:
            if wait is None:
                raise RuntimeError(f"{what} failed after retries: {error}") from error
            print(f"  {what} failed, retrying in {wait}s: {error}")
            time.sleep(wait)


# ---------- download and captions ----------

def caption_track(info, lang):
    """Supplied (never automatic) caption track for the language."""
    tracks = info.get("subtitles") or {}
    names = [lang] if lang in tracks else []
    names += sorted(t for t in tracks if t.startswith(lang + "-"))
    if not names:
        raise RuntimeError(f"no supplied '{lang}' captions for this video")
    return names[0]


def wait_online(host="www.youtube.com"):
    """An outage must not use up the retries: wait until the site can be reached."""
    waiting = False
    while True:
        try:
            socket.create_connection((host, 443), timeout=15).close()
            break
        except OSError:
            if not waiting:
                print(f"  no connection to {host} ({time.ctime()}); waiting")
                waiting = True
            time.sleep(30)
    if waiting:
        print(f"  connection back ({time.ctime()})")


def download(video_id, folder, lang):
    import yt_dlp  # only YouTube mode loads it
    url = f"https://www.youtube.com/watch?v={video_id}"
    opts = {**YDL_BASE, "outtmpl": str(folder / "video.%(ext)s"),
            "format": "bv*[height<=720]+ba/b[height<=720]/b",
            "merge_output_format": "mkv"}

    def get_video():
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)

    info = retry("video download", get_video)
    track = caption_track(info, lang)
    captions = folder / f"video.{track}.vtt"

    def get_captions():
        sub_opts = {**YDL_BASE, "outtmpl": opts["outtmpl"], "skip_download": True,
                    "writesubtitles": True, "writeautomaticsub": False,
                    "subtitleslangs": [track], "subtitlesformat": "vtt"}
        with yt_dlp.YoutubeDL(sub_opts) as ydl:
            ydl.download([url])
        if not captions.exists() or not read_vtt(captions):
            raise RuntimeError("caption file missing or empty")

    if not captions.exists():
        retry("caption download", get_captions)
    video = folder / "video.mkv"
    if not video.exists():
        video = next(p for p in folder.glob("video.*") if p.suffix in (".mp4", ".webm"))
    return video, info, track, captions


def read_vtt(path):
    """Every cue of a .vtt or .srt file as (start seconds, text), nothing merged or removed."""
    lines = []
    try:
        content = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:  # older .srt files
        content = path.read_text(encoding="cp1252")
    for block in re.split(r"\n\s*\n", content):
        rows = block.strip().splitlines()
        for i, row in enumerate(rows):
            match = re.match(r"(?:(\d+):)?(\d\d):(\d\d)[.,](\d{3})\s+-->", row)
            if match:
                h, m, s, ms = (int(x or 0) for x in match.groups())
                text = html.unescape(re.sub(r"<[^>]+>", "", " ".join(rows[i + 1:])))
                text = " ".join(text.split())
                if text:
                    lines.append((h * 3600 + m * 60 + s + ms / 1000, text))
                break
    return lines


# ---------- choosing screenshots ----------

def sample_frames(video, folder, every=1.0):
    """Full-resolution frames about every `every` seconds, with true timestamps."""
    log = folder / "ffmpeg.log"
    with open(log, "wb") as stderr:
        done = subprocess.run(
            ["ffmpeg", "-nostats", "-y", "-threads", "2", "-filter_threads", "2",
             "-i", str(video), "-an", "-vf",
             f"select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,{every - 0.001})',"
             "showinfo,scale='min(1280,iw)':-2",
             "-fps_mode", "passthrough", "-q:v", "2", "-threads", "1", str(folder).replace("%", "%%") + "/%06d.jpg"],
            stderr=stderr)
    if done.returncode:
        tail = [line for line in log.read_bytes().decode("utf-8", "replace").splitlines()
                if "Parsed_showinfo" not in line][-15:]
        raise RuntimeError(f"ffmpeg exit {done.returncode}: " + " | ".join(tail))
    times = [float(t) for t in re.findall(rb"pts_time:\s*([\d.]+)", log.read_bytes())]
    paths = sorted(folder.glob("*.jpg"))
    if len(times) != len(paths):
        raise RuntimeError(f"{len(paths)} frames but {len(times)} timestamps")
    return times, paths


def is_studio(rgb):
    """Full-screen lecturer in the teal studio. Anything else is kept."""
    a = np.asarray(rgb, dtype=np.int16)
    h, w = a.shape[:2]
    regions = (a[:h // 4, :w // 7], a[:h // 4, -w // 7:], a[h // 3:h // 2, :w // 9],
               a[h // 3:h // 2, -w // 9:], a[:h // 12, :])
    for region in regions:
        r, g, b = region[..., 0], region[..., 1], region[..., 2]
        if ((g - r > 15) & (b - r > 5)).mean() < 0.9 or region.std(axis=(0, 1)).max() > 30:
            return False
    return True


def features(path):
    with Image.open(path) as image:
        small = image.convert("RGB").resize((SW, SH), Image.BILINEAR)
    gray = small.convert("L")
    g = np.asarray(gray, dtype=np.int16)
    edge = np.zeros(g.shape, bool)
    edge[:, 1:] |= np.abs(np.diff(g, axis=1)) > 28
    edge[1:, :] |= np.abs(np.diff(g, axis=0)) > 28
    return g.astype(np.uint8), edge, LECTURER_FILTER and is_studio(small)


def dilate(mask):
    image = Image.fromarray(mask.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5))
    return np.asarray(image) > 0


def blocks(array):
    return array.reshape(SH // BLOCK, BLOCK, SW // BLOCK, BLOCK).swapaxes(1, 2)


def inset_mask(grays, studio):
    """Pixels to ignore when comparing: a webcam inset that never stops moving."""
    changed = np.zeros((SH // BLOCK, SW // BLOCK))
    pairs = 0
    for i in range(1, len(grays)):
        if not (studio[i] or studio[i - 1]):
            diff = np.abs(grays[i].astype(np.int16) - grays[i - 1])
            changed += blocks(diff).max(axis=(2, 3)) > 25
            pairs += 1
    active = changed / max(pairs, 1) > INSET_ACTIVITY
    if not 0 < active.mean() <= INSET_MAX_AREA:
        return np.zeros((SH, SW), bool)
    return dilate(np.kron(active, np.ones((BLOCK, BLOCK), bool)))


class Kept:
    """The screenshots chosen so far, and what they already show."""

    def __init__(self, grays, edges, valid):
        self.grays, self.edges, self.valid = grays, edges, valid
        self.open_tiles = blocks(valid).all(axis=(2, 3))
        self.index, self.cache = [], {}
        self.wide = np.zeros((128, SH * SW), bool)
        self.means = np.zeros((128, SH // BLOCK, SW // BLOCK))

    def add(self, i):
        n = len(self.index)
        if n == len(self.wide):
            self.wide = np.concatenate([self.wide, np.zeros_like(self.wide)])
            self.means = np.concatenate([self.means, np.zeros_like(self.means)])
        self.wide[n] = dilate(self.edges[i]).ravel()
        self.means[n] = blocks(self.grays[i]).mean(axis=(2, 3))
        self.index.append(i)

    def facts(self, i):
        if i not in self.cache:
            tiles = blocks(self.grays[i])
            textured = (tiles.std(axis=(2, 3)) > 12) & self.open_tiles
            self.cache[i] = (np.flatnonzero((self.edges[i] & self.valid).ravel()),
                             textured, tiles.mean(axis=(2, 3))[textured])
        return self.cache[i]

    def versus(self, i, rows):
        """Uncovered edges and differing textured blocks against each row."""
        ink, textured, means = self.facts(i)
        edge_miss = len(ink) - np.count_nonzero(self.wide[np.ix_(rows, ink)], axis=1)
        photo_miss = (np.abs(self.means[rows][:, textured] - means) > 30).sum(axis=1)
        return edge_miss, photo_miss

    def missing(self, i, skip=None):
        """(uncovered edge pixels, differing textured blocks) vs the best screenshot."""
        rows = [n for n, k in enumerate(self.index) if k != skip]
        if not rows:
            return len(self.facts(i)[0]), 999
        edge_miss, photo_miss = self.versus(i, rows)
        best = np.argmin(np.maximum(edge_miss / EDGE_MIN, photo_miss / PHOTO_BLOCKS))
        return int(edge_miss[best]), int(photo_miss[best])

    def covers(self, i, skip=None):
        edge_miss, photo_miss = self.missing(i, skip)
        return edge_miss <= EDGE_MIN and photo_miss <= PHOTO_BLOCKS

    def remove(self, n):
        count = len(self.index)
        self.wide[n:count - 1] = self.wide[n + 1:count].copy()
        self.means[n:count - 1] = self.means[n + 1:count].copy()
        del self.index[n]


def choose(paths):
    """Indices of frames to keep, and facts about how they were chosen."""
    with ThreadPoolExecutor(WORKERS) as pool:
        grays, edges, studio = zip(*pool.map(features, paths))
    mask = inset_mask(grays, studio)
    valid = ~mask
    usable = [i for i in range(len(paths)) if not studio[i]]
    kept = Kept(grays, edges, valid)

    # 1. The final state: the last frame before content changes, leaves or is erased.
    for i in usable:
        nxt = i + 1
        leaving = nxt >= len(paths) or studio[nxt]
        if not leaving:
            lost = edges[i] & valid & ~dilate(edges[nxt])
            tiles = blocks(grays[i])
            moved = np.abs(tiles.mean(axis=(2, 3)) - blocks(grays[nxt]).mean(axis=(2, 3))) > 30
            leaving = (lost.sum() > EDGE_MIN
                       or (moved & (tiles.std(axis=(2, 3)) > 12)).sum() > PHOTO_BLOCKS)
        if leaving and (edges[i] & valid).sum() > EDGE_MIN and not kept.covers(i):
            kept.add(i)

    # 2. Fill: anything on screen for 2+ frames that no screenshot shows yet.
    def steady(i):
        for j in (i - 1, i + 1):
            if 0 <= j < len(paths) and not studio[j]:
                if ((edges[i] ^ edges[j]) & valid).sum() <= EDGE_MIN * 2:
                    return True
        return False

    def score(edge_miss, photo_miss):  # above 1 means not yet covered
        return max(edge_miss / EDGE_MIN, photo_miss / PHOTO_BLOCKS)

    state = {}
    for i in usable:
        if steady(i):
            edge_miss, photo_miss = kept.missing(i)
            state[i] = (score(edge_miss, photo_miss), edge_miss)
    waiting = [i for i in state if state[i][0] > 1]
    while waiting:
        kept.add(max(waiting, key=lambda i: state[i][1]))
        new = [len(kept.index) - 1]
        for i in waiting:  # compare with the new screenshot only
            edge_miss, photo_miss = (int(v[0]) for v in kept.versus(i, new))
            value = score(edge_miss, photo_miss)
            if value < state[i][0]:
                state[i] = (value, edge_miss)
        waiting = [i for i in waiting if state[i][0] > 1]

    # 3. Drop a screenshot only if another single one shows everything in it.
    for n in range(len(kept.index) - 1, -1, -1):
        i = kept.index[n]
        if len(kept.index) > 1 and kept.covers(i, skip=i):
            kept.remove(n)

    facts = {"sampled": len(paths), "studio_frames": int(sum(studio)),
             "ignored_inset_area": round(float(mask.mean()), 3)}
    return sorted(kept.index), facts, (grays, studio)


# ---------- independent missing-content scan ----------

def ink_of(path):
    """Fine detail at 640x360: a different measure from the one used to choose."""
    with Image.open(path) as image:
        gray = image.convert("L").resize((640, 360), Image.BILINEAR)
    soft = np.asarray(gray.filter(ImageFilter.GaussianBlur(4)), dtype=np.int16)
    return np.abs(np.asarray(gray, dtype=np.int16) - soft) > 18


def scan_missing(times, paths, shot_paths, inset=None, limit=150, seen=None):
    """Stretches of 2+ frames showing detail that no screenshot contains."""
    wide = []
    for path in shot_paths:
        image = Image.fromarray(ink_of(path).astype(np.uint8) * 255)
        wide.append((np.asarray(image.filter(ImageFilter.MaxFilter(7))) > 0).ravel())
    wide = np.stack(wide)
    runs, run = [], []
    last, missing = None, 0
    for i, (t, path) in enumerate(zip(times, paths)):
        if seen is None:
            with Image.open(path) as image:
                studio = is_studio(image.convert("RGB").resize((SW, SH)))
            same = False
        else:
            grays, flags = seen
            studio = flags[i]
            same = last is not None and np.abs(grays[i].astype(np.int16) - grays[last]).max() <= 10
        if studio:
            missing, last = 0, None
        elif not same:
            last = i
            ink = ink_of(path)
            if inset is not None:
                ink &= ~inset
            index = np.flatnonzero(ink.ravel())
            missing = int((~wide[:, index]).sum(axis=1).min())
        if missing > limit:
            run.append((missing, t, path.name))
        else:
            if len(run) >= 2:
                runs.append(run)
            run = []
    if len(run) >= 2:
        runs.append(run)
    return [{"start": r[0][1], "end": r[-1][1], "frames": len(r),
             "worst_pixels": max(r)[0], "worst_time": max(r)[1], "worst_frame": max(r)[2]}
            for r in runs]


# ---------- PDF ----------

def ocr(path, lang):
    languages = "hin+eng" if lang == "hi" else "eng"
    result = subprocess.run(["tesseract", str(path), "stdout", "-l", languages],
                            capture_output=True, encoding="utf-8", errors="replace",
                            check=True)
    lines = (" ".join(line.split()) for line in result.stdout.splitlines())
    return "\n".join(line for line in lines if len(re.findall(r"\w", line)) >= 3)


def build_sections(shots, captions, screens):
    """Each screenshot gets the speech since the previous one, leading up to it."""
    sections, previous = [], -1.0
    for n, ((at, path), screen) in enumerate(zip(shots, screens)):
        said = [c for c in captions if previous < c[0] <= at]
        after = [c for c in captions if c[0] > at] if n == len(shots) - 1 else []
        sections.append({"at": at, "since": max(previous, 0), "image": path,
                         "screen": screen, "said": said, "after": after})
        previous = at
    return sections


def render(title, url, source, sections):
    pdf = FPDF(format="A4")
    pdf.add_font("main", "", FONTS / "arial.ttf")
    fallbacks = []
    for i, name in enumerate(("Nirmala.ttf", "seguisym.ttf", "msyh.ttc")):
        if (FONTS / name).exists():
            pdf.add_font(f"fallback{i}", "", FONTS / name)
            fallbacks.append(f"fallback{i}")
    pdf.set_fallback_fonts(fallbacks)
    pdf.set_auto_page_break(True, margin=12)
    pdf.add_page()

    def write(text, size, gap=1):
        pdf.set_font("main", size=size)
        mode = "CHAR" if max(map(len, text.split()), default=0) > 80 else "WORD"
        pdf.multi_cell(0, size * 0.45, text, new_x="LMARGIN", new_y="NEXT", wrapmode=mode)
        pdf.ln(gap)

    def speech(lines):
        if lines:
            write("  ".join(f"[{clock(at)}] {text}" for at, text in lines), 9.5, 1)

    pages = []
    write(title, 15, 2)
    write(f"Video: {url}\nCaptions: {source}\nEach screenshot is followed by the captions "
          "leading up to it. Check timestamps against the video.", 9, 4)
    for s in sections:
        with Image.open(s["image"]) as image:
            height = min(pdf.epw * image.height / image.width, 100)
        room = pdf.h - pdf.b_margin - pdf.get_y() - 9
        if room < height:
            if room >= 80:  # still readable: use the space instead of leaving it blank
                height = room
            else:
                pdf.add_page()
        write(f"Screenshot at [{clock(s['at'])}], captions from [{clock(s['since'])}]", 11)
        pages.append(pdf.page_no())
        pdf.image(str(s["image"]), w=pdf.epw, h=height, keep_aspect_ratio=True)
        pdf.ln(2)
        speech(s["said"])
        if s["after"]:
            write("Captions after the last screenshot:", 9)
            speech(s["after"])
        pdf.ln(3)
    return pdf, pages


def split_pdfs(title, url, source, sections):
    """Render, halving the sections until each part fits the upload limits."""
    pdf, shot_pages = render(title, url, source, sections)
    pages = pdf.pages_count
    data = bytes(pdf.output())
    if len(sections) > 1 and (pages > MAX_PAGES or len(data) > MAX_BYTES):
        middle = len(sections) // 2
        return (split_pdfs(title, url, source, sections[:middle])
                + split_pdfs(title, url, source, sections[middle:]))
    return [(data, pages, list(zip(sections, shot_pages)))]


# ---------- final filter: keep only what adds to the lesson ----------

def widen(m):
    return np.asarray(Image.fromarray(m.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(5))) > 0

def appearance(path):
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB").resize((384, 216), Image.BILINEAR), dtype=np.int16)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    gray = (r.astype(np.int32) * 299 + g.astype(np.int32) * 587 + b.astype(np.int32) * 114) // 1000
    edge = np.zeros(gray.shape, bool)
    edge[:, 1:] |= np.abs(np.diff(gray, axis=1)) > 28
    edge[1:, :] |= np.abs(np.diff(gray, axis=0)) > 28
    teal = ((g - r > 15) & (b - r > 5)).mean()
    white = (gray >= 215).mean()
    colour = (rgb.max(axis=2) - rgb.min(axis=2) > 40).mean()
    mode = np.bincount(gray.ravel(), minlength=256).argmax()
    plain = colour < 0.02 and mode <= 205 and (np.abs(gray - mode) <= 6).mean() > 0.9
    red = (r > 150) & (r - g > 60) & (r - b > 35)
    return {"edge": edge, "red": widen(red),
            "lecturer": LECTURER_FILTER and teal > 0.4 and white < 0.2,   # presenter only, gestures included
            "card": bool(plain)}                         # grey title card, fade or blank

def prune(paths, lost_min=40, step_min=600):
    """Indices to keep. Walks backwards, so the finished state of each slide survives."""
    seen = [appearance(p) for p in paths]
    usable = [i for i, s in enumerate(seen) if not (s["lecturer"] or s["card"])]
    if not usable:
        return list(range(len(paths)))
    keep, later, wide = [usable[-1]], usable[-1], widen(seen[usable[-1]]["edge"])
    for i in reversed(usable[:-1]):
        s = seen[i]
        lost = s["edge"] & ~wide & ~s["red"]        # content gone later, not counting red pointer marks
        added = seen[later]["edge"] & ~widen(s["edge"])
        if lost.sum() > lost_min or added.sum() > step_min:
            keep.append(i)
            later, wide = i, widen(s["edge"])
    return keep[::-1]


# ---------- checkpoints ----------

def write_json(path, data):
    """Atomic: a checkpoint is either complete or absent."""
    temp = path.with_name(path.name + ".tmp")
    write_durably(temp, json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8"))
    os.replace(temp, path)


def write_durably(path, data):
    """Written and flushed to disk before anything relies on it."""
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def stage(work, name, action):
    """Run a stage, with two retries; keep every error message."""
    for attempt in (1, 2):
        started = time.time()
        try:
            result = action()
            print(f"  {name}: {time.time() - started:.0f}s")
            return result
        except Exception as error:
            with open(work / "errors.log", "a", encoding="utf-8") as log:
                log.write(f"--- {time.ctime()} {name} attempt {attempt}\n{traceback.format_exc()}\n")
            print(f"  {name} attempt {attempt} failed: {str(error)[:600]}")
            if attempt == 2:
                raise RuntimeError(f"{name}: {error}") from error
            time.sleep(20 * attempt)


def hold_lock(path, wait):
    """OS-held lock, released automatically if the process dies."""
    handle = open(path, "a+b")
    while True:
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return handle
        except OSError:
            if not wait:
                return None
            time.sleep(10)


def watchdog(out, item, kind, stall=20 * 60, limit=4 * 3600):
    """Heartbeat; end this process tree if neither CPU time nor files advance."""
    folders = (out / "work" / item["id"], out / "downloads" / item["id"])

    def loop():
        started = moved = time.time()
        cpu, size = 0.0, -1
        while True:
            time.sleep(60)
            try:
                now = sum(f.stat().st_size for d in folders for f in d.rglob("*") if f.is_file())
                if now != size or time.process_time() - cpu >= 3:
                    size, cpu, moved = now, time.process_time(), time.time()
                write_json(out / "work" / f"heartbeat-{kind}.json", {
                    "lecture": item["number"], "beat": time.ctime(), "last_progress": time.ctime(moved)})
            except OSError:
                continue
            if time.time() - moved > stall or time.time() - started > limit:
                print(f"[{item['number']}] STALLED ({kind}); ending it so it can be retried")
                write_json(folders[0] / "failed.json", {"reason": f"{kind} stalled"})
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(os.getpid())],
                               capture_output=True, creationflags=QUIET)

    threading.Thread(target=loop, daemon=True).start()


def video_seconds(video):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(video)], capture_output=True, text=True, check=True)
    return float(out.stdout)


def fetch(out, item, lang):
    """Download stage. Files already on disk and complete are not fetched again."""
    work = out / "work" / item["id"]
    if "video" in item:  # a local file: nothing is downloaded or copied
        video, captions = Path(item["video"]), Path(item["captions"])
        work.mkdir(parents=True, exist_ok=True)
        if not read_vtt(captions):
            raise RuntimeError("caption file has no lines")
        write_json(work / "download.json", {"video": str(video), "captions": str(captions),
                                            "seconds": video_seconds(video)})
        return
    folder = out / "downloads" / item["id"]
    work.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    saved = read_json(work / "download.json")
    if saved and (folder / "video.mkv").exists() and (folder / saved["captions"]).exists():
        return
    video = folder / "video.mkv"
    captions = sorted(folder.glob(f"video.{lang}*.vtt"))
    complete = (video.exists() and captions and item["duration"]
                and abs(video_seconds(video) - item["duration"]) < 3)
    if complete:
        captions = captions[0]
    else:
        wait_online()
        video, _, _, captions = download(item["id"], folder, lang)
    seconds = video_seconds(video)
    if item["duration"] and abs(seconds - item["duration"]) >= 3:
        raise RuntimeError(f"video is {seconds:.0f}s, expected {item['duration']}s")
    if not read_vtt(captions):
        raise RuntimeError("caption file has no lines")
    write_json(work / "download.json", {"video": video.name, "captions": captions.name,
                                        "seconds": seconds, "video_bytes": video.stat().st_size})


def frames_stage(work, video, seconds):
    frames = work / "frames"
    saved = read_json(work / "frames.json")
    if saved and len(list(frames.glob("*.jpg"))) == len(saved["times"]):
        return saved["times"], sorted(frames.glob("*.jpg"))
    frames.mkdir(exist_ok=True)
    for old in frames.glob("*.jpg"):  # unverified output of an interrupted attempt
        old.unlink()
    times, paths = sample_frames(video, frames)
    if not times or times[-1] < seconds - 3:
        raise RuntimeError(f"frames stop at {times[-1] if times else 0:.0f}s of {seconds:.0f}s")
    write_json(work / "frames.json", {"times": times})
    return times, paths


def selection_stage(work, video, seconds):
    saved = read_json(work / "selection.json")
    shot_dir = work / "screenshots"
    if saved and all((shot_dir / n).exists() and sha(shot_dir / n) == h for n, h in saved["shots"]):
        return saved
    times, paths = stage(work, "frames", lambda: frames_stage(work, video, seconds))
    keep, facts, seen = choose(paths)
    if not keep:
        raise RuntimeError("no screenshots chosen")
    shot_dir.mkdir(exist_ok=True)
    for old in shot_dir.glob("*.jpg"):
        old.unlink()
    shots = []
    for i in keep:
        target = shot_dir / f"{int(round(times[i] * 1000)):09d}.jpg"
        shutil.copy2(paths[i], target)
        shots.append([target.name, sha(target)])
    paths_kept = [shot_dir / n for n, _ in shots]
    useful = set(prune(paths_kept))
    for i, path in enumerate(paths_kept):
        if i not in useful:
            path.unlink()
    shots = [x for i, x in enumerate(shots) if i in useful]
    saved = {"shots": shots, "possible_gaps": [], "before_filter": len(paths_kept), **facts}
    write_json(work / "selection.json", saved)
    return saved


def ocr_stage(work, shots, lang):
    screens = read_json(work / "ocr.json") or {}
    todo = [p for _, p in shots if p.name not in screens]
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, (path, text) in enumerate(zip(todo, pool.map(lambda x: ocr(x, lang), todo)), 1):
            screens[path.name] = text
            if n % 25 == 0 or n == len(todo):
                write_json(work / "ocr.json", screens)
    return [screens[p.name] for _, p in shots]


# ---------- validation ----------

def normal(text):
    return re.sub(r"[\s\u00ad\u200b\u200c\u200d\ufeff]+", "", unicodedata.normalize("NFKC", text))


def validate(pdfs, shots, captions):
    """Screenshots, their headings and the caption sequence must match exactly."""
    images, text, pages = [], "", 0
    for number, path in enumerate(pdfs):
        with pymupdf.open(path, filetype="pdf") as pdf:
            part = ""
            if not 1 <= pdf.page_count <= MAX_PAGES or path.stat().st_size > 30 * 1024 * 1024:
                raise RuntimeError(f"{path.name}: {pdf.page_count} pages, over the limits")
            pages += pdf.page_count
            for page in pdf:
                for info in sorted(page.get_image_info(xrefs=True), key=lambda i: i["bbox"][1]):
                    images.append(hashlib.sha256(pdf.extract_image(info["xref"])["image"]).hexdigest())
                part += page.get_text()
        if number:  # later parts repeat the title block before their first screenshot
            if "Screenshot at [" not in part:
                raise RuntimeError(f"{path.name}: no screenshot heading")
            part = part[part.index("Screenshot at ["):]
        text += part
    if images != [sha(p) for _, p in shots]:
        raise RuntimeError(f"PDF has {len(images)} images that do not match {len(shots)} screenshots")
    heading = r"Screenshotat\[(\d+:\d\d:\d\d)\],captionsfrom\[\d+:\d\d:\d\d\]"
    pieces = re.split(heading, normal(text))
    if pieces[1::2] != [clock(at) for at, _ in shots]:
        raise RuntimeError("screenshot headings or timestamps do not match")
    previous = -1.0
    for n, ((at, _), body) in enumerate(zip(shots, pieces[2::2])):
        last = n == len(shots) - 1
        lines = [c for c in captions if previous < c[0] and (last or c[0] <= at)]
        want = "".join(normal(f"[{clock(t)}] {line}") for t, line in lines)
        if body.replace(normal("Captions after the last screenshot:"), "", 1) != want:
            raise RuntimeError(f"caption sequence differs at screenshot {clock(at)}")
        previous = at
    return pages


def publish(out, work, item, temps, shots, captions_file, extra):
    """Move validated PDFs into the output folder, then mark the lecture done."""
    captions = read_vtt(captions_file)
    pages = validate(temps, shots, captions)
    files = []
    for temp in temps:
        target = out / temp.name.removesuffix(".tmp")
        if target.exists() and sha(target) != sha(temp):
            os.replace(target, work / f"unvalidated-{int(time.time())}-{target.name}")
        write_durably(target.with_name(target.name + ".part"), temp.read_bytes())
        os.replace(target.with_name(target.name + ".part"), target)
        files.append([target.name, sha(target)])
    write_json(work / "validated.json", {
        "number": item["number"], "id": item["id"], "title": item["title"], "files": files,
        "screenshot_dir": str(shots[0][1].parent), "screenshots": [p.name for _, p in shots],
        "captions_file": str(captions_file), "captions_sha256": sha(captions_file),
        "caption_lines": len(captions), "pages": pages, **extra})
    return pages


def check_done(out, base, item):
    """Re-validate a finished lecture from disk. Returns its record, or raises."""
    work = base / "work" / item["id"]
    record = read_json(work / "validated.json")
    if not record:
        raise RuntimeError("not validated")
    shot_dir = Path(record["screenshot_dir"])
    shots = [(int(n[:-4]) / 1000, shot_dir / n) for n in record["screenshots"]]
    pdfs = [out / name for name, _ in record["files"]]
    if any(sha(p) != h for p, (_, h) in zip(pdfs, record["files"])):
        raise RuntimeError("published PDF changed since validation")
    if sha(record["captions_file"]) != record["captions_sha256"]:
        raise RuntimeError("caption file changed since validation")
    validate(pdfs, shots, read_vtt(Path(record["captions_file"])))
    return record


# ---------- one lecture ----------

def process(out, base, item, lang):
    number, video_id = item["number"], item["id"]
    work = base / "work" / video_id
    work.mkdir(parents=True, exist_ok=True)
    try:
        check_done(out, base, item)
        return
    except Exception:
        pass
    saved = read_json(work / "download.json")
    folder = base / "downloads" / video_id
    video, captions_file = folder / saved["video"], folder / saved["captions"]  # absolute paths win
    captions = read_vtt(captions_file)
    selection = stage(work, "selection",
                      lambda: selection_stage(work, video, saved["seconds"]))
    shots = [(int(n[:-4]) / 1000, work / "screenshots" / n) for n, _ in selection["shots"]]
    screens = stage(work, "ocr", lambda: ocr_stage(work, shots, lang))

    def make_pdfs():
        title = item["title"]
        if "video" in item:
            url = video.name
            source = (f"from the local file {captions_file.name} (this tool cannot tell uploader "
                      "captions from automatic ones)")
        else:
            url = f"https://www.youtube.com/watch?v={video_id}"
            track = saved["captions"].split(".")[-2]
            source = f"YouTube-provided captions (track {track}, not auto-generated)"
        parts = split_pdfs(title, url, source, build_sections(shots, captions, screens))
        (work / "pdf").mkdir(exist_ok=True)
        temps = []
        for n, (data, _, _) in enumerate(parts, 1):
            suffix = f" (part {n})" if len(parts) > 1 else ""
            temps.append(work / "pdf" / f"{number:02d} - {safe_name(title)}{suffix}.pdf.tmp")
            write_durably(temps[-1], data)
        return temps

    temps = stage(work, "pdf", make_pdfs)
    pages = stage(work, "validation",
                  lambda: publish(out, work, item, temps, shots, captions_file, {}))
    print(f"  VALIDATED {len(shots)} screenshots, {len(captions)} captions, {pages} pages")


# ---------- input: a YouTube link or a folder of videos ----------

def youtube_items(url):
    """One video or a playlist, in playlist order. Metadata only."""
    import yt_dlp

    def read():
        with yt_dlp.YoutubeDL({**YDL_BASE, "extract_flat": "in_playlist"}) as ydl:
            return ydl.extract_info(url, download=False)

    info = retry("reading the link", read)
    entries = info["entries"] if info.get("_type") == "playlist" else [info]
    return [{"number": n, "id": e["id"], "title": e.get("title") or e["id"],
             "duration": e.get("duration")} for n, e in enumerate(entries, 1) if e]


def natural(path):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", path.name)]


def lecture_number(stem):
    match = (re.search(r"(?<![a-z])(?:lecture|lec|class)[\s_.#-]*0*(\d+)", stem, re.I)
             or re.match(r"\s*0*(\d{1,3})(?!\d)", stem))
    return int(match.group(1)) if match else None


def match_captions(video, videos, captions, lang):
    """(caption file, None) or (None, why not). Never guesses between candidates."""
    stem = video.stem.lower()
    language = re.compile(rf"\.{re.escape(lang.lower())}([-_][\w-]+)?$")

    def by_name(c):
        name = c.stem.lower()
        return name == stem or (name.startswith(stem) and bool(language.match(name[len(stem):])))

    def video_ids(path):
        return set(re.findall(r"\[([\w-]{11})\]", path.stem))

    def by_id(c):
        return bool(video_ids(video) & video_ids(c))

    def by_number(c):
        n = lecture_number(video.stem)
        return (n is not None and lecture_number(c.stem) == n
                and sum(lecture_number(v.stem) == n for v in videos) == 1)

    for rule in (by_name, by_id, by_number):
        found = [c for c in captions if rule(c)]
        if len(found) > 1:  # the same captions saved as .vtt and .srt are not a conflict
            if len({c.stem.lower() for c in found}) == 1:
                found = [c for c in found if c.suffix.lower() == ".vtt"] or found
            else:
                return None, "several caption files match: " + ", ".join(c.name for c in found)
        if found:
            return found[0], None
    return None, "no matching .vtt or .srt caption file"


def local_items(folder, lang):
    """Videos of one folder in natural order, each with its caption file. No network use."""
    files = [p for p in folder.iterdir() if p.is_file()]
    videos = sorted((p for p in files if p.suffix.lower() in VIDEO_TYPES), key=natural)
    captions = sorted((p for p in files if p.suffix.lower() in (".vtt", ".srt")), key=natural)
    numbers = [lecture_number(v.stem) for v in videos]
    if None in numbers or len(set(numbers)) != len(numbers):
        numbers = list(range(1, len(videos) + 1))
    items = []
    for number, video in sorted(zip(numbers, videos), key=lambda x: x[0]):
        key = hashlib.sha1(f"{video.name}|{video.stat().st_size}".encode("utf-8")).hexdigest()[:12]
        title = re.sub(r"\s*\[[\w-]{11}\]", "", video.stem)
        title = re.sub(r"^\s*\d{1,3}\s*[-_.)]\s*", "", title).strip() or video.stem
        found, problem = match_captions(video, videos, captions, lang)
        if found:
            try:
                if not read_vtt(found):
                    found, problem = None, f"{found.name} has no readable caption lines"
            except (OSError, UnicodeError) as error:
                found, problem = None, f"cannot read {found.name}: {error}"
        items.append({"number": number, "id": key, "title": title, "duration": None,
                      "video": str(video), "captions": str(found) if found else None,
                      "problem": problem})
    return items


def source_key(url, folder):
    if folder:
        return "folder:" + str(folder).lower()
    match = (re.search(r"[?&]list=([\w-]+)", url)
             or re.search(r"(?:v=|youtu\.be/|shorts/|live/)([\w-]{11})", url))
    return "youtube:" + (match.group(1) if match else url)


# ---------- the whole run ----------

def child(args, flag, item):
    """One stage process. Its output is passed on to the screen and the log."""
    command = [sys.executable.replace("pythonw.exe", "python.exe"), "-B", __file__,
               "--output", str(args.output), "--work-dir", str(args.work_dir),
               "--lang", args.lang, "--workers", str(WORKERS), flag, str(item["number"])]
    if not LECTURER_FILTER:
        command.append("--no-lecturer-filter")
    process_ = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace",
                                creationflags=QUIET)
    for line in process_.stdout:
        sys.stdout.write(line)
    return process_.wait()


def free_gb(path):
    return shutil.disk_usage(path).free / 1024 ** 3


def trim_frames(base):
    """Only when space runs low: drop sampled frames of lectures already validated."""
    for done in (base / "work").glob("*/validated.json"):
        if free_gb(base) >= 12:
            return
        shutil.rmtree(done.parent / "frames", ignore_errors=True)


def failure(base, item, reason):
    work = base / "work" / item["id"]
    work.mkdir(parents=True, exist_ok=True)
    write_json(work / "failed.json", {"reason": reason})


def is_done(out, base, item):
    try:
        check_done(out, base, item)
        return True
    except Exception:
        return False


def convert(args, item):
    if item.get("problem"):
        failure(args.work_dir, item, item["problem"])
        print(f"[{item['number']}] NOT CONVERTED {item['title']}: {item['problem']}")
        return
    trim_frames(args.work_dir)
    if free_gb(args.work_dir) < 4 or free_gb(args.output) < 1:
        failure(args.work_dir, item, "not enough free disk space (4 GB needed)")
        print(f"[{item['number']}] skipped: not enough free disk space")
        return
    print(f"[{item['number']}] {item['title']}  ({time.ctime()})")
    code = child(args, "--lecture", item)
    print(f"[{item['number']}] exit {code}")


def run(args, items):
    out, base = args.output, args.work_dir
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)  # stay awake
    print(f"RUN started {time.ctime()}: {len(items)} lecture(s)")
    print("It is safe to close this window: start again with the same choices to continue. "
          "The step in progress is redone.")
    (base / "work" / "finished.json").unlink(missing_ok=True)
    pending = [i for i in items if not is_done(out, base, i)]
    for item in pending:
        (base / "work" / item["id"] / "failed.json").unlink(missing_ok=True)

    ready = {item["id"]: threading.Event() for item in pending}
    ahead = threading.Semaphore(3)  # how far downloading may run ahead

    def downloader():
        for item in pending:
            ahead.acquire()
            if free_gb(base) >= 5:
                child(args, "--fetch", item)  # the lecture retries if this fails
            ready[item["id"]].set()

    online = bool(args.url)
    if online:
        threading.Thread(target=downloader, daemon=True).start()
    for item in pending:  # first pass
        if online:
            ready[item["id"]].wait()
            ahead.release()
        convert(args, item)

    def reason(item):
        return (read_json(base / "work" / item["id"] / "failed.json") or {}).get("reason", "see run.log")

    for attempt in (1, 2):
        for item in [i for i in pending if not is_done(out, base, i)]:
            if item.get("problem") or "no supplied" in reason(item) or "disk space" in reason(item):
                continue  # trying again cannot help
            time.sleep(30 * attempt)
            convert(args, item)

    failed = [{"number": i["number"], "title": i["title"], "reason": reason(i)}
              for i in items if not is_done(out, base, i)]
    write_json(base / "work" / "finished.json",
               {"validated": len(items) - len(failed), "total": len(items), "failed": failed})
    print(f"FINISHED validated {len(items) - len(failed)}/{len(items)}")
    for entry in failed:
        print(f"  not converted: {entry['number']} {entry['title']}: {entry['reason'][:300]}")
    if not failed:
        for temp in (base / "work").glob("*/frames"):
            shutil.rmtree(temp, ignore_errors=True)
        for temp in (base / "work").glob("*/pdf/*.tmp"):
            temp.unlink(missing_ok=True)
    return 1 if failed else 0


def verify(out, base, items):
    bad = []
    for item in items:
        try:
            check_done(out, base, item)
        except Exception as error:
            why = read_json(base / "work" / item["id"] / "failed.json") or {}
            bad.append((item["number"], why.get("reason", str(error))[:300]))
    print(f"VERIFIED {len(items) - len(bad)}/{len(items)}")
    for number, reason in bad:
        print(f"  lecture {number}: {reason}")
    return 1 if bad else 0


def check(args):
    """List what would be converted and whether captions exist. Downloads and writes nothing."""
    if args.input:
        items = local_items(args.input, args.lang)
    else:
        import yt_dlp
        items = youtube_items(args.url)
    missing = 0
    for item in items[:args.limit]:
        if args.input:
            note = Path(item["captions"]).name if item["captions"] else "MISSING: " + item["problem"]
            missing += not item["captions"]
        else:
            try:
                with yt_dlp.YoutubeDL(YDL_BASE) as ydl:
                    info = ydl.extract_info(f"https://www.youtube.com/watch?v={item['id']}",
                                            download=False, process=False)
                note = "captions " + caption_track(info, args.lang)
            except Exception as error:
                note, missing = f"NOT AVAILABLE: {str(error)[:200]}", missing + 1
        print(f"{item['number']:3d}  {item['title']}  ->  {note}")
    count = len(items[:args.limit])
    print(f"{count} video(s), {count - missing} with captions, {missing} without")
    return 1 if missing or not count else 0


class Tee:
    """Everything printed goes to the window and to run.log."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        self.log.write(text)
        try:
            self.stream.write(text)
            self.stream.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def flush(self):
        self.log.flush()


def end_children_with_parent():
    """Windows job object: if this process is stopped, every process it started stops too."""
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("min_set", ctypes.c_size_t),
                    ("max_set", ctypes.c_size_t), ("active", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                    ("peak_job", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    info = Extended()
    info.basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (job and kernel.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
            and kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        print(f"warning: could not tie helper processes to this window (error {ctypes.get_last_error()})")


def start(args):
    """Lock the folders, make sure they belong to this source, then convert."""
    out, base = args.output, args.work_dir
    (base / "work").mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    locks = [hold_lock(folder / "run.lock", wait=False) for folder in {out, base}]
    if not all(locks):
        print("another conversion is already using this folder")
        return 3
    markers = (out / "source.json", base / "work" / "source.json")
    if args.fresh:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        os.replace(base / "work", base / f"work-old-{stamp}")
        (base / "work").mkdir()
        pdfs = list(out.glob("*.pdf"))
        if pdfs:
            (out / f"previous-{stamp}").mkdir()
            for pdf in pdfs:
                os.replace(pdf, out / f"previous-{stamp}" / pdf.name)
        markers[0].unlink(missing_ok=True)
    key = source_key(args.url, args.input)
    for marker in markers:
        saved = read_json(marker)
        if saved and saved["key"] != key:
            print(f"{marker.parent} already holds a conversion of something else ({saved['source']}).\n"
                  "Choose another output folder, or add --fresh to set the old results aside.")
            return 3
    for marker in markers:
        write_json(marker, {"key": key, "source": str(args.input or args.url)})

    log = open(out / "run.log", "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = Tee(sys.stdout, log)
    end_children_with_parent()
    cache = base / "work" / "playlist.json"
    if args.input:
        items = local_items(args.input, args.lang)
    else:
        items = read_json(cache) or youtube_items(args.url)
    if not items:
        print("no videos found")
        return 1
    write_json(cache, items)
    return run(args, items[:args.limit])


# ---------- tools and questions ----------

TOOLS = {  # name: (winget id, download page, folders it is commonly installed in)
    "ffmpeg": ("Gyan.FFmpeg", "https://www.gyan.dev/ffmpeg/builds/",
               [r"%LOCALAPPDATA%\Microsoft\WinGet\Links", r"C:\ffmpeg\bin"]),
    "ffprobe": ("Gyan.FFmpeg", "https://www.gyan.dev/ffmpeg/builds/",
                [r"%LOCALAPPDATA%\Microsoft\WinGet\Links", r"C:\ffmpeg\bin"]),
    "tesseract": ("UB-Mannheim.TesseractOCR", "https://github.com/UB-Mannheim/tesseract/wiki",
                  [r"%ProgramFiles%\Tesseract-OCR", r"%LOCALAPPDATA%\Programs\Tesseract-OCR"]),
    "node": ("OpenJS.NodeJS.LTS", "https://nodejs.org/", [r"%ProgramFiles%\nodejs"]),
}


def registry_path():
    """PATH as a newly opened window would see it, so a fresh install is found."""
    import winreg
    parts = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE,
                       r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(root, key) as handle:
                parts += os.path.expandvars(winreg.QueryValueEx(handle, "Path")[0]).split(";")
        except OSError:
            pass
    return [p for p in parts if p]


def find_tool(name):
    """Locate a tool, check that it runs, and put its folder on this process's PATH."""
    found = shutil.which(name)
    if not found:
        folders = [os.path.expandvars(f) for f in TOOLS[name][2]] + registry_path()
        winget = Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"))
        folders += [str(p.parent) for p in winget.glob(f"*/**/{name}.exe")]
        found = shutil.which(name, path=os.pathsep.join(folders))
    if not found:
        return None
    try:
        subprocess.run([found, "-version" if name.startswith("ff") else "--version"],
                       capture_output=True, check=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    folder = os.path.dirname(found)
    if folder not in os.environ["PATH"].split(os.pathsep):
        os.environ["PATH"] = folder + os.pathsep + os.environ["PATH"]
    return found


def missing_tools(online, lang):
    names = ["ffmpeg", "ffprobe", "tesseract"] + (["node"] if online else [])
    missing = [n for n in names if not find_tool(n)]
    if "tesseract" not in missing:
        listed = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True)
        wanted = "hin" if lang == "hi" else "eng"
        if wanted not in listed.stdout.split() + listed.stderr.split():
            missing.append(f"Tesseract language data '{wanted}'")
    return missing


def ask(question):
    try:
        return input(question).strip()
    except EOFError:
        raise SystemExit("\nstopped: no answer given")


def setup_tools(online, lang):
    """Offer to install what is missing. Nothing is installed without a Y."""
    winget = os.environ.get("L2P_WINGET") or shutil.which("winget")
    for name in missing_tools(online, lang):
        if name not in TOOLS:
            print(f"Missing: {name}. Run the Tesseract installer again and select that language.")
            return False
        if find_tool(name):  # installed a moment ago together with another tool
            continue
        package, page, _ = TOOLS[name]
        print(f"\n{name} is not installed (or does not run).")
        if not winget:
            print(f"Download and install it from {page}, then start again.")
            return False
        if ask(f"Install it now with winget ({package})? [y/N] ").lower() != "y":
            print(f"Not installed. Get it from {page}, then start again.")
            return False
        subprocess.run([winget, "install", "-e", "--id", package,
                        "--accept-source-agreements", "--accept-package-agreements"])
        if not find_tool(name):
            print(f"{name} still cannot be found. Close this window and start again, "
                  f"or install it from {page}.")
            return False
        print(f"{name} is ready.")
    return True


def dropped_path():
    """The folder dragged onto Start.bat, read from the command line Windows built."""
    line = os.environ.get("L2P_CMDLINE", "")
    at = line.lower().find("start.bat")
    if at >= 0 and " /c " in line.lower():
        rest = line[at + len("start.bat"):]
        if rest.startswith('"'):  # closing quote of the .bat path, and the outer quote at the end
            rest = rest[1:].rstrip()
            rest = rest[:-1] if rest.endswith('"') else rest
    else:
        rest = os.environ.get("L2P_ARG1", "")
    rest = rest.strip()
    if rest.startswith('"'):
        rest = rest[1:].split('"')[0]
    return rest


def pick_folder(title):
    try:
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(title=title, parent=root, mustexist=True)
        root.destroy()
    except Exception as error:
        print(f"the folder window could not open ({error})")
        chosen = ask("Type or paste the folder path: ").strip('"')
    return chosen


def wizard(args):
    print("\nLecture videos to PDF notes\n")
    dropped = dropped_path()
    if dropped:
        if not Path(dropped).is_dir():
            print(f"That is not a folder: {dropped}\nDrag the folder that holds the videos and captions.")
            return 2
        args.input = Path(dropped).resolve()
        print(f"Video folder: {args.input}")
    while not (args.input or args.url):
        choice = ask("1 = YouTube link (video or playlist)\n2 = a folder of videos on this computer\n"
                     "Type 1 or 2: ")
        if choice == "1":
            link = ask("Paste the link and press Enter: ").strip('"')
            if re.match(r"https?://(www\.|m\.)?(youtube\.com|youtu\.be)/", link):
                args.url = link
            else:
                print("That does not look like a YouTube link.")
        elif choice == "2":
            chosen = pick_folder("Choose the folder with the lecture videos")
            if chosen:
                args.input = Path(chosen).resolve()
                print(f"Video folder: {args.input}")
    if args.input:
        default = args.input / "Lecture PDFs"
    else:
        default = Path.home() / "Lecture PDFs" / safe_name(source_key(args.url, None).split(":", 1)[1])
    answer = ask(f"\nSave the PDFs in: {default}\nPress Enter to accept, or type B to choose another folder: ")
    if answer.lower() == "b":
        default = Path(pick_folder("Choose where to save the PDFs") or default)
    args.output = default.resolve()
    args.work_dir = args.work_dir or args.output
    global LECTURER_FILTER
    print("\nScreenshots that show only the lecturer are normally removed. The rule looks for a teal studio "
          "background.\nAnswer n if the slides in your course are mostly teal; the PDFs may then get many "
          "lecturer frames.")
    LECTURER_FILTER = ask("Remove lecturer-only frames? [Y/n] ").lower() != "n"
    if not setup_tools(bool(args.url), args.lang):
        return 2
    code = start(args)
    if code in (0, 1) and (args.work_dir / "work" / "playlist.json").exists():
        verify(args.output, args.work_dir, read_json(args.work_dir / "work" / "playlist.json"))
        print(f"\nYour PDFs are in: {args.output}")
        if not os.environ.get("L2P_NO_OPEN"):
            os.startfile(args.output)
    return code


def arguments():
    parser = argparse.ArgumentParser(
        description="Turn lecture videos into PDF notes: screenshots beside the original captions. "
                    "With no arguments it asks what to do.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--url", help="YouTube video or playlist link")
    source.add_argument("--input", type=Path, help="folder of downloaded videos and .vtt/.srt captions")
    parser.add_argument("--output", type=Path, help="folder for the PDFs")
    parser.add_argument("--work-dir", type=Path, help="folder for downloads and checkpoints (default: output)")
    parser.add_argument("--lang", default="en", help="caption language (default: en)")
    parser.add_argument("--workers", type=int, default=WORKERS, choices=range(1, 9),
                        help="parallel image/OCR threads (default: 2)")
    parser.add_argument("--limit", type=int, help="convert only the first N lectures")
    parser.add_argument("--fresh", action="store_true",
                        help="set earlier results aside and convert again (the default is to resume)")
    parser.add_argument("--no-lecturer-filter", action="store_true",
                        help="keep frames that the teal-studio lecturer rule would remove")
    parser.add_argument("--check", action="store_true", help="list videos and captions; convert nothing")
    parser.add_argument("--verify", action="store_true", help="re-check the finished PDFs")
    parser.add_argument("--wizard", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--lecture", type=int, help=argparse.SUPPRESS)
    parser.add_argument("--fetch", type=int, help=argparse.SUPPRESS)
    return parser


def main():
    global WORKERS, LECTURER_FILTER
    parser = arguments()
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    logging.getLogger("fontTools").setLevel(logging.ERROR)
    for name in ("OMP_THREAD_LIMIT", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(name, "1")
    ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    WORKERS, LECTURER_FILTER = args.workers, not args.no_lecturer_filter

    if args.output:
        args.output = args.output.resolve()
    args.work_dir = args.work_dir.resolve() if args.work_dir else args.output
    if args.input:
        args.input = args.input.resolve()
        if not args.input.is_dir():
            parser.error(f"not a folder: {args.input}")

    if args.lecture or args.fetch:
        return one_stage(args)
    if args.wizard or len(sys.argv) == 1:
        return wizard(args)
    if args.verify:
        if not args.output:
            parser.error("--verify needs --output")
        items = read_json(args.work_dir / "work" / "playlist.json")
        if not items:
            parser.error("nothing has been converted into that folder")
        missing = missing_tools(False, args.lang)
        if missing:
            return report_missing(missing)
        return verify(args.output, args.work_dir, items[:args.limit])
    if not (args.url or args.input):
        parser.error("give --url or --input")
    if args.check:
        if args.url and not find_tool("node"):
            return report_missing(["node"])
        return check(args)
    if not args.output:
        parser.error("--output is required")
    missing = missing_tools(bool(args.url), args.lang)
    if missing:
        return report_missing(missing)
    return start(args)


def report_missing(missing):
    for name in missing:
        hint = f"winget install -e --id {TOOLS[name][0]}  or  {TOOLS[name][1]}" if name in TOOLS else ""
        print(f"Missing: {name}  {hint}")
    print("Install it, open a new window and try again, or double-click Start.bat.")
    return 2


def one_stage(args):
    """A child process: download one lecture, or convert one."""
    base = args.work_dir
    number = args.fetch or args.lecture
    items = read_json(base / "work" / "playlist.json")
    item = next(i for i in items if i["number"] == number)
    work = base / "work" / item["id"]
    work.mkdir(parents=True, exist_ok=True)
    missing = missing_tools("video" not in item, args.lang)
    if missing:
        return report_missing(missing)
    if args.fetch:
        lock = hold_lock(base / "fetch.lock", wait=True)
        if not (work / "download.json").exists():
            wait_online()  # before the stall timer starts
        watchdog(base, item, "fetch")
        stage(work, "download and captions", lambda: fetch(base, item, args.lang))
        return 0
    lock = hold_lock(base / "lecture.lock", wait=True)  # never two conversions
    try:
        if "video" in item or not (work / "download.json").exists():
            fetch_lock = hold_lock(base / "fetch.lock", wait=True)
            stage(work, "download and captions", lambda: fetch(base, item, args.lang))
            fetch_lock.close()
        watchdog(base, item, "lecture")
        process(args.output, base, item, args.lang)
        (work / "failed.json").unlink(missing_ok=True)
        return 0
    except Exception as error:
        write_json(work / "failed.json", {"reason": str(error)[:1500]})
        print(f"  FAILED: {str(error)[:600]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
