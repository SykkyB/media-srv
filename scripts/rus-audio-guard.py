#!/usr/bin/env python3
"""Daily guard for Russian audio in the Radarr movie library.

Why: Radarr grabs a non-Russian release when RuTracker is unreachable at the
moment of "search on add" (Prowlarr answers 429 while rutracker.org flaps), or
when the English WEB-DL simply appears weeks before the Russian dub. After that
nothing re-searches: RSS only sees new torrents and Radarr's "cutoff unmet"
list ignores custom-format score. This script closes that gap.

What it does, once a day:
  1. For every monitored movie with a file: take Radarr's custom-format score
     of the file (CF < CF_MIN means Radarr itself does not consider it Russian
     and *would* upgrade it) and ffprobe the file via the bazarr container for
     a `rus` audio track.
  2. Movie is a candidate when BOTH say "no Russian": CF < CF_MIN and no rus
     track. Files with Russian audio but a Latin filename (CF 0..4) are left
     alone — Radarr would otherwise replace a perfectly good file. Files whose
     tracks carry no language tag at all (AVI, single-track Russian originals)
     are reported as "unknown" and never searched.
  3. Candidates (newest first, at most MAX_SEARCH) go to Radarr's MoviesSearch
     command — the same thing as the "Search" button: every indexer, every
     title variant, full decision logic (profile, CF scores, upgrade rules).
     The script never picks or grabs a release itself.
  4. Telegram card (flint2_watchdog_bot, same creds as the watchdog) with what
     was searched and what Radarr grabbed. Quiet when there is nothing to do.
     Movies older than STALE_DAYS without Russian are searched and reported
     only on Mondays so a film that has no dub at all does not nag daily.

Skips: unmonitored movies, movies with an active queue item (already
downloading), tmdbIds listed in IGNORE_FILE (one per line, `#` comments).

Usage: rus-audio-guard.py [--dry-run] [--report-only] [--max N] [--verbose] [--force ID,ID]
  --dry-run      print the plan, no search, no Telegram
  --report-only  Telegram report only, no search
  --force        treat these Radarr movie ids as candidates (end-to-end test of
                 search + report; pick a movie with CF ≥ cutoff so Radarr grabs nothing)
"""
import argparse
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

RADARR_URL = os.environ.get("RADARR_URL", "http://127.0.0.1:7878")
RADARR_CONFIG = os.environ.get("RADARR_CONFIG", "/opt/appdata/radarr/config.xml")
FFPROBE_CONTAINER = os.environ.get("FFPROBE_CONTAINER", "bazarr")  # only container with ffprobe
IGNORE_FILE = os.environ.get("IGNORE_FILE", "/opt/appdata/rus-audio-guard/ignore.txt")
TG_ENV = os.path.expanduser(os.environ.get("TG_ENV", "~/watchdog/config.env"))
TZ_NAME = os.environ.get("TZ_NAME", "Asia/Tbilisi")
CF_MIN = int(os.environ.get("CF_MIN", "100"))        # = cutoffFormatScore in the Radarr profiles
STALE_DAYS = int(os.environ.get("STALE_DAYS", "60"))  # older than this → Mondays only
COMMAND_TIMEOUT = 15 * 60                              # MoviesSearch over 6 indexers can take minutes
SEP = "━━━━━━━━━━━━━━━━"

CYRILLIC = re.compile("[Ѐ-ӿ]")


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


# ---------- Radarr ----------
def radarr_key():
    m = re.search(r"<ApiKey>(.*?)</ApiKey>", open(RADARR_CONFIG).read())
    if not m:
        sys.exit(f"no ApiKey in {RADARR_CONFIG}")
    return m.group(1)


