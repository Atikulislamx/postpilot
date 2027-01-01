#!/usr/bin/env python3
"""
PostPilot by Atikul Islam Rabbi - open source automation for
Facebook and YouTube (Instagram/TikTok planned).

Developed by Atikul Islam Rabbi - https://atikulislam.me

Pick a folder of videos, choose platforms and daily posting times, and
the app uploads/schedules them automatically with generated captions
and hashtags. Uses only the official APIs of each platform:

- Facebook Page : Meta Graph API (scheduled_publish_time)
- Instagram     : Meta Graph API (Reels container + publish)
- YouTube       : YouTube Data API v3 (resumable upload, publishAt)
- TikTok        : Content Posting API (needs an approved TikTok app)

Your tokens stay on your own computer (config.json next to the app,
never uploaded anywhere). MIT License - free for anyone to use.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import re
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

APP_NAME = "PostPilot by Atikul Islam Rabbi"
VERSION = "1.1.0"
MAX_SCHEDULED = 50  # hard cap: at most 50 videos scheduled at once
CREDIT = "Developed by Atikul Islam Rabbi"
CREDIT_URL = "https://atikulislam.me"
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}

BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) \
    else Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "scheduler_state.json"

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None


# ---------------------------------------------------------------- captions
CAPTION_TEMPLATES_BN = [
    "আজকের ভিডিওটা দেখে মন ভালো হয়ে যাবে 😊 শেষ পর্যন্ত দেখো!",
    "এটা না দেখলে মিস করবে! 🔥 তোমার মতামত কমেন্টে জানাও 👇",
    "প্রতিদিনের মতো আজও নতুন ভিডিও 🎬 ভালো লাগলে শেয়ার করো ❤️",
    "শেষের অংশটা সবচেয়ে মজার 😄 পুরোটা দেখো!",
    "তোমাদের জন্য আজকের স্পেশাল ভিডিও ✨ কেমন লাগলো জানাও!",
    "এই ভিডিওটা তোমার দিনটা বদলে দেবে 💫 দেখে নাও!",
    "বন্ধুদের ট্যাগ করো যাদের এটা দেখা উচিত 👇",
    "আরেকটা দারুণ ভিডিও তোমাদের জন্য 🎥 লাইক দিতে ভুলো না!",
    "মনোযোগ দিয়ে দেখো, শেষে চমক আছে 👀",
    "আজকের পর্ব হাজির! 🔥 আগেরগুলোর চেয়েও ভালো",
]
CAPTION_TEMPLATES_EN = [
    "Watch till the end! 🔥 Tell me your thoughts in the comments 👇",
    "Today's video is here 🎬 Like and share if you enjoyed it ❤️",
    "You don't want to miss this one ✨ Watch now!",
    "Tag a friend who needs to see this 👇",
    "New video alert! 🎥 What do you think?",
]
HASHTAG_SETS = [
    ["#viral", "#trending", "#foryou", "#বাংলা", "#ভাইরাল", "#reels", "#fyp"],
    ["#bangla", "#bangladesh", "#viralvideo", "#trendingnow", "#foryoupage", "#reelsfb"],
    ["#ভিডিও", "#বাংলাদেশ", "#viral", "#explore", "#shorts", "#tiktokbangladesh"],
    ["#fypシ", "#viralreels", "#banglavideo", "#trending", "#foryou", "#share"],
    ["#reelsviral", "#bangla", "#dhaka", "#viralpost", "#explorepage", "#fyp"],
]


def clean_title(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"[_-]+", " ", stem)
    stem = re.sub(r"\b\d{10,}\b", "", stem)          # strip long IDs
    stem = re.sub(r"\s+", " ", stem).strip(" .")
    return stem[:80] if stem else "New Video"


def generate_caption(filename: str, language: str = "bn",
                     custom_template: str = "", seed: Optional[int] = None) -> str:
    """Build a caption + hashtag block for one video."""
    rng = random.Random(seed)
    title = clean_title(filename)
    if custom_template.strip():
        body = custom_template.replace("{title}", title)
    else:
        pool = CAPTION_TEMPLATES_BN if language == "bn" else CAPTION_TEMPLATES_EN
        body = rng.choice(pool)
        if title and title.lower() not in ("new video",):
            body = f"{title}\n\n{body}"
    tags = " ".join(rng.choice(HASHTAG_SETS))
    return f"{body}\n\n{tags}"


# ------------------------------------------------------------------- queue
@dataclass
class QueueItem:
    path: str
    caption: str = ""
    platforms: list = field(default_factory=list)
    scheduled_at: str = ""          # ISO local time
    status: str = "pending"         # pending | done | failed | skipped
    results: dict = field(default_factory=dict)
    error: str = ""


def scan_folder(folder: str) -> list[str]:
    root = Path(folder)
    if not root.is_dir():
        return []
    found, seen = [], set()
    for p in sorted(root.rglob("*")):
        if (p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
                and "Scheduled_PostPilot" not in p.parts):
            key = (p.name.lower(), p.stat().st_size)
            if key in seen:      # same file copied twice - skip duplicate
                continue
            seen.add(key)
            found.append(str(p))
    return found


def build_schedule(paths: list[str], platforms: list[str], times: list[str],
                   language: str = "bn", custom_template: str = "",
                   start: Optional[datetime] = None) -> list[QueueItem]:
    """Assign each video to the next daily slot (e.g. ['13:00', '21:00'])."""
    start = start or datetime.now()
    slots = sorted(times) or ["13:00", "21:00"]
    items: list[QueueItem] = []
    day = start.date()
    slot_index = 0
    # skip slots already past today
    while True:
        hh, mm = (int(x) for x in slots[slot_index].split(":"))
        if datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm) > start:
            break
        slot_index += 1
        if slot_index >= len(slots):
            slot_index = 0
            day += timedelta(days=1)
            break
    for i, path in enumerate(paths):
        hh, mm = (int(x) for x in slots[slot_index].split(":"))
        when = datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm)
        items.append(QueueItem(
            path=path,
            caption=generate_caption(path, language, custom_template, seed=i),
            platforms=list(platforms),
            scheduled_at=when.isoformat(timespec="minutes"),
        ))
        slot_index += 1
        if slot_index >= len(slots):
            slot_index = 0
            day += timedelta(days=1)
    return items


# ------------------------------------------------------------------ config
DEFAULT_CONFIG = {
    "facebook": {"page_id": "", "access_token": ""},
    "instagram": {"ig_user_id": "", "access_token": ""},
    "youtube": {"client_id": "", "client_secret": "", "refresh_token": ""},
    "tiktok": {"access_token": ""},
    "settings": {"times": ["13:00", "21:00"], "language": "bn",
                 "custom_template": "", "folder": ""},
}


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            merged = json.loads(json.dumps(DEFAULT_CONFIG))
            for key, value in data.items():
                if isinstance(value, dict) and key in merged:
                    merged[key].update(value)
                else:
                    merged[key] = value
            return merged
        except Exception:
            pass
    return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(config: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(config, indent=2, ensure_ascii=False),
                           encoding="utf-8")


def load_state() -> list[QueueItem]:
    if STATE_PATH.exists():
        try:
            raw = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            return [QueueItem(**item) for item in raw]
        except Exception:
            pass
    return []


def save_state(items: list[QueueItem]) -> None:
    STATE_PATH.write_text(json.dumps([asdict(i) for i in items], indent=2,
                                     ensure_ascii=False), encoding="utf-8")


# --------------------------------------------------------------- platforms
LogFn = Callable[[str], None]


def _require_requests() -> None:
    if requests is None:
        raise RuntimeError("The 'requests' package is missing. "
                           "Install it with: pip install requests")


def facebook_upload(cfg: dict, item: QueueItem, log: LogFn) -> str:
    """Upload to a Facebook Page, scheduled at item.scheduled_at."""
    _require_requests()
    page_id, token = cfg["page_id"].strip(), cfg["access_token"].strip()
    if not page_id or not token:
        raise RuntimeError("Facebook Page ID / access token not set (Settings tab).")
    when = datetime.fromisoformat(item.scheduled_at)
    unix = int(when.timestamp())
    log(f"[Facebook] Uploading {Path(item.path).name} (scheduled {item.scheduled_at}) ...")
    with open(item.path, "rb") as fh:
        resp = requests.post(
            f"https://graph.facebook.com/v21.0/{page_id}/videos",
            data={"access_token": token, "description": item.caption,
                  "published": "false", "scheduled_publish_time": unix},
            files={"source": fh}, timeout=1800)
    data = resp.json()
    if resp.status_code != 200 or "id" not in data:
        raise RuntimeError(f"Facebook: {data.get('error', {}).get('message', resp.text[:300])}")
    return f"https://www.facebook.com/{data['id']}"


def instagram_upload(cfg: dict, item: QueueItem, log: LogFn,
                     public_video_url: str = "") -> str:
    """Publish a Reel. Instagram's API needs a public video URL, so the
    file must first be hosted somewhere reachable (see README)."""
    _require_requests()
    ig_id, token = cfg["ig_user_id"].strip(), cfg["access_token"].strip()
    if not ig_id or not token:
        raise RuntimeError("Instagram user ID / access token not set (Settings tab).")
    if not public_video_url:
        raise RuntimeError(
            "Instagram API needs a public video URL. Host the file (your "
            "website / Drive direct link) - see README 'Instagram' section.")
    log("[Instagram] Creating Reel container ...")
    resp = requests.post(
        f"https://graph.facebook.com/v21.0/{ig_id}/media",
        data={"access_token": token, "media_type": "REELS",
              "video_url": public_video_url, "caption": item.caption},
        timeout=120)
    data = resp.json()
    if "id" not in data:
        raise RuntimeError(f"Instagram: {data.get('error', {}).get('message', resp.text[:300])}")
    container = data["id"]
    for _ in range(60):  # wait for processing, up to ~10 minutes
        time.sleep(10)
        check = requests.get(f"https://graph.facebook.com/v21.0/{container}",
                             params={"access_token": token, "fields": "status_code"},
                             timeout=60).json()
        if check.get("status_code") == "FINISHED":
            break
        if check.get("status_code") == "ERROR":
            raise RuntimeError("Instagram: video processing failed.")
    resp = requests.post(
        f"https://graph.facebook.com/v21.0/{ig_id}/media_publish",
        data={"access_token": token, "creation_id": container}, timeout=120)
    data = resp.json()
    if "id" not in data:
        raise RuntimeError(f"Instagram publish: {data.get('error', {}).get('message', resp.text[:300])}")
    return f"instagram media {data['id']}"


def youtube_upload(cfg: dict, item: QueueItem, log: LogFn) -> str:
    """Resumable upload via YouTube Data API v3, scheduled with publishAt."""
    _require_requests()
    if not all(cfg[k].strip() for k in ("client_id", "client_secret", "refresh_token")):
        raise RuntimeError("YouTube client ID/secret/refresh token not set (Settings tab).")
    token_resp = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": cfg["client_id"].strip(),
        "client_secret": cfg["client_secret"].strip(),
        "refresh_token": cfg["refresh_token"].strip(),
        "grant_type": "refresh_token"}, timeout=60)
    access = token_resp.json().get("access_token")
    if not access:
        raise RuntimeError(f"YouTube auth: {token_resp.text[:300]}")
    when = datetime.fromisoformat(item.scheduled_at)
    publish_at = when.astimezone().isoformat()
    title = clean_title(item.path)[:95] or "New Video"
    body = {"snippet": {"title": title, "description": item.caption,
                        "categoryId": "22"},
            "status": {"privacyStatus": "private", "publishAt": publish_at,
                       "selfDeclaredMadeForKids": False}}
    size = os.path.getsize(item.path)
    log(f"[YouTube] Uploading {Path(item.path).name} (scheduled {item.scheduled_at}) ...")
    init = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos"
        "?uploadType=resumable&part=snippet,status",
        headers={"Authorization": f"Bearer {access}",
                 "Content-Type": "application/json",
                 "X-Upload-Content-Length": str(size),
                 "X-Upload-Content-Type": "video/*"},
        json=body, timeout=120)
    upload_url = init.headers.get("Location")
    if not upload_url:
        raise RuntimeError(f"YouTube init: {init.text[:300]}")
    with open(item.path, "rb") as fh:
        resp = requests.put(upload_url, data=fh,
                            headers={"Content-Type": "video/*"}, timeout=3600)
    data = resp.json()
    if "id" not in data:
        raise RuntimeError(f"YouTube upload: {resp.text[:300]}")
    return f"https://youtu.be/{data['id']}"


def tiktok_upload(cfg: dict, item: QueueItem, log: LogFn) -> str:
    """Direct post via TikTok Content Posting API (approved app required;
    unaudited apps can only post privately)."""
    _require_requests()
    token = cfg["access_token"].strip()
    if not token:
        raise RuntimeError("TikTok access token not set (Settings tab).")
    size = os.path.getsize(item.path)
    log(f"[TikTok] Uploading {Path(item.path).name} ...")
    init = requests.post(
        "https://open.tiktokapis.com/v2/post/publish/video/init/",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8"},
        json={"post_info": {"title": item.caption[:2200],
                            "privacy_level": "PUBLIC_TO_EVERYONE",
                            "disable_duet": False, "disable_comment": False,
                            "disable_stitch": False},
              "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                              "chunk_size": size, "total_chunk_count": 1}},
        timeout=120)
    data = init.json().get("data", {})
    upload_url, publish_id = data.get("upload_url"), data.get("publish_id")
    if not upload_url:
        raise RuntimeError(f"TikTok init: {init.text[:300]}")
    with open(item.path, "rb") as fh:
        resp = requests.put(upload_url, data=fh, headers={
            "Content-Type": "video/mp4",
            "Content-Range": f"bytes 0-{size - 1}/{size}"}, timeout=3600)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"TikTok upload: HTTP {resp.status_code}")
    return f"tiktok publish_id {publish_id}"


UPLOADERS = {"facebook": facebook_upload, "instagram": instagram_upload,
             "youtube": youtube_upload, "tiktok": tiktok_upload}


def run_item(config: dict, item: QueueItem, log: LogFn, dry_run: bool = False) -> None:
    errors = []
    for platform in item.platforms:
        if platform in item.results:
            continue
        try:
            if dry_run:
                log(f"[DRY RUN] Would post {Path(item.path).name} to {platform} "
                    f"at {item.scheduled_at}")
                item.results[platform] = "dry-run"
            else:
                last_exc = None
                for attempt in range(3):
                    try:
                        item.results[platform] = UPLOADERS[platform](
                            config[platform], item, log)
                        last_exc = None
                        break
                    except Exception as exc:
                        last_exc = exc
                        if attempt < 2:
                            wait = 30 * (attempt + 1)
                            log(f"[{platform}] Attempt {attempt + 1} failed, "
                                f"retrying in {wait}s ...")
                            time.sleep(wait)
                if last_exc is not None:
                    raise last_exc
                log(f"[{platform}] Done: {item.results[platform]}")
        except Exception as exc:  # keep going with other platforms
            errors.append(f"{platform}: {exc}")
            log(f"[ERROR] {platform}: {exc}")
    if dry_run:
        item.status = "pending"   # a test run never consumes the queue
        item.results = {}
        item.error = ""
        return
    if errors and len(errors) == len(item.platforms):
        item.status = "failed"
        item.error = "; ".join(errors)
    elif errors:
        item.status = "failed"
        item.error = "; ".join(errors)
    else:
        item.status = "done"
        item.error = ""


def move_to_scheduled(item: QueueItem, log: LogFn) -> None:
    """Move a successfully scheduled video into a 'Scheduled_PostPilot'
    subfolder next to it, so it can never be queued twice."""
    src = Path(item.path)
    if not src.exists():
        return
    dest_dir = src.parent / "Scheduled_PostPilot"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / src.name
    counter = 1
    while dest.exists():
        dest = dest_dir / f"{src.stem}_{counter}{src.suffix}"
        counter += 1
    shutil.move(str(src), str(dest))
    item.path = str(dest)
    log(f"[Moved] {src.name} -> Scheduled_PostPilot/")


# --------------------------------------------------------------------- GUI
def launch_gui() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    BG, PANEL, TEXT, MUTED = "#0b0b0f", "#1a1a22", "#ffffff", "#9a9aa5"
    ACCENT, CYAN = "#fe2c55", "#25f4ee"

    config = load_config()
    items: list[QueueItem] = load_state()
    stop_event = threading.Event()

    root = tk.Tk()
    root.title(f"{APP_NAME} v{VERSION}")
    root.geometry("980x680")
    root.configure(bg=BG)

    def label(parent, text, size=11, bold=False, color=TEXT, **kw):
        return tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color,
                        font=("Segoe UI", size, "bold" if bold else "normal"), **kw)

    def entry(parent, value="", show=None, width=46):
        e = tk.Entry(parent, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                     relief="flat", font=("Segoe UI", 11), width=width,
                     show=show or "")
        e.insert(0, value)
        return e

    def button(parent, text, command, accent=False):
        return tk.Button(parent, text=text, command=command, relief="flat",
                         bg=ACCENT if accent else PANEL, fg="white",
                         font=("Segoe UI", 11, "bold"), padx=14, pady=7,
                         cursor="hand2", activebackground=ACCENT if accent else "#26262f",
                         activeforeground="white")

    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=16, pady=(12, 4))
    label(header, "Post", 20, True).pack(side="left")
    label(header, "Pilot", 20, True, ACCENT).pack(side="left")
    label(header, "  by Atikul Islam Rabbi", 11, False, MUTED).pack(side="left")
    credit = label(header, CREDIT, 10, False, CYAN, cursor="hand2")
    credit.pack(side="right")
    credit.bind("<Button-1>", lambda _e: webbrowser.open(CREDIT_URL))

    style = ttk.Style()
    style.theme_use("default")
    style.configure("TNotebook", background=BG, borderwidth=0)
    style.configure("TNotebook.Tab", background=PANEL, foreground=TEXT,
                    padding=(18, 8), font=("Segoe UI", 11, "bold"))
    style.map("TNotebook.Tab", background=[("selected", ACCENT)])
    tabs = ttk.Notebook(root)
    tabs.pack(fill="both", expand=True, padx=16, pady=8)

    # ---- Queue tab
    queue_tab = tk.Frame(tabs, bg=BG)
    tabs.add(queue_tab, text="Queue")
    folder_var = tk.StringVar(value=config["settings"].get("folder", ""))
    row = tk.Frame(queue_tab, bg=BG); row.pack(fill="x", pady=6)
    label(row, "Video folder:").pack(side="left")
    tk.Entry(row, textvariable=folder_var, bg=PANEL, fg=TEXT,
             insertbackground=TEXT, relief="flat",
             font=("Segoe UI", 11)).pack(side="left", fill="x", expand=True, padx=8)

    def pick_folder():
        chosen = filedialog.askdirectory()
        if chosen:
            folder_var.set(chosen)
    button(row, "Browse", pick_folder).pack(side="left")

    row2 = tk.Frame(queue_tab, bg=BG); row2.pack(fill="x", pady=4)
    label(row2, "Platforms:").pack(side="left")
    platform_vars = {}
    for name in ("facebook", "youtube"):
        var = tk.BooleanVar(value=name == "facebook")
        platform_vars[name] = var
        tk.Checkbutton(row2, text=name.capitalize(), variable=var, bg=BG,
                       fg=TEXT, selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXT,
                       font=("Segoe UI", 11)).pack(side="left", padx=6)
    label(row2, "   Daily times (HH:MM, comma):").pack(side="left")
    times_entry = entry(row2, ", ".join(config["settings"].get("times", ["13:00", "21:00"])), width=18)
    times_entry.pack(side="left", padx=6)
    label(row2, "Caption:").pack(side="left")
    lang_var = tk.StringVar(value=config["settings"].get("language", "bn"))
    ttk.Combobox(row2, textvariable=lang_var, values=["bn", "en"],
                 width=5, state="readonly").pack(side="left", padx=6)
    move_var = tk.BooleanVar(value=True)
    tk.Checkbutton(row2, text="Move scheduled to Scheduled_PostPilot folder",
                   variable=move_var, bg=BG, fg=TEXT, selectcolor=PANEL,
                   activebackground=BG, activeforeground=TEXT,
                   font=("Segoe UI", 10)).pack(side="left", padx=10)
    dry_var = tk.BooleanVar(value=True)
    tk.Checkbutton(row2, text="Dry run (test, no upload)", variable=dry_var,
                   bg=BG, fg=CYAN, selectcolor=PANEL, activebackground=BG,
                   activeforeground=CYAN, font=("Segoe UI", 10)).pack(side="left", padx=10)

    queue_list = tk.Listbox(queue_tab, bg=PANEL, fg=TEXT, relief="flat",
                            font=("Consolas", 10), selectbackground=ACCENT)
    queue_list.pack(fill="both", expand=True, pady=8)

    log_box = tk.Text(queue_tab, height=7, bg=PANEL, fg=MUTED, relief="flat",
                      font=("Consolas", 10))
    log_box.pack(fill="x", pady=(0, 8))

    def log(message: str) -> None:
        root.after(0, lambda: (log_box.insert("end", message + "\n"),
                               log_box.see("end")))

    def refresh_queue() -> None:
        queue_list.delete(0, "end")
        for i, item in enumerate(items, 1):
            queue_list.insert("end", f"{i:4d}. [{item.status:7s}] {item.scheduled_at}  "
                                     f"{','.join(item.platforms)}  {Path(item.path).name}")
        pending = sum(1 for i in items if i.status == "pending")
        log(f"Queue: {len(items)} videos, {pending} pending.")

    def build_queue() -> None:
        paths = scan_folder(folder_var.get())
        if not paths:
            messagebox.showwarning(APP_NAME, "No videos found in that folder.")
            return
        platforms = [n for n, v in platform_vars.items() if v.get()]
        if not platforms:
            messagebox.showwarning(APP_NAME, "Select at least one platform.")
            return
        times = [t.strip() for t in times_entry.get().split(",") if t.strip()]
        try:
            for t in times:
                hh, mm = (int(x) for x in t.split(":"))
                assert 0 <= hh <= 23 and 0 <= mm <= 59
        except Exception:
            messagebox.showerror(APP_NAME, "Times must look like 13:00, 21:00")
            return
        done_paths = {i.path for i in items if i.status == "done"}
        paths = [p for p in paths if p not in done_paths]
        if len(paths) > MAX_SCHEDULED:
            log(f"PostPilot schedules at most {MAX_SCHEDULED} videos at once. "
                f"Taking the first {MAX_SCHEDULED} of {len(paths)} - build again "
                f"after they are posted to schedule the next batch.")
            paths = paths[:MAX_SCHEDULED]
        items.clear()
        items.extend(build_schedule(paths, platforms, times, lang_var.get(),
                                    config["settings"].get("custom_template", "")))
        config["settings"].update({"folder": folder_var.get(), "times": times,
                                   "language": lang_var.get()})
        save_config(config)
        save_state(items)
        refresh_queue()
        if items:
            log(f"Scheduled {len(items)} videos: {items[0].scheduled_at} -> "
                f"{items[-1].scheduled_at} ({len(times)} per day).")

    def worker() -> None:
        # Facebook/YouTube accept future scheduling at upload time, so we
        # can upload ahead. TikTok/Instagram post immediately, so those
        # items wait until their slot.
        while not stop_event.is_set():
            now = datetime.now()
            due = [i for i in items if i.status in ("pending", "failed")
                   and (set(i.platforms) <= {"facebook", "youtube"}
                        or datetime.fromisoformat(i.scheduled_at) <= now)]
            if not due:
                nxt = [i for i in items if i.status == "pending"]
                if not nxt:
                    log("All done. Scheduler stopped.")
                    break
                wait_s = max(5, min(300, (datetime.fromisoformat(
                    min(i.scheduled_at for i in nxt)) - now).total_seconds()))
                log(f"Waiting for next slot ... ({int(wait_s)}s)")
                if stop_event.wait(wait_s):
                    break
                continue
            for item in due:
                if stop_event.is_set():
                    break
                run_item(config, item, log, dry_run=dry_var.get())
                if item.status == "done" and move_var.get() and not dry_var.get():
                    try:
                        move_to_scheduled(item, log)
                    except Exception as exc:
                        log(f"[WARNING] Could not move {Path(item.path).name}: {exc}")
                save_state(items)
                root.after(0, refresh_queue)
                if dry_var.get():
                    time.sleep(0.05)
        root.after(0, lambda: start_btn.config(state="normal"))

    def start_scheduler() -> None:
        if not items:
            messagebox.showwarning(APP_NAME, "Build the queue first.")
            return
        stop_event.clear()
        start_btn.config(state="disabled")
        log("Scheduler started" + (" (DRY RUN - nothing will upload)" if dry_var.get() else " - real uploads") + ".")
        threading.Thread(target=worker, daemon=True).start()

    btn_row = tk.Frame(queue_tab, bg=BG); btn_row.pack(fill="x", pady=(0, 6))
    button(btn_row, "Build queue from folder", build_queue, accent=True).pack(side="left")
    start_btn = button(btn_row, "Start scheduler", start_scheduler, accent=True)
    start_btn.pack(side="left", padx=8)
    button(btn_row, "Stop", stop_event.set).pack(side="left")
    button(btn_row, "Retry failed",
           lambda: [setattr(i, "status", "pending") for i in items
                    if i.status == "failed"] or refresh_queue()).pack(side="left", padx=8)

    def preview_caption() -> None:
        sel = queue_list.curselection()
        if sel:
            messagebox.showinfo("Caption preview", items[sel[0]].caption)
    button(btn_row, "Preview caption", preview_caption).pack(side="left")

    # ---- Settings tab
    settings_tab = tk.Frame(tabs, bg=BG)
    tabs.add(settings_tab, text="Settings / API keys")
    fields: dict[str, dict[str, tk.Entry]] = {}
    sections = [
        ("facebook", "Facebook Page (Graph API)",
         [("page_id", "Page ID", False), ("access_token", "Page access token", True)]),
        ("instagram", "Instagram (Graph API, Business/Creator account)",
         [("ig_user_id", "Instagram user ID", False), ("access_token", "Access token", True)]),
        ("youtube", "YouTube (Data API v3 OAuth)",
         [("client_id", "Client ID", False), ("client_secret", "Client secret", True),
          ("refresh_token", "Refresh token", True)]),
        ("tiktok", "TikTok (Content Posting API, approved app)",
         [("access_token", "Access token", True)]),
    ]
    for key, title, rows in sections:
        label(settings_tab, title, 12, True, CYAN).pack(anchor="w", pady=(12, 2), padx=4)
        fields[key] = {}
        for field_name, field_label, secret in rows:
            r = tk.Frame(settings_tab, bg=BG); r.pack(fill="x", padx=4, pady=2)
            label(r, field_label, 10).pack(side="left")
            e = entry(r, config[key].get(field_name, ""),
                      show="*" if secret else None, width=64)
            e.pack(side="right", fill="x", expand=True, padx=8)
            fields[key][field_name] = e
    label(settings_tab, "Custom caption template (optional, use {title}):",
          10).pack(anchor="w", pady=(14, 2), padx=4)
    template_entry = entry(settings_tab, config["settings"].get("custom_template", ""), width=90)
    template_entry.pack(fill="x", padx=4)

    def save_settings() -> None:
        for key, rows in fields.items():
            for field_name, e in rows.items():
                config[key][field_name] = e.get().strip()
        config["settings"]["custom_template"] = template_entry.get()
        save_config(config)
        messagebox.showinfo(APP_NAME, "Saved to config.json on this computer only.\n"
                                      "Never share that file - it holds your tokens.")
    button(settings_tab, "Save settings", save_settings, accent=True).pack(pady=14)
    label(settings_tab, "Setup guides for each platform are in the README. "
                        "Tokens never leave your computer.", 10, False, MUTED).pack()

    footer = tk.Frame(root, bg=BG); footer.pack(fill="x", padx=16, pady=(0, 10))
    foot = label(footer, f"{CREDIT} · atikulislam.me · v{VERSION} · Open source (MIT)",
                 9, False, MUTED, cursor="hand2")
    foot.pack(side="right")
    foot.bind("<Button-1>", lambda _e: webbrowser.open(CREDIT_URL))

    refresh_queue()
    root.mainloop()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sample = build_schedule([f"/tmp/video_{i}.mp4" for i in range(5)],
                                ["facebook"], ["13:00", "21:00"],
                                start=datetime(2027, 1, 1, 10, 0))
        for it in sample:
            print(it.scheduled_at, "|", it.caption.splitlines()[0])
        assert sample[0].scheduled_at == "2027-01-01T13:00"
        assert sample[-1].scheduled_at == "2027-01-03T13:00"
        print("SELFTEST OK")
    else:
        launch_gui()