class Radarr:
    def __init__(self):
        self.h = {"X-Api-Key": radarr_key(), "Content-Type": "application/json"}

    def _req(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{RADARR_URL}/api/v3/{path}", data=data, headers=self.h, method=method)
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
        return json.loads(raw) if raw else None

    def get(self, path):
        return self._req("GET", path)

    def post(self, path, body):
        return self._req("POST", path, body)


# ---------- ffprobe ----------
def audio_tracks(path):
    """Return list of (language, title) for audio streams, or None if ffprobe failed."""
    cmd = ["docker", "exec", FFPROBE_CONTAINER, "ffprobe", "-v", "error", "-select_streams", "a",
           "-show_entries", "stream=codec_name:stream_tags=language,title", "-of", "json", path]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        return None
    try:
        streams = json.loads(p.stdout)["streams"]
    except (ValueError, KeyError):
        return None
    out = []
    for s in streams:
        t = s.get("tags", {})
        out.append((t.get("language", "").lower(), t.get("title", "")))
    return out


def classify(tracks):
    """'rus' | 'none' | 'unknown' (no language tags at all, e.g. AVI)."""
    if not tracks:
        return "unknown"
    for lang, title in tracks:
        if lang.startswith("ru") or "rus" in title.lower() or CYRILLIC.search(title):
            return "rus"
    if all(lang in ("", "und") for lang, _ in tracks):
        return "unknown"
    return "none"


# ---------- Telegram ----------
def load_tg():
    env = {}
    try:
        for line in open(TG_ENV):
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip().removeprefix("export ")] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        return None
    token, chat = env.get("TG_TOKEN") or env.get("BOT_TOKEN"), env.get("TG_CHAT_ID") or env.get("CHAT_ID")
    if not token or not chat:
        return None
    return token, chat, env.get("HOST_LABEL") or os.uname().nodename


def send_card(tg, icon, title, lines):
    token, chat, host = tg
    ts = subprocess.run(["date", "+%Y-%m-%d %H:%M:%S %Z"], env={**os.environ, "TZ": TZ_NAME},
                        capture_output=True, text=True).stdout.strip()
    text = (f"{icon} <b>{title}</b> (media-srv)\n{SEP}\n"
            f"🖥 <b>From:</b> {html.escape(host)}\n"
            f"🔍 <b>Source:</b> rus-audio-guard (Radarr CF + ffprobe)\n"
            + "\n".join(lines) +
            f"\n🕒 <b>Time:</b> {ts}")
    data = urllib.parse.urlencode({"chat_id": chat, "parse_mode": "HTML", "text": text}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=10).read()
    except Exception as e:  # report failure must never fail the run
        log("telegram send failed:", e)


# ---------- main ----------
def load_ignore():
    ids = set()
    try:
        for line in open(IGNORE_FILE):
            line = line.split("#", 1)[0].strip()
            if line.isdigit():
                ids.add(int(line))
    except FileNotFoundError:
        pass
    return ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--max", type=int, default=int(os.environ.get("MAX_SEARCH", "5")))
    ap.add_argument("--verbose", "-v", action="store_true")
    ap.add_argument("--force", default="", help="comma-separated Radarr movie ids (test)")
    args = ap.parse_args()
    force = {int(x) for x in args.force.split(",") if x.strip().isdigit()}

    r = Radarr()
    ignore = load_ignore()
    now = dt.datetime.now(dt.timezone.utc)
    monday = now.weekday() == 0
    queued = {q["movieId"] for q in r.get("queue?pageSize=200")["records"]}

    searched, stale, unknown, skipped_q, ok = [], [], [], [], 0
    for m in sorted(r.get("movie"), key=lambda x: x.get("added", ""), reverse=True):
        if not m.get("hasFile") or not m.get("movieFile"):
            continue
        files = r.get(f"moviefile?movieId={m['id']}")
        if not files:
            continue
        f = files[0]
        cf = f.get("customFormatScore") or 0
        label = f"{m['title']} ({m['year']})"
        tracks = audio_tracks(f["path"])
        if tracks is None:
            log(f"ffprobe failed: {label} {f['path']}")
            continue
        kind = classify(tracks)
        if args.verbose:
            log(f"{kind:7} cf={cf:<4} {label} | {tracks}")
        if m["id"] in force:
            kind = "none"
        elif kind == "rus" or cf >= CF_MIN:
            ok += 1
            continue
        if m["tmdbId"] in ignore:
            continue
        age = (now - dt.datetime.fromisoformat(f["dateAdded"].replace("Z", "+00:00"))).days
        entry = {"id": m["id"], "tmdb": m["tmdbId"], "label": label, "age": age, "cf": cf, "tracks": tracks}
        if kind == "unknown":
            unknown.append(entry)
        elif not m.get("monitored"):
            continue
        elif m["id"] in queued:
            skipped_q.append(entry)
        elif age > STALE_DAYS:
            stale.append(entry)
        else:
            searched.append(entry)

    # stale ones only on Mondays, after the fresh ones
    todo = (searched + (stale if monday else []))[:args.max]
    log(f"ok={ok} candidates={len(searched)} stale={len(stale)} unknown={len(unknown)} "
        f"queued={len(skipped_q)} → searching {len(todo)}")
    for e in todo:
        log(f"  search: {e['label']} cf={e['cf']} age={e['age']}d")
    for e in unknown:
        log(f"  unknown (no language tags): {e['label']} cf={e['cf']} tmdb-ignore via {IGNORE_FILE}")

    if args.dry_run:
        return

    grabbed = []
    if todo and not args.report_only:
        started = now
        cmd = r.post("command", {"name": "MoviesSearch", "movieIds": [e["id"] for e in todo]})
        deadline = time.time() + COMMAND_TIMEOUT
        status = cmd.get("status")
        while status not in ("completed", "failed", "aborted", "cancelled") and time.time() < deadline:
            time.sleep(10)
            status = r.get(f"command/{cmd['id']}").get("status")
        log(f"MoviesSearch #{cmd['id']}: {status}")
        ids = {e["id"] for e in todo}
        hist = r.get("history?page=1&pageSize=50&sortKey=date&sortDirection=descending&eventType=1")["records"]
        for h in hist:
            if h["movieId"] in ids and dt.datetime.fromisoformat(h["date"].replace("Z", "+00:00")) >= started:
                grabbed.append((h["movieId"], h.get("sourceTitle", ""), h.get("customFormatScore")))
                ids.discard(h["movieId"])

    # report: only when something was searched, or on Mondays when there is anything to show
    weekly = monday and (stale or unknown)
    if not todo and not weekly:
        log("nothing to report")
        return
    tg = load_tg()
    if not tg:
        log("no Telegram creds, report skipped")
        return
    by_id = {e["id"]: e for e in searched + stale}
    lines = []
    if grabbed:
        lines.append("✅ <b>Нашёл русский, качается:</b>")
        for mid, title, cf in grabbed:
            lines.append(f"  • {html.escape(by_id[mid]['label'])} → {html.escape(title[:70])} (cf {cf})")
    not_found = [e for e in todo if e["id"] not in {g[0] for g in grabbed}]
    if not_found:
        lines.append("🔎 <b>Искал, русского пока нет:</b>" if not args.report_only else "📋 <b>Без русской дорожки:</b>")
        for e in not_found:
            lines.append(f"  • {html.escape(e['label'])} — {e['age']} дн. без рус (cf {e['cf']})")
    if skipped_q:
        lines.append("⏬ <b>Уже качается:</b> " + ", ".join(html.escape(e["label"]) for e in skipped_q))
    waiting = [e for e in stale if e not in todo]
    if weekly and waiting:
        lines.append(f"🕰 <b>Давно без рус (&gt;{STALE_DAYS} дн.), не искал — лимит {args.max}/день:</b>")
        for e in waiting:
            lines.append(f"  • {html.escape(e['label'])} — {e['age']} дн.")
    if weekly and unknown:
        lines.append("❔ <b>Нет языковых тегов (AVI/одна дорожка) — проверьте, внесите tmdbId в ignore:</b>")
        for e in unknown:
            lines.append(f"  • {html.escape(e['label'])} (tmdb {e['tmdb']})")
    icon = "🟢" if grabbed and not not_found else ("🟡" if todo else "ℹ️")
    send_card(tg, icon, "RUS AUDIO GUARD" + (" — TEST (--force)" if force else ""), lines)
    log("report sent")


if __name__ == "__main__":
    main()
