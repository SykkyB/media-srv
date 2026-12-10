#!/usr/bin/env python3
"""media-ctl — детерминированные операции над медиа-стеком на ryzen.

Зачем: удаление фильма/сериала «с концами» — это 5 систем (Radarr/Sonarr,
qBittorrent, Seerr, Jellyfin, диск) и набор граблей. Скрипт делает всё сам и
одинаково каждый раз, чтобы вызывающему (человеку или локальной LLM) хватало
одной команды. Сам скрипт файлы НЕ удаляет: только вызывает API сервисов.

Команды:
  media-ctl.py list [ТЕКСТ]            что есть в библиотеке (ref, название, размер, просмотр)
  media-ctl.py delete REF              ПЛАН удаления, ничего не меняет; печатает код подтверждения
  media-ctl.py delete REF --confirm К  выполнить ровно тот план, что был показан

REF = movie:<id> или series:<id> из вывода list.

  media-ctl.py stuck                   что скачалось, но не попало в библиотеку (код раздачи, причина)
  media-ctl.py import КОД [--series N | --movie N] [--season N | --absolute]
                                       ПЛАН ручного импорта «файл → серия»; с --confirm К — выполнить

  media-ctl.py search REF [--season N] [--query ТЕКСТ]
                                       раздачи для тайтла: поиск Radarr/Sonarr + Prowlarr по рус. и ориг.
                                       названию; русская озвучка первой; номера кандидатов живут 1 час
  media-ctl.py grab REF № [--confirm К] ПЛАН закачки (размер, что внутри, перевод/аудио со страницы трекера);
                                       с --confirm — добавить раздачу
  media-ctl.py downloads               что сейчас качается

  media-ctl.py space                   чем занят диск: библиотека, закачки сверх неё, самое большое, раздачи без связи
                                       с библиотекой (старые версии после апгрейда, остатки удалённых тайтлов), файлы без раздачи
  media-ctl.py prune [КОД…] [--confirm К]  ПЛАН удаления таких раздач (всех или выбранных) вместе с данными; библиотека не меняется.
                                       Не берёт: качающиеся, стоящие в очереди Sonarr/Radarr, завершённые < 48 ч назад,
                                       и любые, где хоть один файл связан с библиотекой
  media-ctl.py audio [REF] [--season N] звуковые дорожки: без REF — что в библиотеке без русской (по данным Sonarr/Radarr,
                                       диск не читается); с REF — дорожки тайтла, для фильма и одного сезона ещё и названия
                                       дорожек (студия озвучки) через mediainfo
  media-ctl.py lookup НАЗВАНИЕ         найти фильм/сериал в базе (через Seerr, названия по-русски); отмечает, что уже на сервере
  media-ctl.py add № [--season N.. | --all] [--confirm К]
                                       ПЛАН добавления из последнего lookup; с --confirm — заявка в Seerr, тот сам
                                       отправляет в Radarr/Sonarr (аниме — в свою папку и профиль RUS-only)
  media-ctl.py doctor [REF]            проверка стека (диск, контейнеры, сервисы, трекеры, qBittorrent, очереди);
                                       с REF — почему этот тайтл не качается: отслеживание, выход, очередь, история, вывод
  media-ctl.py news [REF] [--season N]  что нового: вышедшие и не скачанные серии, даты следующих, новые сезоны;
                                       с REF — ещё и какие русские раздачи на трекерах покрывают недостающие серии

Обновление пака: если grab видит, что новая раздача — прежний пак с добавленными
сериями (то же имя папки, старые файлы совпадают по размеру), он заменяет раздачу
на месте: старый торрент убирается без файлов, новый добавляется в ту же папку
(useDownloadPath=false), докачиваются только новые файлы. Хоть один старый файл
другого размера — качаем целиком в отдельную папку (иначе qBittorrent перезапишет
файлы, на которые есть жёсткие ссылки из библиотеки — инцидент 2026-09-09).

Закачка: торрент-файл всегда сначала скачивается и разбирается (хэш, имя, файлы).
Отказ, если раздача уже в qBittorrent или не хватит места. Если папка с таким
именем уже есть на диске — качаем в отдельную (повторное добавление в ту же
папку перезаписывает файлы с жёсткими ссылками из библиотеки). Раздача, которую
*arr распознал, берётся через него (POST /release), иначе — напрямую в qBittorrent
с категорией radarr / tv-sonarr.

Импорт: ManualImport в Sonarr/Radarr жёсткой ссылкой (раздача остаётся жить).
Номера серий берутся из подсказки Sonarr, иначе из имени файла (S01E02 с любой
«Е», 1x02, «01. Название», «Название - 05»). Если в именах нет сезона — нужен
--season или --absolute; скрипт сам сезон не угадывает.

Что удаляется по плану:
  1. запись и файлы в Radarr/Sonarr (deleteFiles=true, без import exclusion);
  2. раздачи в qBittorrent вместе с данными: те, чьи файлы — хардлинки на
     библиотеку тайтла, те, что есть в истории/очереди тайтла (старые версии
     после апгрейда, недокачанное);
  3. запись media в Seerr (вместе с заявкой);
  4. Jellyfin: Library/Refresh и ожидание, пока тайтл исчезнет.

Защита:
  * без --confirm ничего не меняется; код = хэш плана, живёт 30 минут, и если
    план к моменту выполнения изменился — отказ и новый план;
  * раздача, в которой есть файлы ДРУГОГО тайтла (общий пак), не трогается;
  * раздачи, похожие только по названию, не трогаются — выводятся списком;
  * раздача, скачанная на несколько сезонов и уже не связанная с библиотекой,
    при удалении сезона не трогается (неизвестно, какие файлы чьи).

Удаление сезонов: delete series:<id> --season 2 3 [--confirm К]
  Sonarr: сезоны снимаются с отслеживания, файлы серий удаляются (episodefile/bulk).
  Раздача, все файлы которой относятся к удаляемым сезонам, удаляется целиком.
  Из общего пака убираются только файлы этих сезонов: filePrio=0 → удаление
  копий из папки раздачи (единственное место, где скрипт сам удаляет файлы;
  только тот же inode и только когда библиотека его отпустила) → recheck.
  Seerr не трогается. Пустые папки сезонов в библиотеке убираются.

Коды выхода: 0 — ок; 1 — ошибка вызова/отказ; 2 — выполнено частично.
"""
import argparse
import concurrent.futures
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

MEDIA_HOST = "/mnt/media"            # на хосте
MEDIA_CONT = "/data"                 # тот же диск внутри *arr/qBit контейнеров
LIB_ROOTS = ("movies", "tv", "anime")
APPDATA = "/opt/appdata"
RADARR_URL = "http://127.0.0.1:7878"
SONARR_URL = "http://127.0.0.1:8989"
SEERR_URL = "http://127.0.0.1:5055"
JELLYFIN_URL = "http://127.0.0.1:8096"
QBIT_CONTAINER = "qbittorrent"       # API без пароля только с 127.0.0.1 внутри контейнера
STATE_DIR = os.path.expanduser("~/.cache/media-ctl")
LOG_FILE = os.path.join(APPDATA, "media-ctl", "actions.log")
CONFIRM_TTL = 30 * 60
JELLYFIN_WAIT = 120
HANDOFF = "Сам ничего не чини — передай этот вывод Claude."


class Fail(Exception):
    pass


# ---------- helpers ----------
def gb(n):
    return f"{n / 2**30:.1f} ГБ"


def c2h(path):
    """container path (/data/...) -> host path (/mnt/media/...)"""
    if path == MEDIA_CONT or path.startswith(MEDIA_CONT + "/"):
        return MEDIA_HOST + path[len(MEDIA_CONT):]
    return path


def http(method, url, headers, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw.decode(errors="replace")


def arr_key(app):
    try:
        text = open(f"{APPDATA}/{app}/config.xml").read()
    except OSError as e:
        raise Fail(f"не читается конфиг {app}: {e}")
    m = re.search(r"<ApiKey>(.*?)</ApiKey>", text)
    if not m:
        raise Fail(f"нет ApiKey в конфиге {app}")
    return {"X-Api-Key": m.group(1)}


def seerr_settings():
    try:
        return json.load(open(f"{APPDATA}/seerr/settings.json"))
    except (OSError, ValueError) as e:
        raise Fail(f"не читается seerr/settings.json: {e}")


def qb(path, post=None, timeout=60):
    cmd = ["docker", "exec", QBIT_CONTAINER, "curl", "-sS", "-f", "-m", str(timeout - 5)]
    if post is not None:
        cmd += ["-X", "POST", "-d", post]
    cmd.append(f"http://127.0.0.1:8080/api/v2/{path}")
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise Fail(f"qBittorrent API {path.split('?')[0]}: {p.stderr.strip() or p.returncode}")
    out = p.stdout.strip()
    if not out:
        return None
    try:
        return json.loads(out)
    except ValueError:
        return out


def norm(s):
    return re.sub(r"[^0-9a-zа-я]+", " ", (s or "").casefold().replace("ё", "е")).strip()


# ---------- каталог ----------
def catalog():
    out = []
    for m in http("GET", f"{RADARR_URL}/api/v3/movie", arr_key("radarr")):
        out.append({
            "ref": f"movie:{m['id']}", "kind": "movie", "id": m["id"],
            "title": m.get("title") or "", "orig": m.get("originalTitle") or "",
            "year": m.get("year") or 0, "tmdb": m.get("tmdbId") or 0, "tvdb": 0,
            "path": c2h(m.get("path") or ""), "size": m.get("sizeOnDisk") or 0,
            "files": 1 if m.get("hasFile") else 0,
            "alt": [a.get("title", "") for a in m.get("alternateTitles") or []],
        })
    for s in http("GET", f"{SONARR_URL}/api/v3/series", arr_key("sonarr")):
        st = s.get("statistics") or {}
        out.append({
            "ref": f"series:{s['id']}", "kind": "series", "id": s["id"],
            "title": s.get("title") or "", "orig": "",
            "year": s.get("year") or 0, "tmdb": s.get("tmdbId") or 0, "tvdb": s.get("tvdbId") or 0,
            "path": c2h(s.get("path") or ""), "size": st.get("sizeOnDisk") or 0,
            "files": st.get("episodeFileCount") or 0,
            "alt": [a.get("title", "") for a in s.get("alternateTitles") or []],
        })
    return out


def jellyfin_headers():
    key = seerr_settings().get("jellyfin", {}).get("apiKey")
    if not key:
        raise Fail("нет jellyfin.apiKey в seerr/settings.json")
    # Jellyfin 12: X-Emby-Token и ?api_key= дают 401, работает только этот заголовок
    return {"Authorization": f'MediaBrowser Token="{key}", Client="media-ctl", '
                             f'Device="ryzen", DeviceId="media-ctl", Version="1.0"'}


def jellyfin_view():
    """{папка тайтла на хосте: {"name", "ids", "watch": {user: текст}}}; None если Jellyfin недоступен."""
    try:
        h = jellyfin_headers()
        users = http("GET", f"{JELLYFIN_URL}/Users", h)
        view = {}
        for u in users:
            q = urllib.parse.urlencode({"userId": u["Id"], "Recursive": "true",
                                        "IncludeItemTypes": "Movie,Series",
                                        "Fields": "Path,RecursiveItemCount"})
            for it in http("GET", f"{JELLYFIN_URL}/Items?{q}", h).get("Items", []):
                p = c2h(it.get("Path") or "")
                if not p:
                    continue
                folder = os.path.dirname(p) if it["Type"] == "Movie" else p
                e = view.setdefault(folder, {"name": it.get("Name", ""), "ids": set(), "watch": {}})
                e["ids"].add(it["Id"])
                ud = it.get("UserData") or {}
                if it["Type"] == "Movie":
                    e["watch"][u["Name"]] = "просмотрен" if ud.get("Played") else "не просмотрен"
                else:
                    total = it.get("RecursiveItemCount") or 0
                    seen = total - (ud.get("UnplayedItemCount") or 0)
                    e["watch"][u["Name"]] = f"просмотрено {seen} из {total}"
        return view
    except Fail:
        raise
    except Exception as e:  # noqa: BLE001 — Jellyfin не обязателен для list/плана
        print(f"(Jellyfin недоступен: {e})", file=sys.stderr)
        return None


def watch_text(jf_entry):
    if not jf_entry:
        return "нет в Jellyfin"
    # пользователи, которые тайтл не открывали, только шумят
    parts = [f"{u}: {w}" for u, w in sorted(jf_entry["watch"].items())
             if not (w == "не просмотрен" or w.startswith("просмотрено 0 "))]
    return "; ".join(parts) if parts else "никто не смотрел"


def find_entry(ref):
    m = re.fullmatch(r"(movie|series):(\d+)", ref or "")
    if not m:
        raise Fail(f"REF должен быть вида movie:<id> или series:<id> (из команды list), а не «{ref}»")
    for e in catalog():
        if e["ref"] == ref:
            return e
    raise Fail(f"{ref} не найден. Проверь номер командой list.")


def cmd_list(args):
    items = catalog()
    jf = jellyfin_view() or {}
    q = norm(args.query)
    rows = []
    for e in sorted(items, key=lambda e: (e["kind"], norm(e["title"]))):
        j = jf.get(e["path"])
        names = [e["title"], e["orig"], os.path.basename(e["path"]), j["name"] if j else ""] + e["alt"]
        if q and not any(q in norm(n) for n in names):
            continue
        shown = e["title"]
        ru = j["name"] if j else ""
        if ru and norm(ru) != norm(shown):
            shown = f"{ru} / {shown}"
        elif e["orig"] and norm(e["orig"]) != norm(shown):
            shown = f"{shown} / {e['orig']}"
        size = gb(e["size"]) if e["size"] else "нет файлов"
        rows.append(f"{e['ref']:<10} {shown} ({e['year']}) — {size} — {watch_text(j)}")
    if not rows:
        print(f"Ничего не найдено по «{args.query}». Запусти list без текста, чтобы увидеть всё.")
        return 0
    print("\n".join(rows))
    free = shutil.disk_usage(MEDIA_HOST).free
    print(f"\nВсего: {len(rows)}. Свободно на {MEDIA_HOST}: {gb(free)}.")
    return 0


# ---------- план удаления ----------
def walk_inodes(root):
    """{(dev, ino): (size, path)} для всех файлов под root."""
    out = {}
    for d, _dirs, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            out[(st.st_dev, st.st_ino)] = (st.st_size, p)
    return out


def torrent_files_idx(t):
    """[(индекс файла в раздаче, путь на хосте, stat)] для существующих файлов раздачи."""
    res = []
    files = qb(f"torrents/files?hash={t['hash']}") or []
    bases = [c2h(t.get("save_path") or "")]
    if t.get("download_path"):
        bases.append(c2h(t["download_path"]))
    for n, f in enumerate(files):
        for base in bases:
            for suffix in ("", ".!qB"):
                p = os.path.join(base, f["name"]) + suffix
                try:
                    res.append((f.get("index", n), p, os.lstat(p)))
                except OSError:
                    continue
                break
            else:
                continue
            break
    return res


def torrent_files(t):
    """[(путь на хосте, stat)] для существующих файлов раздачи."""
    return [(p, st) for _i, p, st in torrent_files_idx(t)]


def name_tokens(s):
    stop = {"the", "and", "of", "a", "season", "movie"}
    return [w for w in norm(s).split() if len(w) >= 2 and w not in stop][:3]


def build_plan(e):
    if not os.path.ismount(MEDIA_HOST):
        raise Fail(f"{MEDIA_HOST} не смонтирован — ничего не делаю. {HANDOFF}")
    real = os.path.realpath(e["path"])
    roots = [os.path.join(MEDIA_HOST, r) for r in LIB_ROOTS]
    if not any(os.path.dirname(real) == r for r in roots):
        raise Fail(f"папка тайтла «{e['path']}» вне {roots} — отказ. {HANDOFF}")

    mine = walk_inodes(real) if os.path.isdir(real) else {}
    others = {}
    for r in roots:
        try:
            subs = sorted(os.listdir(r))
        except OSError:
            continue
        for d in subs:
            p = os.path.join(r, d)
            if p != real and os.path.isdir(p):
                others.update(walk_inodes(p))

    app, url = ("radarr", RADARR_URL) if e["kind"] == "movie" else ("sonarr", SONARR_URL)
    key = arr_key(app)
    idf = "movieId" if e["kind"] == "movie" else "seriesId"
    hist = http("GET", f"{url}/api/v3/history/{e['kind']}?{idf}={e['id']}", key) or []
    hist_ids = {(h.get("downloadId") or "").lower() for h in hist} - {""}
    unk = "includeUnknownMovieItems" if e["kind"] == "movie" else "includeUnknownSeriesItems"
    queue = (http("GET", f"{url}/api/v3/queue?pageSize=1000&{unk}=true", key) or {}).get("records", [])
    queue_ids = {(r.get("downloadId") or "").lower() for r in queue if r.get(idf) == e["id"]} - {""}

    torrents = qb("torrents/info") or []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        files_by_hash = dict(zip([t["hash"] for t in torrents], ex.map(torrent_files, torrents)))

    token_sets = [ts for ts in (name_tokens(os.path.basename(real)), name_tokens(e["orig"]),
                                name_tokens(e["title"])) if ts]
    delete, shared, maybe = [], [], []
    for t in torrents:
        h = t["hash"].lower()
        files = files_by_hash[t["hash"]]
        linked = sum(1 for _p, st in files if (st.st_dev, st.st_ino) in mine)
        reasons = []
        if linked:
            reasons.append("хардлинк в библиотеку тайтла")
        if h in queue_ids:
            reasons.append("в очереди тайтла")
        if h in hist_ids and not linked:
            reasons.append("скачана для этого тайтла (по истории), в библиотеке её файлов нет")
        info = {"hash": h, "name": t["name"], "size": t["size"], "state": t["state"],
                "path": c2h(t.get("content_path") or ""), "files": files, "why": ", ".join(reasons)}
        if not reasons:
            tn = norm(t["name"]).split()
            if any(all(w in tn for w in ts) for ts in token_sets):
                maybe.append(info)
            continue
        foreign = []
        for p, st in files:
            k = (st.st_dev, st.st_ino)
            if k in mine:
                continue
            if k in others:
                foreign.append(others[k][1])
            elif st.st_nlink > 1:
                foreign.append(f"{p} (ещё одна жёсткая ссылка неизвестно где)")
        if foreign:
            info["foreign"] = foreign
            shared.append(info)
        else:
            delete.append(info)

    seerr_id = None
    seerr_err = None
    try:
        sk = {"X-Api-Key": seerr_settings()["main"]["apiKey"]}
        want_type = "movie" if e["kind"] == "movie" else "tv"
        skip = 0
        while seerr_id is None:
            page = http("GET", f"{SEERR_URL}/api/v1/media?take=100&skip={skip}", sk)
            for m in page.get("results", []):
                if m.get("mediaType") != want_type:
                    continue
                if (e["tmdb"] and m.get("tmdbId") == e["tmdb"]) or (e["tvdb"] and m.get("tvdbId") == e["tvdb"]):
                    seerr_id = m["id"]
                    break
            skip += 100
            if skip >= page.get("pageInfo", {}).get("results", 0):
                break
    except Exception as ex:  # noqa: BLE001
        seerr_err = str(ex)

    jf = jellyfin_view()
    jf_entry = (jf or {}).get(real)

    freed = dict((k, v[0]) for k, v in mine.items())
    for t in delete:
        for _p, st in t["files"]:
            freed[(st.st_dev, st.st_ino)] = st.st_size

    plan = {
        "entry": e, "dir": real, "dir_exists": os.path.isdir(real),
        "n_files": len(mine), "lib_bytes": sum(v[0] for v in mine.values()),
        "delete": sorted(delete, key=lambda t: t["hash"]),
        "shared": sorted(shared, key=lambda t: t["hash"]),
        "maybe": sorted(maybe, key=lambda t: t["hash"]),
        "seerr_id": seerr_id, "seerr_err": seerr_err,
        "jf": jf_entry, "jf_ok": jf is not None,
        "freed": sum(freed.values()),
        "free_now": shutil.disk_usage(MEDIA_HOST).free,
    }
    sig = json.dumps([e["ref"], real, plan["n_files"], plan["lib_bytes"],
                      [t["hash"] for t in plan["delete"]], [t["hash"] for t in plan["shared"]],
                      seerr_id], sort_keys=True)
    plan["token"] = hashlib.sha256(sig.encode()).hexdigest()[:8]
    return plan


def print_plan(plan):
    e = plan["entry"]
    app = "Radarr" if e["kind"] == "movie" else "Sonarr"
    name = plan["jf"]["name"] if plan["jf"] else e["title"]
    print(f"Тайтл:    {name} ({e['year']})  [{e['ref']}]")
    print(f"Просмотр: {watch_text(plan['jf'])}")
    print()
    if plan["dir_exists"]:
        print(f"1. {app}: запись и папка {plan['dir']} ({plan['n_files']} файл., {gb(plan['lib_bytes'])})")
    else:
        print(f"1. {app}: только запись (файлов на диске нет)")
    if plan["delete"]:
        print(f"2. qBittorrent: {len(plan['delete'])} раздач(и) вместе с данными:")
        for t in plan["delete"]:
            print(f"   - {t['hash'][:8]}  {t['name']}  {gb(t['size'])}  [{t['state']}] — {t['why']}")
    else:
        print("2. qBittorrent: раздач этого тайтла нет")
    if plan["seerr_id"] is not None:
        print(f"3. Seerr: запись media {plan['seerr_id']} вместе с заявкой")
    elif plan["seerr_err"]:
        print(f"3. Seerr: НЕ ПРОВЕРЕН ({plan['seerr_err']})")
    else:
        print("3. Seerr: записи нет")
    print("4. Jellyfin: обновление библиотеки" + ("" if plan["jf_ok"] else " (Jellyfin сейчас недоступен!)"))
    print()
    print(f"Освободится: ~{gb(plan['freed'])} (сейчас свободно {gb(plan['free_now'])})")
    if plan["shared"]:
        print()
        print("НЕ ТРОНУ (в раздаче есть файлы другого тайтла — общий пак):")
        for t in plan["shared"]:
            print(f"   - {t['hash'][:8]}  {t['name']}  {gb(t['size'])}")
            for p in t["foreign"][:3]:
                print(f"       связан с: {p}")
            if len(t["foreign"]) > 3:
                print(f"       … и ещё {len(t['foreign']) - 3}")
        print("   Данные этого тайтла внутри таких раздач останутся на диске. Частичную чистку пака делает Claude.")
    if plan["maybe"]:
        print()
        print("Похожи по названию, но связи с тайтлом нет — НЕ трогаю, пусть хозяин решит:")
        for t in plan["maybe"]:
            print(f"   - {t['hash'][:8]}  {t['name']}  {gb(t['size'])}  [{t['state']}]")


def cmd_delete(args):
    e = find_entry(args.ref)
    if args.season:
        seasons = parse_seasons(args.season)
        plan = build_season_plan(e, seasons)
        state = f"{e['ref']} seasons {seasons}"
        cmdline = f"delete {e['ref']} --season {' '.join(map(str, seasons))}"
        title = "ПЛАН УДАЛЕНИЯ СЕЗОНОВ — пока ничего не удалено.\n"
    else:
        plan = build_plan(e)
        state = e["ref"]
        cmdline = f"delete {e['ref']}"
        title = "ПЛАН УДАЛЕНИЯ — пока ничего не удалено.\n"
    token_file = os.path.join(STATE_DIR, "tokens", plan["token"])

    if not args.confirm:
        print(title)
        (print_season_plan if args.season else print_plan)(plan)
        os.makedirs(os.path.dirname(token_file), exist_ok=True)
        with open(token_file, "w") as f:
            f.write(state)
        print()
        print("Покажи этот план хозяину целиком и дождись его явного «да».")
        print(f"Выполнить: {cmdline} --confirm {plan['token']}   (код действует 30 минут)")
        return 0

    try:
        fresh = (time.time() - os.path.getmtime(token_file) < CONFIRM_TTL
                 and open(token_file).read().strip() == state)
    except OSError:
        fresh = False
    if args.confirm != plan["token"] or not fresh:
        print("ОТКАЗ: код подтверждения не подходит (план изменился, код устарел или он от другого тайтла).")
        print("Ничего не удалено. Запусти delete без --confirm и покажи хозяину новый план.")
        return 1
    return execute_seasons(plan, token_file) if args.season else execute(plan, token_file)


# ---------- выполнение ----------
def log_action(text):
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a") as f:
            f.write(f"{dt.datetime.now().astimezone().isoformat(timespec='seconds')} {text}\n")
    except OSError as ex:
        print(f"(не записал лог: {ex})", file=sys.stderr)


def execute(plan, token_file):
    e = plan["entry"]
    problems = []
    free_before = shutil.disk_usage(MEDIA_HOST).free
    try:
        os.remove(token_file)  # код одноразовый
    except OSError:
        pass
    log_action(f"START delete {e['ref']} «{e['title']}» torrents={[t['hash'][:8] for t in plan['delete']]}")

    # 1. *arr — первым: пока тайтл существует, пропавшая раздача запустила бы перекачку
    if e["kind"] == "movie":
        url = f"{RADARR_URL}/api/v3/movie/{e['id']}?deleteFiles=true&addImportExclusion=false"
        app = "Radarr"
        key = arr_key("radarr")
    else:
        url = f"{SONARR_URL}/api/v3/series/{e['id']}?deleteFiles=true&addImportListExclusion=false"
        app = "Sonarr"
        key = arr_key("sonarr")
    try:
        http("DELETE", url, key, timeout=180)
        print(f"1. {app}: удалено")
    except Exception as ex:  # noqa: BLE001
        log_action(f"FAIL {e['ref']} arr delete: {ex}")
        print(f"ОШИБКА: {app} не удалил тайтл ({ex}). Дальше не иду, раздачи и остальное не тронуты.")
        print(HANDOFF)
        return 1

    # 2. qBittorrent
    if plan["delete"]:
        hashes = "|".join(t["hash"] for t in plan["delete"])
        try:
            qb("torrents/delete", post=f"hashes={hashes}&deleteFiles=true")
            left = None
            for _ in range(12):
                time.sleep(5)
                left = qb(f"torrents/info?hashes={hashes}") or []
                gone_on_disk = [t for t in plan["delete"] if t["path"] and os.path.lexists(t["path"])]
                if not left and not gone_on_disk:
                    break
            if left:
                problems.append("qBittorrent не удалил раздачи: " + ", ".join(t["hash"][:8] for t in left))
            for t in plan["delete"]:
                if t["path"] and os.path.lexists(t["path"]):
                    problems.append(f"данные раздачи остались на диске: {t['path']}")
            print(f"2. qBittorrent: удалено раздач — {len(plan['delete']) - len(left or [])} из {len(plan['delete'])}")
        except Exception as ex:  # noqa: BLE001
            problems.append(f"qBittorrent: {ex}")
            print(f"2. qBittorrent: ОШИБКА ({ex})")
    else:
        print("2. qBittorrent: нечего удалять")

    # 3. Seerr
    if plan["seerr_id"] is not None:
        try:
            sk = {"X-Api-Key": seerr_settings()["main"]["apiKey"]}
            http("DELETE", f"{SEERR_URL}/api/v1/media/{plan['seerr_id']}", sk)
            print("3. Seerr: запись удалена")
        except urllib.error.HTTPError as ex:
            if ex.code == 404:
                print("3. Seerr: записи уже нет")
            else:
                problems.append(f"Seerr media {plan['seerr_id']}: HTTP {ex.code}")
                print(f"3. Seerr: ОШИБКА HTTP {ex.code}")
        except Exception as ex:  # noqa: BLE001
            problems.append(f"Seerr: {ex}")
            print(f"3. Seerr: ОШИБКА ({ex})")
    else:
        print("3. Seerr: записи не было")

    # 4. Jellyfin: по Connect-нотификации он убирает тайтл не всегда → явный Refresh и ожидание
    try:
        h = jellyfin_headers()
        http("POST", f"{JELLYFIN_URL}/Library/Refresh", h)
        deadline = time.time() + JELLYFIN_WAIT
        gone = False
        while time.time() < deadline:
            time.sleep(5)
            view = jellyfin_view()
            if view is not None and plan["dir"] not in view:
                gone = True
                break
        if gone:
            print("4. Jellyfin: тайтл исчез из библиотеки")
        else:
            problems.append(f"Jellyfin всё ещё показывает тайтл спустя {JELLYFIN_WAIT} с после Refresh")
            print("4. Jellyfin: тайтл ещё виден (скан мог не закончиться)")
    except Exception as ex:  # noqa: BLE001
        problems.append(f"Jellyfin: {ex}")
        print(f"4. Jellyfin: ОШИБКА ({ex})")

    # проверка диска
    if os.path.lexists(plan["dir"]):
        rest = sum(len(f) for _d, _s, f in os.walk(plan["dir"]))
        problems.append(f"папка тайтла осталась: {plan['dir']} (файлов: {rest})")
    free_after = shutil.disk_usage(MEDIA_HOST).free
    print()
    print(f"Освободилось: {gb(max(0, free_after - free_before))}. Свободно теперь: {gb(free_after)}.")
    if plan["shared"]:
        print("Не тронуты общие паки: " + ", ".join(t["hash"][:8] for t in plan["shared"]) + " — см. план.")
    if problems:
        log_action(f"PARTIAL {e['ref']}: {problems}")
        print("\nВЫПОЛНЕНО ЧАСТИЧНО. Осталось:")
        for p in problems:
            print(f"   - {p}")
        print(HANDOFF)
        return 2
    log_action(f"DONE {e['ref']} freed={free_after - free_before}")
    print("ГОТОВО: удалено отовсюду.")
    return 0


# ---------- импорт застрявших загрузок ----------
VIDEO_EXT = (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".mov", ".wmv", ".mpg")
SKIP_NAME = re.compile(r"(?i)(?<![a-zа-я])(sample|ncop|nced|creditless|trailer|menu|extras?|bonus)(?![a-zа-я])")
STUCK_STATES = {"importBlocked", "importPending", "importFailed", "failedPending"}
IMPORT_WAIT = 600


def h2c(path):
    if path == MEDIA_HOST or path.startswith(MEDIA_HOST + "/"):
        return MEDIA_CONT + path[len(MEDIA_HOST):]
    return path


def arr_app(kind):
    return ("sonarr", SONARR_URL) if kind == "series" else ("radarr", RADARR_URL)


def queue_by_hash(kind):
    """{hash: [записи очереди]} для Sonarr (kind=series) или Radarr (kind=movie)."""
    app, url = arr_app(kind)
    unk = "includeUnknownSeriesItems" if kind == "series" else "includeUnknownMovieItems"
    recs = (http("GET", f"{url}/api/v3/queue?pageSize=1000&{unk}=true", arr_key(app)) or {}).get("records", [])
    out = {}
    for r in recs:
        h = (r.get("downloadId") or "").lower()
        if h:
            out.setdefault(h, []).append(r)
    return out


def queue_reasons(recs):
    msgs = []
    for r in recs:
        for sm in r.get("statusMessages") or []:
            for m in sm.get("messages") or []:
                if m not in msgs:
                    msgs.append(m)
        if r.get("errorMessage") and r["errorMessage"] not in msgs:
            msgs.append(r["errorMessage"])
    return msgs


def video_files(files):
    return [(p, st) for p, st in files if p.lower().endswith(VIDEO_EXT)]


def was_imported(h):
    """Есть ли в истории Sonarr/Radarr событие импорта этой раздачи (значит, это старая версия, а не застрявшая)."""
    for kind in ("series", "movie"):
        app, url = arr_app(kind)
        try:
            page = http("GET", f"{url}/api/v3/history?downloadId={h.upper()}&pageSize=100", arr_key(app)) or {}
        except Exception:  # noqa: BLE001
            continue
        if any(r.get("eventType") == "downloadFolderImported" for r in page.get("records", [])):
            return True
    return False


def cmd_stuck(_args):
    torrents = {t["hash"].lower(): t for t in (qb("torrents/info") or [])}
    queues = {"series": queue_by_hash("series"), "movie": queue_by_hash("movie")}
    titles = {e["ref"]: e for e in catalog()}
    blocks = []
    seen = set()
    for kind, label in (("series", "Sonarr"), ("movie", "Radarr")):
        for h, recs in queues[kind].items():
            bad = [r for r in recs if r.get("trackedDownloadState") in STUCK_STATES
                   or (r.get("status") == "completed" and r.get("trackedDownloadStatus") in ("warning", "error"))]
            if not bad:
                continue
            seen.add(h)
            t = torrents.get(h)
            lines = [f"{h[:8]}  {bad[0].get('title')}  [{label}]"]
            idf = "seriesId" if kind == "series" else "movieId"
            tid = next((r.get(idf) for r in bad if r.get(idf)), None)
            e = titles.get(f"{kind}:{tid}") if tid else None
            lines.append("          тайтл: " + (f"{e['title']} [{e['ref']}]" if e else "не распознан"))
            for m in queue_reasons(bad)[:4]:
                lines.append(f"          причина: {m}")
            if t:
                vids = video_files(torrent_files(t))
                linked = sum(1 for _p, st in vids if st.st_nlink > 1)
                note = " → импорт не нужен, это только запись в очереди" if vids and linked == len(vids) else ""
                lines.append(f"          видеофайлов: {len(vids)}, уже в библиотеке: {linked}{note}")
            else:
                lines.append("          раздачи в qBittorrent нет")
            blocks.append("\n".join(lines))
    for h, t in torrents.items():
        if h in seen or h in queues["series"] or h in queues["movie"] or t.get("progress", 0) < 1:
            continue
        vids = video_files(torrent_files(t))
        if not vids or any(st.st_nlink > 1 for _p, st in vids) or was_imported(h):
            continue
        blocks.append(f"{h[:8]}  {t['name']}  [категория {t.get('category') or '—'}, {gb(t['size'])}]\n"
                      f"          скачано полностью, но в библиотеке нет ни одного файла ({len(vids)} видео)\n"
                      f"          Sonarr/Radarr эту раздачу не отслеживают")
    if not blocks:
        print("Застрявших загрузок нет.")
        return 0
    print("\n\n".join(blocks))
    print(f"\nВсего: {len(blocks)}. План импорта: import <первые 8 символов>.")
    return 0


def find_torrent(ref):
    ref = (ref or "").lower()
    if not re.fullmatch(r"[0-9a-f]{6,40}", ref):
        raise Fail(f"«{ref}» — не код раздачи. Нужны первые 8 символов из команды stuck, например 6fb79a43.")
    hits = [t for t in (qb("torrents/info") or []) if t["hash"].lower().startswith(ref)]
    if not hits:
        raise Fail(f"раздачи {ref} в qBittorrent нет. Проверь код командой stuck.")
    if len(hits) > 1:
        raise Fail(f"код {ref} подходит к нескольким раздачам — возьми больше символов.")
    return hits[0]


def parse_id(value, prefix):
    m = re.fullmatch(rf"(?:{prefix}:)?(\d+)", value or "")
    if not m:
        raise Fail(f"ожидался номер или {prefix}:<номер>, а не «{value}»")
    return int(m.group(1))


def parse_episode(name):
    """имя файла -> (сезон|None, [номера серий]) либо None."""
    base = os.path.splitext(name)[0]
    m = re.search(r"(?i)S(\d{1,2})[\s._-]*[EЕ](\d{1,3})(?:[\s._-]*[-–]?[\s._-]*[EЕ](\d{1,3}))?", base)  # обе «Е»
    if m:
        eps = [int(m.group(2))]
        if m.group(3):
            eps = list(range(int(m.group(2)), int(m.group(3)) + 1))
        return int(m.group(1)), eps
    m = re.search(r"(?<!\d)(\d{1,2})x(\d{2,3})(?!\d)", base)
    if m:
        return int(m.group(1)), [int(m.group(2))]
    clean = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", base)  # [1080p], (2025), [RUS] — не номера серий
    for rx in (r"^\s*(\d{1,3})\s*[.\-_ ]\s*\D",
               r"\s-\s*(\d{1,3})(?:v\d)?\s*(?:$|\s)",
               r"(?i)(?:\bep?|серия|эпизод)[\s._]*(\d{1,3})(?!\d)",
               r"[\s._](\d{1,3})(?:v\d)?\s*$"):
        m = re.search(rx, clean)
        if m:
            return None, [int(m.group(1))]
    return None


def lang_names(f):
    return ", ".join(l.get("name", "?") for l in f.get("languages") or []) or "?"


def mediainfo(path, what):
    try:
        p = subprocess.run(["mediainfo", f"--Output={what}", path], capture_output=True, text=True, timeout=60)
        return p.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def pick_quality(cand, first_path, url, key):
    q = cand.get("quality") or {}
    if (q.get("quality") or {}).get("name", "Unknown") != "Unknown":
        return q, ""
    height = mediainfo(first_path, "Video;%Height%")
    name = {"2160": "WEBDL-2160p", "1080": "WEBDL-1080p", "720": "WEBDL-720p"}.get(height[:4].strip(), "SDTV")
    for d in http("GET", f"{url}/api/v3/qualitydefinition", key) or []:
        if d["quality"]["name"] == name:
            return {"quality": d["quality"], "revision": {"version": 1, "real": 0, "isRepack": False}}, \
                " (в имени файла качества нет — взято по высоте кадра)"
    return q, ""


def pick_languages(cand, first_path, url, key):
    langs = [l for l in cand.get("languages") or [] if l.get("name") not in (None, "Unknown")]
    if langs:
        return langs, ""
    known = {l["name"]: l for l in http("GET", f"{url}/api/v3/language", key) or []}
    out = []
    for n in mediainfo(first_path, "Audio;%Language/String%|").split("|"):
        n = n.strip()
        if n in known and known[n]["id"] > 0 and all(o["name"] != n for o in out):
            out.append({"id": known[n]["id"], "name": n})
    if out:
        return out, " (по звуковым дорожкам первого файла)"
    return [{"id": 0, "name": "Unknown"}], " (ВНИМАНИЕ: язык дорожек определить не удалось)"


def candidates_for(t, vids, tracked, url, key):
    """Ответ manualimport, отфильтрованный до файлов этой раздачи: {путь в контейнере: кандидат}."""
    want = {h2c(p) for p, _st in vids}
    found = []
    if tracked:
        try:
            # ВАЖНО: без seriesId — с ним Sonarr отдаёт файлы библиотеки, а не папку загрузки
            found = http("GET", f"{url}/api/v3/manualimport?downloadId={t['hash'].upper()}&filterExistingFiles=false",
                         key, timeout=300) or []
        except Exception:  # noqa: BLE001
            found = []
    if not any(c.get("path") in want for c in found):
        cp = t.get("content_path") or ""
        folder = cp if os.path.isdir(c2h(cp)) else os.path.dirname(cp)
        q = urllib.parse.urlencode({"folder": folder, "filterExistingFiles": "false"})
        found = http("GET", f"{url}/api/v3/manualimport?{q}", key, timeout=300) or []
    return {c["path"]: c for c in found if c.get("path") in want}


def build_import(args):
    t = find_torrent(args.ref)
    h = t["hash"].lower()
    if t.get("progress", 0) < 1:
        raise Fail(f"раздача {h[:8]} ещё качается ({t.get('progress', 0) * 100:.0f}%). Импорт возможен только после 100%.")
    vids = video_files(torrent_files(t))
    if not vids:
        raise Fail(f"в раздаче {h[:8]} нет видеофайлов на диске. {HANDOFF}")
    if args.series and args.movie:
        raise Fail("укажи что-то одно: --series или --movie")
    qs, qm = queue_by_hash("series"), queue_by_hash("movie")
    cat = (t.get("category") or "").lower()
    if args.series or (not args.movie and (h in qs or "sonarr" in cat or cat == "tv")):
        kind = "series"
    elif args.movie or h in qm or "radarr" in cat or cat == "movies":
        kind = "movie"
    else:
        raise Fail("непонятно, фильм это или сериал. Найди тайтл командой list и повтори: "
                   f"import {h[:8]} --series <номер>  или  import {h[:8]} --movie <номер>")
    app, url = arr_app(kind)
    key = arr_key(app)
    recs = (qs if kind == "series" else qm).get(h, [])
    cands = candidates_for(t, vids, bool(recs), url, key)
    items, skipped = [], []
    for p, st in sorted(vids):
        c = cands.get(h2c(p))
        if SKIP_NAME.search(os.path.basename(p)):
            skipped.append((p, "похоже на сэмпл/допматериал"))
        elif c is None:
            skipped.append((p, f"{app} не видит этот файл"))
        else:
            items.append({"path": p, "st": st, "cand": c})
    if not items:
        raise Fail(f"нет файлов для импорта в раздаче {h[:8]}. {HANDOFF}")
    plan = {"kind": kind, "app": app, "url": url, "torrent": t, "hash": h, "tracked": bool(recs),
            "reasons": queue_reasons(recs), "skipped": skipped, "args": args,
            "folder": os.path.basename((t.get("content_path") or "").rstrip("/"))}
    if kind == "series":
        plan_series(plan, items, recs, key)
    else:
        plan_movie(plan, items, recs, key)
    todo = [i for i in plan["items"] if i["action"] != "skip"]
    first = (todo or plan["items"])[0]
    plan["quality"], plan["q_note"] = pick_quality(first["cand"], first["path"], url, key)
    plan["langs"], plan["l_note"] = pick_languages(first["cand"], first["path"], url, key)
    new_langs = {l["name"] for l in plan["langs"]}
    lost = [i for i in todo if i["action"] == "replace" and "Russian" in i.get("old_langs", ()) and "Russian" not in new_langs]
    if lost:
        raise Fail(f"отказ: импорт заменил бы {len(lost)} файл(ов) с русской дорожкой на файлы без неё "
                   f"(в раздаче: {', '.join(sorted(new_langs))}). Например: {os.path.basename(lost[0]['path'])} → {lost[0]['label']}. "
                   "Похоже, это старая версия, уже заменённая лучшей; импортировать её не нужно. "
                   "Если хозяин всё же хочет именно её — это задача для Claude.")
    sig = json.dumps([kind, plan["target"]["id"], plan["tracked"],
                      sorted((i["path"], i["ids"], i["action"]) for i in plan["items"])], sort_keys=True)
    plan["token"] = hashlib.sha256(sig.encode()).hexdigest()[:8]
    return plan


def plan_series(plan, items, recs, key):
    args, url = plan["args"], plan["url"]
    sid = parse_id(args.series, "series") if args.series else next((r["seriesId"] for r in recs if r.get("seriesId")), None)
    if sid is None:
        ids = {(i["cand"].get("series") or {}).get("id") for i in items}
        if len(ids) == 1 and None not in ids:
            sid = ids.pop()
    if sid is None:
        raise Fail("Sonarr не понял, какой это сериал. Найди его номер командой list и повтори: "
                   f"import {plan['hash'][:8]} --series <номер>")
    try:
        series = http("GET", f"{url}/api/v3/series/{sid}", key)
    except urllib.error.HTTPError:
        raise Fail(f"series:{sid} нет в Sonarr. Проверь номер командой list.")
    eps = [e for e in http("GET", f"{url}/api/v3/episode?seriesId={sid}", key) or []]
    by_se = {(e["seasonNumber"], e["episodeNumber"]): e for e in eps}
    regular = sorted((e for e in eps if e["seasonNumber"] > 0), key=lambda e: (e["seasonNumber"], e["episodeNumber"]))
    by_abs = {e["absoluteEpisodeNumber"]: e for e in regular if e.get("absoluteEpisodeNumber")}
    efiles = {f["id"]: f for f in http("GET", f"{url}/api/v3/episodefile?seriesId={sid}", key) or []}
    seasons = sorted({e["seasonNumber"] for e in regular})
    forced = args.season is not None or args.absolute

    def season_help():
        rows = []
        for s in seasons:
            se = [e for e in regular if e["seasonNumber"] == s]
            rows.append(f"сезон {s}: {len(se)} серий, с файлами {sum(1 for e in se if e['hasFile'])}")
        return "; ".join(rows)

    for i in items:
        c = i["cand"]
        own = c.get("episodes") or []
        found = None
        if not forced and (c.get("series") or {}).get("id") == sid and own:
            found = [by_se.get((e["seasonNumber"], e["episodeNumber"])) for e in own]
        else:
            parsed = parse_episode(os.path.basename(i["path"]))
            if parsed:
                season, nums = parsed
                if args.absolute and season is None:
                    found = [by_abs.get(n) or (regular[n - 1] if 0 < n <= len(regular) else None) for n in nums]
                else:
                    if args.season is not None:
                        season = args.season
                    if season is None and len(seasons) == 1:
                        season = seasons[0]
                    if season is None:
                        raise Fail("в именах файлов нет номера сезона (пример: «" + os.path.basename(i["path"]) + "»). "
                                   f"В сериале: {season_help()}. Спроси хозяина, какой это сезон, и повтори с --season N "
                                   "(или с --absolute, если серии пронумерованы подряд через все сезоны).")
                    found = [by_se.get((season, n)) or next((e for e in regular if e["seasonNumber"] == season
                                                             and e.get("absoluteEpisodeNumber") == n), None) for n in nums]
        if not found or any(e is None for e in found):
            plan["skipped"].append((i["path"], "не удалось сопоставить с серией"))
            i["action"] = None
            continue
        i["eps"] = found
        i["ids"] = sorted(e["id"] for e in found)
        i["label"] = "+".join(f"S{e['seasonNumber']:02d}E{e['episodeNumber']:02d}" for e in found) + f" «{found[0].get('title') or ''}»"
        cur = [efiles.get(e["episodeFileId"]) for e in found if e.get("episodeFileId")]
        same = False
        for f in cur:
            try:
                st = os.stat(c2h(f["path"]))
                same = same or (st.st_dev, st.st_ino) == (i["st"].st_dev, i["st"].st_ino)
            except (OSError, TypeError):
                pass
        if same:
            i["action"], i["note"] = "skip", "уже в библиотеке (этот же файл)"
        elif cur:
            f = cur[0]
            i["action"] = "replace"
            i["old_langs"] = {l.get("name") for l in f.get("languages") or []}
            i["note"] = (f"ЗАМЕНИТ существующий файл: {os.path.basename(f['path'])} "
                         f"({gb(f.get('size') or 0)}, языки: {lang_names(f)})")
        else:
            i["action"], i["note"] = "new", "новая"
    plan["items"] = [i for i in items if i.get("action")]
    if not plan["items"]:
        raise Fail(f"ни один файл не удалось сопоставить с сериями «{series['title']}». {HANDOFF}")
    used = {}
    for i in plan["items"]:
        if i["action"] == "skip":
            continue
        for eid in i["ids"]:
            if eid in used:
                raise Fail(f"два файла претендуют на одну серию {i['label']}: «{os.path.basename(used[eid])}» и "
                           f"«{os.path.basename(i['path'])}». {HANDOFF}")
            used[eid] = i["path"]
    plan["target"] = {"id": sid, "title": series["title"], "ref": f"series:{sid}"}


def plan_movie(plan, items, recs, key):
    args, url = plan["args"], plan["url"]
    mid = parse_id(args.movie, "movie") if args.movie else next((r["movieId"] for r in recs if r.get("movieId")), None)
    if mid is None:
        ids = {(i["cand"].get("movie") or {}).get("id") for i in items}
        if len(ids) == 1 and None not in ids:
            mid = ids.pop()
    if mid is None:
        raise Fail("Radarr не понял, какой это фильм. Найди его номер командой list и повтори: "
                   f"import {plan['hash'][:8]} --movie <номер>")
    try:
        movie = http("GET", f"{url}/api/v3/movie/{mid}", key)
    except urllib.error.HTTPError:
        raise Fail(f"movie:{mid} нет в Radarr. Проверь номер командой list.")
    items.sort(key=lambda i: -i["st"].st_size)
    main = items[0]
    for extra in items[1:]:
        plan["skipped"].append((extra["path"], "в раздаче несколько видео, беру самое большое"))
    main["ids"] = [mid]
    main["label"] = f"{movie['title']} ({movie.get('year')})"
    cur = movie.get("movieFile")
    same = False
    if cur:
        try:
            st = os.stat(c2h(cur["path"]))
            same = (st.st_dev, st.st_ino) == (main["st"].st_dev, main["st"].st_ino)
        except (OSError, KeyError):
            pass
    if same:
        main["action"], main["note"] = "skip", "уже в библиотеке (этот же файл)"
    elif cur:
        main["action"] = "replace"
        main["old_langs"] = {l.get("name") for l in cur.get("languages") or []}
        main["note"] = (f"ЗАМЕНИТ существующий файл: {cur.get('relativePath')} "
                        f"({gb(cur.get('size') or 0)}, языки: {lang_names(cur)})")
    else:
        main["action"], main["note"] = "new", "новый"
    plan["items"] = [main]
    plan["target"] = {"id": mid, "title": movie["title"], "ref": f"movie:{mid}"}


def import_cmdline(plan):
    a = plan["args"]
    parts = [f"import {plan['hash'][:8]}"]
    if a.series:
        parts.append(f"--series {parse_id(a.series, 'series')}")
    if a.movie:
        parts.append(f"--movie {parse_id(a.movie, 'movie')}")
    if a.season is not None:
        parts.append(f"--season {a.season}")
    if a.absolute:
        parts.append("--absolute")
    return " ".join(parts)


def print_import_plan(plan):
    t = plan["torrent"]
    print(f"Раздача:  {plan['hash'][:8]}  {t['name']}  ({gb(t['size'])})")
    for m in plan["reasons"][:4]:
        print(f"Причина:  {m}")
    print(f"Куда:     {plan['target']['title']}  [{plan['target']['ref']}]  ({plan['app'].capitalize()})")
    print(f"Качество: {plan['quality']['quality']['name']}{plan['q_note']}")
    print(f"Языки:    {', '.join(l['name'] for l in plan['langs'])}{plan['l_note']}")
    print()
    print("Файл → куда:")
    done = [i for i in plan["items"] if i["action"] == "skip"]
    for i in plan["items"]:
        if i["action"] == "skip" and len(done) > 3:
            continue
        print(f"   {os.path.basename(i['path'])}\n      → {i['label']} — {i['note']}")
    if len(done) > 3:
        print(f"   уже в библиотеке (те же файлы): {len(done)} шт., "
              f"{done[0]['label'].split(' ')[0]} … {done[-1]['label'].split(' ')[0]}")
    if plan["skipped"]:
        print()
        print("Пропущу:")
        for p, why in plan["skipped"]:
            print(f"   {os.path.basename(p)} — {why}")
    n = sum(1 for i in plan["items"] if i["action"] != "skip")
    rep = sum(1 for i in plan["items"] if i["action"] == "replace")
    print()
    print(f"Итого к импорту: {n}" + (f", из них с заменой существующих файлов: {rep}" if rep else "") + ".")
    print("Способ: жёсткая ссылка — раздача останется на месте и продолжит раздаваться.")


def cmd_import(args):
    plan = build_import(args)
    token_file = os.path.join(STATE_DIR, "tokens", plan["token"])
    todo = [i for i in plan["items"] if i["action"] != "skip"]
    if not args.confirm:
        print("ПЛАН ИМПОРТА — пока ничего не изменено.\n")
        print_import_plan(plan)
        print()
        if not todo:
            print("Импортировать нечего: все файлы раздачи уже в библиотеке.")
            if plan["tracked"]:
                print("Запись в очереди — косметика (раздачу импортировали вручную). Ничего делать не нужно.")
            return 0
        os.makedirs(os.path.dirname(token_file), exist_ok=True)
        with open(token_file, "w") as f:
            f.write("import:" + plan["hash"])
        print("Покажи этот план хозяину целиком и дождись его явного «да».")
        print(f"Выполнить: {import_cmdline(plan)} --confirm {plan['token']}   (код действует 30 минут)")
        return 0
    try:
        fresh = (time.time() - os.path.getmtime(token_file) < CONFIRM_TTL
                 and open(token_file).read().strip() == "import:" + plan["hash"])
    except OSError:
        fresh = False
    if args.confirm != plan["token"] or not fresh:
        print("ОТКАЗ: код подтверждения не подходит (план изменился, код устарел или он от другой раздачи).")
        print("Ничего не изменено. Запусти import без --confirm и покажи хозяину новый план.")
        return 1
    if not todo:
        print("Импортировать нечего: все файлы раздачи уже в библиотеке.")
        return 0
    return execute_import(plan, todo, token_file)


def execute_import(plan, todo, token_file):
    key = arr_key(plan["app"])
    url = plan["url"]
    try:
        os.remove(token_file)
    except OSError:
        pass
    files = []
    for i in todo:
        c = i["cand"]
        f = {"path": h2c(i["path"]), "folderName": plan["folder"], "quality": plan["quality"],
             "languages": plan["langs"], "releaseGroup": c.get("releaseGroup"),
             "indexerFlags": c.get("indexerFlags") or 0}
        if plan["kind"] == "series":
            f.update({"seriesId": plan["target"]["id"], "episodeIds": i["ids"], "releaseType": c.get("releaseType") or "unknown"})
        else:
            f["movieId"] = plan["target"]["id"]
        if plan["tracked"]:   # неотслеживаемый downloadId роняет команду в Sonarr (NullReference), хотя файлы импортирует
            f["downloadId"] = plan["hash"].upper()
        files.append(f)
    log_action(f"START import {plan['hash'][:8]} -> {plan['target']['ref']} files={len(files)}")
    try:
        # copy = жёсткая ссылка (раздача жива); auto без downloadId ПЕРЕНОСИТ файлы и убивает раздачу
        cmd = http("POST", f"{url}/api/v3/command", key, {"name": "ManualImport", "importMode": "copy", "files": files})
    except Exception as ex:  # noqa: BLE001
        log_action(f"FAIL import {plan['hash'][:8]}: {ex}")
        print(f"ОШИБКА: {plan['app'].capitalize()} не принял команду импорта ({ex}). Ничего не изменено.")
        print(HANDOFF)
        return 1
    status = "queued"
    deadline = time.time() + IMPORT_WAIT
    while time.time() < deadline:
        time.sleep(3)
        try:
            status = (http("GET", f"{url}/api/v3/command/{cmd['id']}", key) or {}).get("status", status)
        except Exception:  # noqa: BLE001
            continue
        if status in ("completed", "failed", "aborted", "cancelled"):
            break
    time.sleep(2)
    # правда — на диске: файл серии/фильма в библиотеке должен быть тем же inode, что и файл раздачи
    ok, bad = [], []
    if plan["kind"] == "series":
        eps = {e["id"]: e for e in http("GET", f"{url}/api/v3/episode?seriesId={plan['target']['id']}", key) or []}
        efiles = {f["id"]: f for f in http("GET", f"{url}/api/v3/episodefile?seriesId={plan['target']['id']}", key) or []}
        for i in todo:
            good = True
            for eid in i["ids"]:
                f = efiles.get((eps.get(eid) or {}).get("episodeFileId"))
                try:
                    st = os.stat(c2h(f["path"]))
                    good = good and (st.st_ino == i["st"].st_ino or st.st_size == i["st"].st_size)
                except (OSError, TypeError):
                    good = False
            (ok if good else bad).append(i)
    else:
        movie = http("GET", f"{url}/api/v3/movie/{plan['target']['id']}", key) or {}
        i = todo[0]
        try:
            st = os.stat(c2h(movie["movieFile"]["path"]))
            good = st.st_ino == i["st"].st_ino or st.st_size == i["st"].st_size
        except (OSError, KeyError, TypeError):
            good = False
        (ok if good else bad).append(i)
    links = sum(1 for i in ok if os.stat(i["path"]).st_nlink > 1)
    print(f"Команда импорта: {status}.")
    print(f"Импортировано: {len(ok)} из {len(todo)}" + (f" (жёстких ссылок: {links})" if ok else "") + ".")
    if bad:
        log_action(f"PARTIAL import {plan['hash'][:8]}: not imported {[os.path.basename(i['path']) for i in bad]}")
        print("\nВЫПОЛНЕНО ЧАСТИЧНО. Не импортированы:")
        for i in bad:
            print(f"   - {os.path.basename(i['path'])} → {i['label']}")
        print(HANDOFF)
        return 2
    log_action(f"DONE import {plan['hash'][:8]} -> {plan['target']['ref']} files={len(ok)}")
    if links < len(ok):
        print("ВНИМАНИЕ: часть файлов скопирована, а не привязана ссылкой — место занято дважды. " + HANDOFF)
    print(f"ГОТОВО: «{plan['target']['title']}» — файлы в библиотеке, Jellyfin подхватит их сам за пару минут.")
    return 0


# ---------- удаление отдельных сезонов ----------
RECHECK_MBPS = 23   # скорость перепроверки раздачи на USB-диске /mnt/media (замер 2026-11)


def parse_seasons(values):
    out = set()
    for v in values:
        for part in re.split(r"[,\s]+", str(v)):
            if not part:
                continue
            if not re.fullmatch(r"[Ss]?\d{1,3}", part):
                raise Fail(f"«{part}» — не номер сезона. Пример: --season 2 или --season 2 3")
            out.add(int(part.lstrip("Ss")))
    if not out:
        raise Fail("после --season нужен хотя бы один номер сезона")
    return sorted(out)


def season_watch(series_dir, del_paths):
    """{user: 'просмотрено X из Y'} по удаляемым сериям; {} если Jellyfin недоступен."""
    out = {}
    try:
        h = jellyfin_headers()
        view = jellyfin_view() or {}
        ids = (view.get(series_dir) or {}).get("ids") or []
        for u in http("GET", f"{JELLYFIN_URL}/Users", h):
            seen = total = 0
            for sid in ids:
                q = urllib.parse.urlencode({"userId": u["Id"], "Fields": "Path"})
                for it in (http("GET", f"{JELLYFIN_URL}/Shows/{sid}/Episodes?{q}", h) or {}).get("Items", []):
                    if c2h(it.get("Path") or "") in del_paths:
                        total += 1
                        seen += 1 if (it.get("UserData") or {}).get("Played") else 0
            if seen:
                out[u["Name"]] = f"просмотрено {seen} из {total}"
    except Exception:  # noqa: BLE001
        return {}
    return out


def build_season_plan(e, seasons):
    if e["kind"] != "series":
        raise Fail("--season работает только для сериалов (series:<номер>)")
    if not os.path.ismount(MEDIA_HOST):
        raise Fail(f"{MEDIA_HOST} не смонтирован — ничего не делаю. {HANDOFF}")
    real = os.path.realpath(e["path"])
    roots = [os.path.join(MEDIA_HOST, r) for r in LIB_ROOTS]
    if not any(os.path.dirname(real) == r for r in roots):
        raise Fail(f"папка тайтла «{e['path']}» вне {roots} — отказ. {HANDOFF}")
    key = arr_key("sonarr")
    series = http("GET", f"{SONARR_URL}/api/v3/series/{e['id']}", key)
    eps = http("GET", f"{SONARR_URL}/api/v3/episode?seriesId={e['id']}", key) or []
    efiles = http("GET", f"{SONARR_URL}/api/v3/episodefile?seriesId={e['id']}", key) or []
    known = sorted(s["seasonNumber"] for s in series.get("seasons", []))
    have = {}
    for f in efiles:
        have.setdefault(f["seasonNumber"], []).append(f)
    summary = ", ".join(f"сезон {s}: {len(have.get(s, []))} файл." for s in known if s in have) or "файлов нет"
    bad = [s for s in seasons if s not in known]
    if bad:
        raise Fail(f"у сериала нет сезона {bad[0]}. Есть: {summary}.")
    del_files = [f for f in efiles if f["seasonNumber"] in seasons]
    if not del_files:
        raise Fail(f"в сезон(ах) {', '.join(map(str, seasons))} нет файлов — удалять нечего. Есть: {summary}.")

    S = {}       # inode -> (size, путь на хосте) удаляемых серий
    for f in del_files:
        p = c2h(f["path"])
        try:
            st = os.lstat(p)
            S[(st.st_dev, st.st_ino)] = (st.st_size, p)
        except OSError:
            pass
    keep = {}    # всё остальное в библиотеке (другие сезоны, другие тайтлы)
    for r in roots:
        for k, v in walk_inodes(r).items():
            if k not in S:
                keep[k] = v

    ep_season = {x["id"]: x["seasonNumber"] for x in eps}
    hs = {}      # hash -> сезоны, для которых раздачу качали (история + очередь)
    for r in http("GET", f"{SONARR_URL}/api/v3/history/series?seriesId={e['id']}", key) or []:
        h = (r.get("downloadId") or "").lower()
        if h and r.get("episodeId") in ep_season:
            hs.setdefault(h, set()).add(ep_season[r["episodeId"]])
    for h, recs in queue_by_hash("series").items():
        for r in recs:
            if r.get("seriesId") == e["id"] and r.get("seasonNumber") is not None:
                hs.setdefault(h, set()).add(r["seasonNumber"])

    torrents = qb("torrents/info") or []
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        files_by_hash = dict(zip([t["hash"] for t in torrents], ex.map(torrent_files_idx, torrents)))
    whole, partial, untouched = [], [], []
    D = set(seasons)
    for t in torrents:
        h = t["hash"].lower()
        files = files_by_hash[t["hash"]]
        in_s = [(i, p, st) for i, p, st in files if (st.st_dev, st.st_ino) in S]
        in_keep = [(i, p, st) for i, p, st in files
                   if (st.st_dev, st.st_ino) not in S and ((st.st_dev, st.st_ino) in keep or st.st_nlink > 1)]
        loose = [(i, p, st) for i, p, st in files
                 if p.lower().endswith(VIDEO_EXT + (".!qb",)) and st.st_nlink == 1]
        t_seasons = hs.get(h, set())
        only_ours = bool(t_seasons) and t_seasons <= D
        info = {"hash": h, "name": t["name"], "size": t["size"], "state": t["state"],
                "path": c2h(t.get("content_path") or ""), "files": files}
        if not in_s and not only_ours:
            if t_seasons & D:
                info["why"] = ("старая раздача на сезоны " + ", ".join(map(str, sorted(t_seasons)))
                               + " без связи с библиотекой: какие файлы чьи — неизвестно")
                untouched.append(info)
            continue
        if not in_keep and (not loose or only_ours):
            info["why"] = "все файлы относятся к удаляемым сезонам"
            whole.append(info)
        elif in_s:
            info["cut"] = in_s
            info["cut_bytes"] = sum(st.st_size for _i, _p, st in in_s)
            info["rest"] = len([1 for _i, p, _st in files if p.lower().endswith(VIDEO_EXT)]) - \
                len([1 for _i, p, _st in in_s if p.lower().endswith(VIDEO_EXT)])
            partial.append(info)
        else:
            info["why"] = "по истории относится к удаляемым сезонам, но её файлы связаны с тем, что остаётся"
            untouched.append(info)

    freed = {k: v[0] for k, v in S.items()}
    for t in whole:
        for _i, _p, st in t["files"]:
            freed[(st.st_dev, st.st_ino)] = st.st_size
    del_paths = {v[1] for v in S.values()}
    plan = {
        "entry": e, "dir": real, "seasons": seasons, "series": series,
        "del_files": sorted(del_files, key=lambda f: f["id"]),
        "del_eps": sorted(x["id"] for x in eps if x["seasonNumber"] in D),
        "S": S, "del_paths": del_paths, "lib_bytes": sum(v[0] for v in S.values()),
        "left": {s: len(v) for s, v in have.items() if s not in D},
        "whole": sorted(whole, key=lambda t: t["hash"]), "partial": sorted(partial, key=lambda t: t["hash"]),
        "untouched": sorted(untouched, key=lambda t: t["hash"]),
        "watch": season_watch(real, del_paths),
        "freed": sum(freed.values()), "free_now": shutil.disk_usage(MEDIA_HOST).free,
    }
    sig = json.dumps([e["ref"], seasons, [f["id"] for f in plan["del_files"]], [t["hash"] for t in plan["whole"]],
                      [(t["hash"], sorted(i for i, _p, _st in t["cut"])) for t in plan["partial"]]], sort_keys=True)
    plan["token"] = hashlib.sha256(sig.encode()).hexdigest()[:8]
    return plan


def print_season_plan(plan):
    e = plan["entry"]
    left = ", ".join(f"сезон {s} ({n} файл.)" for s, n in sorted(plan["left"].items())) or "ничего"
    print(f"Тайтл:    {e['title']} ({e['year']})  [{e['ref']}]")
    print(f"Удаляю:   сезон(ы) {', '.join(map(str, plan['seasons']))}")
    print(f"Остаётся: {left}")
    watch = "; ".join(f"{u}: {w}" for u, w in sorted(plan["watch"].items())) or "эти серии никто не смотрел"
    print(f"Просмотр удаляемых серий: {watch}")
    print()
    print(f"1. Sonarr: {len(plan['del_files'])} файл(ов) серий ({gb(plan['lib_bytes'])}); "
          "эти сезоны снимаются с отслеживания, чтобы не скачались заново")
    n = 2
    if plan["whole"]:
        print(f"{n}. qBittorrent — удаляю целиком вместе с данными:")
        for t in plan["whole"]:
            print(f"   - {t['hash'][:8]}  {t['name']}  {gb(t['size'])}  [{t['state']}] — {t['why']}")
        n += 1
    if plan["partial"]:
        print(f"{n}. qBittorrent — общий пак: убираю из раздачи только файлы этих сезонов, раздача остаётся:")
        for t in plan["partial"]:
            mins = max(1, round((t["size"] - t["cut_bytes"]) / (RECHECK_MBPS * 2**20) / 60))
            print(f"   - {t['hash'][:8]}  {t['name']}  — убираю {len(t['cut'])} файл. ({gb(t['cut_bytes'])}), "
                  f"остаётся {t['rest']} видео; потом qBittorrent перепроверит раздачу (~{mins} мин)")
        n += 1
    if not plan["whole"] and not plan["partial"]:
        print(f"{n}. qBittorrent: раздач с файлами этих сезонов нет")
        n += 1
    print(f"{n}. Seerr: не трогаю (сериал остаётся)")
    print(f"{n + 1}. Jellyfin: обновление библиотеки")
    print()
    print(f"Освободится: ~{gb(plan['freed'])} (сейчас свободно {gb(plan['free_now'])})")
    if plan["untouched"]:
        print()
        print("НЕ ТРОНУ:")
        for t in plan["untouched"]:
            print(f"   - {t['hash'][:8]}  {t['name']}  {gb(t['size'])} — {t['why']}")
    if not plan["left"]:
        print()
        print("После этого у сериала не останется ни одного файла, но запись в Sonarr сохранится.")
        print(f"Если сериал больше не нужен совсем — лучше удалить его целиком: delete {e['ref']}")


def execute_seasons(plan, token_file):
    e = plan["entry"]
    key = arr_key("sonarr")
    problems = []
    free_before = shutil.disk_usage(MEDIA_HOST).free
    try:
        os.remove(token_file)
    except OSError:
        pass
    log_action(f"START delete {e['ref']} seasons={plan['seasons']} files={len(plan['del_files'])} "
               f"whole={[t['hash'][:8] for t in plan['whole']]} partial={[t['hash'][:8] for t in plan['partial']]}")

    # 0. в общих паках сначала снять файлы с закачки, иначе qBittorrent начнёт качать их заново
    try:
        for t in plan["partial"]:
            ids = "|".join(str(i) for i, _p, _st in t["cut"])
            qb("torrents/filePrio", post=f"hash={t['hash']}&id={ids}&priority=0")
    except Exception as ex:  # noqa: BLE001
        log_action(f"FAIL {e['ref']} filePrio: {ex}")
        print(f"ОШИБКА: qBittorrent не принял смену приоритета файлов ({ex}). Ничего не удалено.")
        print(HANDOFF)
        return 1

    # 1. Sonarr: снять с отслеживания, затем удалить файлы серий
    try:
        series = http("GET", f"{SONARR_URL}/api/v3/series/{e['id']}", key)
        for s in series.get("seasons", []):
            if s["seasonNumber"] in plan["seasons"]:
                s["monitored"] = False
        http("PUT", f"{SONARR_URL}/api/v3/series/{e['id']}", key, series)
        if plan["del_eps"]:
            http("PUT", f"{SONARR_URL}/api/v3/episode/monitor", key, {"episodeIds": plan["del_eps"], "monitored": False})
        http("DELETE", f"{SONARR_URL}/api/v3/episodefile/bulk", key,
             {"episodeFileIds": [f["id"] for f in plan["del_files"]]}, timeout=180)
    except Exception as ex:  # noqa: BLE001
        log_action(f"FAIL {e['ref']} sonarr season delete: {ex}")
        print(f"ОШИБКА: Sonarr не удалил файлы сезона ({ex}). Раздачи не тронуты (в общих паках файлам "
              "этих сезонов уже выставлен приоритет «не качать»).")
        print(HANDOFF)
        return 1
    for _ in range(12):
        if not any(os.path.lexists(p) for p in plan["del_paths"]):
            break
        time.sleep(5)
    left_lib = [p for p in plan["del_paths"] if os.path.lexists(p)]
    if left_lib:
        problems.append(f"Sonarr оставил в библиотеке файлов: {len(left_lib)}, например {left_lib[0]}")
    print(f"1. Sonarr: удалено файлов серий — {len(plan['del_paths']) - len(left_lib)} из {len(plan['del_paths'])}, "
          "сезоны сняты с отслеживания")

    # 2. раздачи целиком
    if plan["whole"]:
        hashes = "|".join(t["hash"] for t in plan["whole"])
        try:
            qb("torrents/delete", post=f"hashes={hashes}&deleteFiles=true")
            left = None
            for _ in range(12):
                time.sleep(5)
                left = qb(f"torrents/info?hashes={hashes}") or []
                if not left and not any(t["path"] and os.path.lexists(t["path"]) for t in plan["whole"]):
                    break
            if left:
                problems.append("qBittorrent не удалил раздачи: " + ", ".join(t["hash"][:8] for t in left))
            for t in plan["whole"]:
                if t["path"] and os.path.lexists(t["path"]):
                    problems.append(f"данные раздачи остались на диске: {t['path']}")
            print(f"2. qBittorrent: удалено раздач целиком — {len(plan['whole']) - len(left or [])} из {len(plan['whole'])}")
        except Exception as ex:  # noqa: BLE001
            problems.append(f"qBittorrent: {ex}")
            print(f"2. qBittorrent: ОШИБКА ({ex})")

    # 3. общие паки: убрать копии файлов этих сезонов из папки раздачи и перепроверить
    dl_root = os.path.join(MEDIA_HOST, "downloads") + os.sep
    for t in plan["partial"]:
        removed = 0
        for _i, p, st0 in t["cut"]:
            try:
                st = os.lstat(p)
                # удаляем только тот самый файл и только если библиотека его уже отпустила
                if not os.path.realpath(p).startswith(dl_root) or (st.st_dev, st.st_ino) != (st0.st_dev, st0.st_ino):
                    problems.append(f"файл в раздаче изменился, не трогаю: {p}")
                    continue
                if st.st_nlink > 1:
                    problems.append(f"на файл ещё есть ссылка из библиотеки, не трогаю: {p}")
                    continue
                os.remove(p)
                removed += 1
                d = os.path.dirname(p)
                while d.startswith(dl_root) and d != t["path"] and not os.listdir(d):
                    os.rmdir(d)
                    d = os.path.dirname(d)
            except OSError as ex:
                problems.append(f"не удалил {p}: {ex}")
        try:
            qb("torrents/recheck", post=f"hashes={t['hash']}")
            mins = max(1, round((t["size"] - t["cut_bytes"]) / (RECHECK_MBPS * 2**20) / 60))
            print(f"3. Пак {t['hash'][:8]}: убрано файлов — {removed} из {len(t['cut'])}; запущена перепроверка (~{mins} мин). "
                  "Пока она идёт, раздача может показывать «проверка» или ненадолго «загрузка» — это нормально, не трогай её.")
        except Exception as ex:  # noqa: BLE001
            problems.append(f"не запустилась перепроверка раздачи {t['hash'][:8]}: {ex}")

    # 4. пустые папки сезонов в библиотеке (там могли остаться субтитры от Bazarr)
    for d in sorted({os.path.dirname(p) for p in plan["del_paths"]}):
        try:
            if os.path.realpath(d) == plan["dir"] or not os.path.realpath(d).startswith(plan["dir"] + os.sep):
                continue
            if not os.path.isdir(d):
                continue
            if any(f.lower().endswith(VIDEO_EXT) for _r, _s, fs in os.walk(d) for f in fs):
                continue
            shutil.rmtree(d)
        except OSError as ex:
            problems.append(f"не убрал папку сезона {d}: {ex}")

    # 5. Jellyfin
    try:
        http("POST", f"{JELLYFIN_URL}/Library/Refresh", jellyfin_headers())
        print("4. Jellyfin: обновление библиотеки запущено")
    except Exception as ex:  # noqa: BLE001
        problems.append(f"Jellyfin: {ex}")

    free_after = shutil.disk_usage(MEDIA_HOST).free
    print()
    print(f"Освободилось: {gb(max(0, free_after - free_before))}. Свободно теперь: {gb(free_after)}.")
    if plan["untouched"]:
        print("Не тронуты: " + ", ".join(t["hash"][:8] for t in plan["untouched"]) + " — см. план.")
    if problems:
        log_action(f"PARTIAL {e['ref']} seasons={plan['seasons']}: {problems}")
        print("\nВЫПОЛНЕНО ЧАСТИЧНО. Осталось:")
        for p in problems:
            print(f"   - {p}")
        print(HANDOFF)
        return 2
    log_action(f"DONE {e['ref']} seasons={plan['seasons']} freed={free_after - free_before}")
    print(f"ГОТОВО: сезон(ы) {', '.join(map(str, plan['seasons']))} удалены, остальное на месте.")
    return 0


# ---------- поиск раздач с русской озвучкой и закачка ----------
PROWLARR_URL = "http://127.0.0.1:9696"
FLARE_URL = "http://127.0.0.1:8191/v1"     # FlareSolverr: страницы трекеров за Cloudflare
SEARCH_TTL = 60 * 60
SEARCH_SHOW = 20
ARR_SEARCH_WAIT = 100                      # Sonarr на аниме-сезоне ищет по серии на каждом трекере — минутами
MIN_FREE_AFTER = 30 * 2**30                # столько должно остаться свободным после закачки
RU_STRONG = re.compile(
    r"(?i)(?<![a-zа-я])(MVO|DVO|AVO|VO|Dub|ПМ|ЛМ|ДБ|Дубляж\w*|Многоголос\w*|Двухголос\w*|Одноголос\w*|RUS\(int\)|"
    r"LostFilm|NewStudio|HDrezka|EniaHD|Jaskier|Kerob|TVShows|Кубик\w*|Пифагор|Pifagor|Profix|HamsterStudio|AlexFilm|"
    r"RuDub|AniLibria|AniDub|Dream ?Cast|Studio ?Band|AniStar|SHIZA|AniFilm|AniRise|AniMedia|Amazing Dubbing|AniMaunt)(?![a-zа-я])")
RU_WEAK = re.compile(r"(?i)[Ѐ-ӿ]|(?<![a-z])(RUS|Russian)(?![a-z])")
RU_TRAP = re.compile(r"(?i)(Erai-raws|Multiple Subtitle|MultiSub|Multi-Subs)")   # [RUS] в списке субтитров, не озвучка
RU_EXT = re.compile(r"(?i)RUS\(ext\)")
JUNK = re.compile(r"(?i)(тизер|трейлер|trailer|teaser|саундтрек|soundtrack|(?<![a-z])OST(?![a-z])|киноляп|фильм о фильме|"
                  r"дополнительные материалы)")
REJ_PARSE = re.compile(r"(?i)(unknown series|unknown movie|unable to parse|unable to identify|title mismatch)")
RU_RANK = {"да": 0, "вер.": 1, "внеш.": 2, "нет": 3}


RU_TRACKER = re.compile(r"(?i)(rutracker|kinozal|noname|nnm|rutor|anidub|animelayer|bigfan)")
FOREIGN_DUB = re.compile(r"(?i)(english|eng|german|french|spanish|italian|ita|multi|dual)[\s._-]*(dub|audio)")


def ru_level(title, indexer=""):
    if RU_TRAP.search(title):
        return "нет"
    if RU_EXT.search(title) and "RUS(int)" not in title:
        return "внеш."
    weak = bool(RU_WEAK.search(title))
    strong = bool(RU_STRONG.search(FOREIGN_DUB.sub(" ", title)))
    if RU_TRACKER.search(indexer or ""):
        return "да" if strong else "вер."
    # на нерусском трекере «Dub» сам по себе значит английский дубляж
    if strong and weak:
        return "да"
    return "вер." if weak else "нет"


def quality_tag(title, fallback=""):
    m = re.search(r"(?i)(2160p|1080p|720p|576p|480p|\b4K\b|UHD)", title)
    if m:
        return {"4k": "2160p", "uhd": "2160p"}.get(m.group(1).lower(), m.group(1).lower())
    m = re.search(r"(\d{3,4}p)", fallback or "")
    return m.group(1) if m else "?"


def title_seasons(title):
    """Номера сезонов, упомянутые в названии раздачи (пусто — сезон не указан)."""
    out = set()
    for a, b in re.findall(r"(?i)(?<![a-z0-9])S(\d{1,2})\s*[-–]\s*S?(\d{1,2})(?!\d)", title):
        out.update(range(int(a), int(b) + 1))
    for rx in (r"(?i)(?<![a-z0-9])S(\d{1,2})(?=E\d|[^0-9a-z]|$)", r"(?i)Season[\s._]*(\d{1,2})", r"(?i)Сезон:?\s*(\d{1,2})",
               r"(?i)(\d{1,2})\s*сезон", r"(?i)TV-(\d)(?!\d)", r"(?i)\[ТВ-(\d)\]"):
        out.update(int(x) for x in re.findall(rx, title))
    return out


def all_tokens(s):
    stop = {"the", "and", "of", "a", "и", "в", "на"}
    return [w for w in norm(s).split() if (len(w) >= 2 or w.isdigit()) and w not in stop]


def library_now(e, season=None):
    """Одна строка: что по этому тайтлу уже лежит в библиотеке."""
    try:
        if e["kind"] == "movie":
            mf = (http("GET", f"{RADARR_URL}/api/v3/movie/{e['id']}", arr_key("radarr")) or {}).get("movieFile")
            if not mf:
                return "файла нет", set()
            langs = {l.get("name") for l in mf.get("languages") or []}
            return f"{mf.get('relativePath')} ({gb(mf.get('size') or 0)}, языки: {lang_names(mf)})", langs
        fs = http("GET", f"{SONARR_URL}/api/v3/episodefile?seriesId={e['id']}", arr_key("sonarr")) or []
        if season is not None:
            fs = [f for f in fs if f["seasonNumber"] == season]
        if not fs:
            return "файлов нет", set()
        langs = set()
        for f in fs:
            langs.update(l.get("name") for l in f.get("languages") or [])
        per = {}
        for f in fs:
            per[f["seasonNumber"]] = per.get(f["seasonNumber"], 0) + 1
        where = ", ".join(f"сезон {s}: {n} файл." for s, n in sorted(per.items()))
        return f"{where} (языки: {', '.join(sorted(x for x in langs if x))})", langs
    except Exception as ex:  # noqa: BLE001
        return f"не удалось узнать ({ex})", set()


def search_names(e):
    jf = (jellyfin_view() or {}).get(os.path.realpath(e["path"])) or {}
    names = [jf.get("name") or "", e["title"], e["orig"]] + [a for a in e["alt"] if re.search("[Ѐ-ӿ]", a)][:1]
    out = []
    for n in names:
        n = re.sub(r"\s*\(\d{4}\)\s*$", "", n or "").strip()
        if n and all(norm(n) != norm(o) for o in out):
            out.append(n)
    return out


def gather_candidates(e, season=None, query=None):
    """Все раздачи для тайтла: Radarr/Sonarr + Prowlarr, без дублей, русские первыми. -> (names, queries, notes, cands)"""
    names = search_names(e)
    queries = names[:3] + ([query] if query else [])
    notes, cands = [], []

    def from_arr():
        app, url = arr_app(e["kind"])
        if e["kind"] == "movie":
            q = f"movieId={e['id']}"
        elif season is not None:
            try:
                if (http("GET", f"{url}/api/v3/series/{e['id']}", arr_key(app)) or {}).get("seriesType") == "anime":
                    # аниме-сезон Sonarr ищет по серии на каждом трекере (минуты) и рус. паки всё равно не находит
                    notes.append("аниме: поиск Sonarr пропущен (медленный и не видит русские паки), ищу через Prowlarr")
                    return []
            except Exception:  # noqa: BLE001
                pass
            q = f"seriesId={e['id']}&seasonNumber={season}"
        else:
            notes.append("сезон не указан: поиск Sonarr пропущен, ищу через Prowlarr по названию (добавь --season N для точности)")
            return []
        try:
            return http("GET", f"{url}/api/v3/release?{q}", arr_key(app), timeout=ARR_SEARCH_WAIT) or []
        except Exception as ex:  # noqa: BLE001
            notes.append(f"{app.capitalize()} не уложился в {ARR_SEARCH_WAIT} с ({ex}) — показаны только результаты Prowlarr")
            return []

    def from_prowlarr(query):
        cat = "2000" if e["kind"] == "movie" else "5000"
        q = urllib.parse.urlencode({"query": query, "type": "search", "limit": 100}) + f"&categories={cat}"
        try:
            return query, http("GET", f"{PROWLARR_URL}/api/v1/search?{q}", arr_key("prowlarr"), timeout=180) or []
        except Exception as ex:  # noqa: BLE001
            notes.append(f"Prowlarr не ответил на запрос «{query}» ({ex})")
            return query, []

    with concurrent.futures.ThreadPoolExecutor(5) as ex:
        fut_arr = ex.submit(from_arr)
        prow = list(ex.map(from_prowlarr, queries))
        arr_res = fut_arr.result()

    seen = set()
    for r in arr_res:
        if r.get("protocol") != "torrent":
            continue
        if e["kind"] == "movie" and r.get("mappedMovieId") not in (None, 0, e["id"]):
            continue
        k = r.get("infoUrl") or r.get("guid")
        if k in seen or JUNK.search(r.get("title") or ""):
            continue
        seen.add(k)
        cands.append({"title": r["title"], "size": r.get("size") or 0, "seeders": r.get("seeders") or 0,
                      "indexer": (r.get("indexer") or "").replace(" (Prowlarr)", ""), "source": "arr",
                      "guid": r.get("guid"), "indexerId": r.get("indexerId"), "downloadUrl": r.get("downloadUrl"),
                      "magnetUrl": r.get("magnetUrl"), "infoUrl": r.get("infoUrl"),
                      "rejections": list(r.get("rejections") or []),
                      "q": quality_tag(r["title"], ((r.get("quality") or {}).get("quality") or {}).get("name"))})
    token_sets = [all_tokens(n) for n in names if all_tokens(n)]
    for query, res in prow:
        qt = all_tokens(query)
        for r in res:
            title = r.get("title") or ""
            k = r.get("infoUrl") or r.get("guid")
            if r.get("protocol") != "torrent" or k in seen or JUNK.search(title):
                continue
            tt = set(all_tokens(title))
            if not (any(all(w in tt for w in ts) for ts in token_sets) or (query and query == query and all(w in tt for w in qt))):
                continue
            if e["kind"] == "movie" and e["year"]:
                years = [int(y) for y in re.findall(r"(?<!\d)(19\d\d|20\d\d)(?!\d)", title)]
                if years and all(abs(y - e["year"]) > 1 for y in years):
                    continue
            seen.add(k)
            cands.append({"title": title, "size": r.get("size") or 0, "seeders": r.get("seeders") or 0,
                          "indexer": r.get("indexer") or "", "source": "prowlarr", "guid": r.get("guid"),
                          "indexerId": None, "downloadUrl": r.get("downloadUrl"), "magnetUrl": r.get("magnetUrl"),
                          "infoUrl": r.get("infoUrl"), "rejections": [], "q": quality_tag(title)})
    uniq = {}
    for c in cands:   # Knaben пересказывает Nyaa и TPB: одна раздача приходит дважды
        k = (norm(c["title"]), c["size"])
        if k not in uniq or c["seeders"] > uniq[k]["seeders"]:
            uniq[k] = c
    cands = list(uniq.values())
    if season is not None:
        cands = [c for c in cands if not title_seasons(c["title"]) or season in title_seasons(c["title"])]
    for c in cands:
        c["ru"] = ru_level(c["title"], c["indexer"])
    cands.sort(key=lambda c: (RU_RANK[c["ru"]], c["seeders"] == 0, -c["seeders"]))
    return names, queries, notes, cands


def save_search(e, season, cands):
    os.makedirs(os.path.join(STATE_DIR, "search"), exist_ok=True)
    path = os.path.join(STATE_DIR, "search", e["ref"].replace(":", "-") + ".json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # в ссылках на закачку есть ключ Prowlarr
    with os.fdopen(fd, "w") as f:
        json.dump({"time": time.time(), "ref": e["ref"], "season": season, "cands": cands}, f, ensure_ascii=False)


def cmd_search(args):
    e = find_entry(args.ref)
    if args.season is not None and e["kind"] != "series":
        raise Fail("--season имеет смысл только для сериалов")
    names, queries, notes, cands = gather_candidates(e, args.season, args.query)
    total = len(cands)
    cands = cands[:SEARCH_SHOW]

    now, _langs = library_now(e, args.season)
    print(f"Ищу для:  {names[0]} ({e['year']})  [{e['ref']}]" + (f", сезон {args.season}" if args.season is not None else ""))
    print(f"Сейчас в библиотеке: {now}")
    print(f"Запросы:  {' | '.join(queries)}")
    for n in notes:
        print(f"Замечание: {n}")
    print()
    if not cands:
        print("Ничего подходящего не найдено.")
        print("Можно попробовать другое название: search " + e["ref"] + " --query \"название как на трекере\"")
        return 0
    print(" №  рус    сиды    размер  кач.    трекер          название")
    for n, c in enumerate(cands, 1):
        c["n"] = n
        t = c["title"] if len(c["title"]) <= 150 else c["title"][:147] + "…"
        print(f"{n:>2}  {c['ru']:<5} {c['seeders']:>5}  {gb(c['size']):>8}  {c['q']:<6}  {c['indexer'][:14]:<14}  {t}")
    save_search(e, args.season, cands)
    print()
    why = {}
    for c in cands:
        if c["ru"] in ("да", "вер.") and c["rejections"]:
            r = re.sub(r"\s*\(.*$", "", c["rejections"][0])[:90]
            why[r] = why.get(r, 0) + 1
    if why:
        app = "Radarr" if e["kind"] == "movie" else "Sonarr"
        top = sorted(why.items(), key=lambda kv: -kv[1])[:3]
        print(f"Почему {app} не берёт русские раздачи сам: " + "; ".join(f"«{r}» — {n} шт." for r, n in top))
    if total > len(cands):
        print(f"Показаны лучшие {len(cands)} из {total}.")
    print("Колонка «рус»: да — в названии указана озвучка; вер. — русский трекер, но озвучка в названии не названа "
          "(может быть только оригинал с субтитрами); внеш. — озвучка отдельными файлами, Jellyfin её не подхватит; нет — без русского.")
    print(f"Подробности о раздаче и план закачки: grab {e['ref']} <№>   (номера действуют 1 час)")
    return 0


def bdecode(b, i=0):
    c = b[i:i + 1]
    if c == b"i":
        j = b.index(b"e", i)
        return int(b[i + 1:j]), j + 1
    if c == b"l":
        i += 1
        out = []
        while b[i:i + 1] != b"e":
            v, i = bdecode(b, i)
            out.append(v)
        return out, i + 1
    if c == b"d":
        i += 1
        out = {}
        while b[i:i + 1] != b"e":
            k, i = bdecode(b, i)
            start = i
            v, i = bdecode(b, i)
            out[k] = v
            if k == b"info":
                out["__info_span"] = (start, i)
        return out, i + 1
    j = b.index(b":", i)
    n = int(b[i:j])
    return b[j + 1:j + 1 + n], j + 1 + n


def torrent_meta(data):
    try:
        top, _ = bdecode(data)
        info = top[b"info"]
        s, e_ = top["__info_span"]
    except Exception:  # noqa: BLE001
        raise Fail(f"трекер отдал не торрент-файл (первые байты: {data[:40]!r}). Попробуй другую раздачу. ")
    dec = lambda x: x.decode("utf-8", "replace")  # noqa: E731
    name = dec(info.get(b"name.utf-8") or info.get(b"name") or b"")
    if b"files" in info:
        files = [("/".join(dec(p) for p in (f.get(b"path.utf-8") or f.get(b"path") or [])), f.get(b"length", 0))
                 for f in info[b"files"] if b"p" not in (f.get(b"attr") or b"")]          # без pad-файлов выравнивания
        files = [(p, n) for p, n in files if not p.startswith((".pad/", "_____padding_file"))]
    else:
        files = [(name, info.get(b"length", 0))]
    v1 = hashlib.sha1(data[s:e_]).hexdigest()
    # у гибридных (v1+v2) и v2-торрентов qBittorrent использует как идентификатор усечённый SHA-256, а не SHA-1
    ids = {v1, hashlib.sha256(data[s:e_]).hexdigest()[:40]}
    return {"hash": v1, "ids": ids, "name": name, "files": files, "size": sum(n for _p, n in files)}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def fetch_release(c):
    """-> ('torrent', bytes) | ('magnet', url)"""
    if not c.get("downloadUrl"):
        if c.get("magnetUrl"):
            return "magnet", c["magnetUrl"]
        raise Fail("у этой раздачи нет ссылки на закачку. Выбери другую.")
    url = c["downloadUrl"].replace("://prowlarr:9696", "://127.0.0.1:9696")
    opener = urllib.request.build_opener(_NoRedirect)
    last = None
    for attempt in range(4):
        try:
            with opener.open(urllib.request.Request(url, headers=arr_key("prowlarr")), timeout=90) as r:
                return "torrent", r.read()
        except urllib.error.HTTPError as ex:
            loc = ex.headers.get("Location") or ""
            if ex.code in (301, 302, 303, 307, 308) and loc.startswith("magnet:"):
                return "magnet", loc
            last = f"HTTP {ex.code}"
        except Exception as ex:  # noqa: BLE001
            last = str(ex)
        time.sleep(7)   # rutracker.org периодически отдаёт 521 на пару секунд
    raise Fail(f"не удалось скачать торрент-файл с трекера ({last}). Попробуй позже или другую раздачу.")


def magnet_hash(url):
    m = re.search(r"xt=urn:btih:([0-9A-Za-z]+)", url)
    if not m:
        raise Fail("непонятная magnet-ссылка. Выбери другую раздачу.")
    h = m.group(1)
    if len(h) == 32:
        import base64
        h = base64.b32decode(h.upper()).hex()
    return h.lower()


def tracker_details(url):
    """Строки со страницы раздачи (перевод, аудио, видео) — в названии из Prowlarr студия озвучки вырезана."""
    if not url or not re.search(r"(rutracker|kinozal|nnm-?club)", url):
        return []
    import html as _html
    try:
        req = urllib.request.Request(FLARE_URL, method="POST", headers={"Content-Type": "application/json"},
                                     data=json.dumps({"cmd": "request.get", "url": url, "maxTimeout": 60000}).encode())
        with urllib.request.urlopen(req, timeout=90) as r:
            page = (json.load(r).get("solution") or {}).get("response") or ""
    except Exception as ex:  # noqa: BLE001
        return [f"(страницу раздачи прочитать не удалось: {ex})"]
    out = []
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    if m:
        out.append("Полное название: " + re.sub(r"\s+", " ", _html.unescape(m.group(1))).strip()[:400])
    i = page.find('class="post_body"')            # RuTracker: первый пост; у остальных трекеров — вся страница
    chunk = page[i:i + 20000] if i > 0 else re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    text = _html.unescape(re.sub(r"<[^>]+>", "\n", chunk))
    lines = [re.sub(r"\s+", " ", l).strip() for l in text.split("\n") if l.strip()]
    label = re.compile(r"^(Перевод|Озвуч\w*|Аудио|Звук|Видео|Качество( видео)?|Субтитры|Реклама)\s*[\d-]*\s*(:|$)")
    for j, l in enumerate(lines):
        if label.match(l) and len(out) < 16:
            val = "" if len(l) > 45 else " ".join(x for x in lines[j + 1:j + 3] if not label.match(x))
            out.append(f"{l[:160]} {val[:200]}".strip())
    return out or ["(на странице раздачи нет описания)"]


def find_older_version(meta):
    """Уже скачанная раздача с тем же именем папки — прежний состав того же пака.
    -> None | {"mode": "update"|"differs"|"same", "old": torrent, ...}"""
    if not meta["name"] or not meta["files"]:
        return None
    new = dict(meta["files"])
    for t in qb("torrents/info") or []:
        if t["name"] != meta["name"] or t.get("progress", 0) < 1:
            continue
        root = c2h(t.get("content_path") or "")
        old = {}
        for p, st in torrent_files(t):
            old[os.path.relpath(p, root) if os.path.isdir(root) else os.path.basename(p)] = st.st_size
        if not old:
            continue
        gone = sorted(r for r in old if r not in new)
        differ = sorted(r for r in old if r in new and old[r] != new[r])
        added = sorted(r for r in new if r not in old)
        if gone or differ:
            why = (f"файл «{differ[0]}» в новой раздаче другого размера" if differ else f"файла «{gone[0]}» в новой раздаче больше нет")
            return {"mode": "differs", "old": t, "why": why}
        if not added:
            return {"mode": "same", "old": t}
        return {"mode": "update", "old": t, "reuse": len(old), "added": added, "added_bytes": sum(new[r] for r in added)}
    return None


def build_grab(args, details=True):
    e = find_entry(args.ref)
    path = os.path.join(STATE_DIR, "search", e["ref"].replace(":", "-") + ".json")
    try:
        cache = json.load(open(path))
    except (OSError, ValueError):
        raise Fail(f"сначала нужен поиск: search {e['ref']}")
    if time.time() - cache["time"] > SEARCH_TTL:
        raise Fail(f"результаты поиска устарели (старше часа). Повтори: search {e['ref']}")
    c = next((x for x in cache["cands"] if x.get("n") == args.n), None)
    if c is None:
        raise Fail(f"в последнем поиске нет раздачи №{args.n} (есть 1–{len(cache['cands'])}).")
    # торрент-файл качаем один раз на план+выполнение: у Kinozal дневной лимит на скачивание
    blob = os.path.join(STATE_DIR, "tmp", f"grab-{e['ref'].replace(':', '-')}-{args.n}-{int(cache['time'])}")
    try:
        raw = open(blob, "rb").read()
        kind, payload = ("magnet", raw[7:].decode()) if raw.startswith(b"MAGNET:") else ("torrent", raw)
    except OSError:
        kind, payload = fetch_release(c)
        os.makedirs(os.path.dirname(blob), exist_ok=True)
        with open(blob, "wb") as f:
            f.write(b"MAGNET:" + payload.encode() if kind == "magnet" else payload)
    if kind == "torrent":
        meta = torrent_meta(payload)
    else:
        dn = urllib.parse.parse_qs(urllib.parse.urlparse(payload).query).get("dn", [""])[0]
        meta = {"hash": magnet_hash(payload), "name": dn, "files": [], "size": c["size"]}
        meta["ids"] = {meta["hash"]}
    have = [t for t in [qb_find(meta["ids"])] if t]
    if have:
        raise Fail(f"эта раздача уже есть в qBittorrent: «{have[0]['name']}», {have[0].get('progress', 0) * 100:.0f}%. "
                   "Если она скачана, но не видна в Jellyfin — смотри команду stuck.")
    older = find_older_version(meta) if kind == "torrent" else None
    if older and older["mode"] == "same":
        raise Fail(f"в этой раздаче те же файлы, что уже скачаны в «{older['old']['name']}» ({older['old']['hash'][:8]}): "
                   "раздачу на трекере просто перезалили, новых серий в ней нет. Качать нечего.")
    update = older if older and older["mode"] == "update" else None
    need = update["added_bytes"] if update else meta["size"]
    free = shutil.disk_usage(MEDIA_HOST).free
    if free - need < MIN_FREE_AFTER:
        raise Fail(f"не хватит места: нужно {gb(need)}, свободно {gb(free)}, а после закачки должно остаться "
                   f"не меньше {gb(MIN_FREE_AFTER)}. Сначала освободи место (удаление) или выбери раздачу меньше.")
    category, base = ("radarr", "/data/downloads/complete/movies") if e["kind"] == "movie" else ("tv-sonarr", "/data/downloads/complete/tv")
    savepath, note = base, ""
    clash = [p for p in (os.path.join(c2h(base), meta["name"]),
                         os.path.join(MEDIA_HOST, "downloads/incomplete", meta["name"]),
                         os.path.join(MEDIA_HOST, "downloads/incomplete", category, meta["name"]))
             if meta["name"] and os.path.lexists(p)]
    if update:
        # прежний состав того же пака, старые файлы совпадают по размеру: меняем раздачу на месте, докачаются только новые
        savepath = update["old"]["save_path"].rstrip("/")
        category = update["old"].get("category") or category
        clash = []
    elif clash or not meta["name"] or older:
        # повторное добавление в ту же папку перезаписывает файлы, на которые есть жёсткие ссылки из библиотеки
        savepath = f"{base}/mc-{meta['hash'][:8]}"
        if older:
            clash = clash or [older["old"]["name"]]
            note = (f"это новый состав уже скачанной раздачи {older['old']['hash'][:8]}, но {older['why']} — обновить на месте нельзя "
                    "(испортились бы файлы в библиотеке), качаю целиком в отдельную папку; старая раздача остаётся")
        else:
            note = ("на диске уже есть папка с таким именем — качаю в отдельную, старое не трогаю" if clash
                    else "magnet-ссылка: имя папки заранее неизвестно — качаю в отдельную папку")
    via_arr = (c["source"] == "arr" and c.get("guid") and c.get("indexerId") is not None and not clash and not update
               and not any(REJ_PARSE.search(r) for r in c["rejections"])
               and not os.environ.get("MEDIA_CTL_DIRECT"))   # переменная — только для теста прямого пути
    now, langs = library_now(e, cache.get("season"))
    plan = {"entry": e, "cand": c, "kind": kind, "payload": payload, "meta": meta, "category": category,
            "savepath": savepath, "note": note, "via_arr": bool(via_arr), "now": now, "now_langs": langs,
            "free": free, "season": cache.get("season"), "update": update, "need": need,
            "details": tracker_details(c.get("infoUrl")) if details else []}
    sig = json.dumps([e["ref"], meta["hash"], savepath, category, plan["via_arr"], update["old"]["hash"] if update else None])
    plan["token"] = hashlib.sha256(sig.encode()).hexdigest()[:8]
    return plan


def print_grab_plan(plan):
    e, c, meta = plan["entry"], plan["cand"], plan["meta"]
    app = "Radarr" if e["kind"] == "movie" else "Sonarr"
    print(f"Для:      {e['title']} ({e['year']})  [{e['ref']}]" + (f", сезон {plan['season']}" if plan["season"] is not None else ""))
    print(f"Сейчас в библиотеке: {plan['now']}")
    print()
    print(f"Раздача №{c['n']}: {c['title']}")
    print(f"Трекер:   {c['indexer']}, сидов {c['seeders']}")
    print(f"Размер:   {gb(meta['size'])}" + (f", файлов {len(meta['files'])}" if meta["files"] else "")
          + f" (после закачки останется свободно {gb(plan['free'] - plan['need'])})")
    up = plan["update"]
    if up:
        print(f"ОБНОВЛЕНИЕ: это новый состав уже скачанной раздачи {up['old']['hash'][:8]} «{up['old']['name']}».")
        print(f"          Старые файлы ({up['reuse']} шт.) совпадают по размеру и останутся на месте, докачается только новое: "
              f"{len(up['added'])} файл(ов), {gb(up['added_bytes'])}:")
        for r in up["added"][:5]:
            print(f"          + {r}")
        if len(up["added"]) > 5:
            print(f"          + … ещё {len(up['added']) - 5}")
        print("          Старая раздача в qBittorrent будет заменена новой; файлы и серии в библиотеке не трогаются.")
    if meta["name"]:
        print(f"Внутри:   {meta['name']}")
    vids = [p for p, _n in meta["files"] if p.lower().endswith(VIDEO_EXT)]
    for p in vids[:3]:
        print(f"          · {p}")
    if len(vids) > 3:
        print(f"          · … всего видеофайлов: {len(vids)}")
    if meta["files"] and not vids:
        print("          ВНИМАНИЕ: в раздаче нет видеофайлов (возможно, это только звуковые дорожки или образ диска)")
    if plan["details"]:
        print("Со страницы раздачи:")
        for l in plan["details"]:
            print(f"   {l}")
    has_audio_info = any(re.match(r"(Перевод|Озвуч|Аудио|Звук)", l) for l in plan["details"])
    ru = {"да": "да (озвучка указана в названии)",
          "вер.": ("не подтверждена названием — смотри строки «Перевод» и «Аудио» выше" if has_audio_info else
                   "НЕ ПОДТВЕРЖДЕНА: ни в названии, ни на странице раздачи озвучка не названа — решать хозяину"),
          "внеш.": "ВНИМАНИЕ: отдельными файлами, Jellyfin её не подхватит", "нет": "ВНИМАНИЕ: признаков русской озвучки нет"}[c["ru"]]
    print(f"Русская озвучка: {ru}")
    if "Russian" in plan["now_langs"]:
        print("Замечание: в библиотеке уже есть версия с русской дорожкой.")
    for r in c["rejections"][:3]:
        print(f"Замечание: {app} сам эту раздачу не взял бы — {r}")
    if plan["note"]:
        print(f"Замечание: {plan['note']}")
    print()
    how = (f"через {app} (он сам отследит закачку)" if plan["via_arr"] else
           f"замена раздачи на месте в qBittorrent, категория {plan['category']}" if plan["update"] else
           f"напрямую в qBittorrent, категория {plan['category']}")
    print(f"Как: {how}. Когда докачается, {app} попробует разложить файлы сам;")
    print("     если тайтл не появится в Jellyfin — команда stuck покажет причину, import разложит вручную.")


def cmd_grab(args):
    plan = build_grab(args, details=not args.confirm)
    e = plan["entry"]
    token_file = os.path.join(STATE_DIR, "tokens", plan["token"])
    state = f"grab {e['ref']} {plan['meta']['hash']}"
    if not args.confirm:
        print("ПЛАН ЗАКАЧКИ — пока ничего не добавлено.\n")
        print_grab_plan(plan)
        os.makedirs(os.path.dirname(token_file), exist_ok=True)
        with open(token_file, "w") as f:
            f.write(state)
        print()
        print("Покажи этот план хозяину целиком и дождись его явного «да».")
        print(f"Выполнить: grab {e['ref']} {args.n} --confirm {plan['token']}   (код действует 30 минут)")
        return 0
    try:
        fresh = time.time() - os.path.getmtime(token_file) < CONFIRM_TTL and open(token_file).read().strip() == state
    except OSError:
        fresh = False
    if args.confirm != plan["token"] or not fresh:
        print("ОТКАЗ: код подтверждения не подходит (план изменился, код устарел или он от другой раздачи).")
        print("Ничего не добавлено. Запусти grab без --confirm и покажи хозяину новый план.")
        return 1
    return execute_grab(plan, token_file)


def qb_find(ids):
    """Раздача в qBittorrent по любому из её идентификаторов (SHA-1 или усечённый SHA-256)."""
    ids = {x.lower() for x in ids}
    for t in qb("torrents/info") or []:
        if t["hash"].lower() in ids or (t.get("infohash_v1") or "").lower() in ids:
            return t
    return None


def qb_has(ids, wait):
    deadline = time.time() + wait
    while True:
        got = qb_find(ids)
        if got or time.time() > deadline:
            return got
        time.sleep(4)


def restore_old(plan, old_backup):
    """Новая раздача не добавилась после удаления старой: вернуть старую из сохранённого торрент-файла."""
    up = plan["update"]
    if not up or not old_backup:
        return
    r = subprocess.run(["docker", "exec", QBIT_CONTAINER, "curl", "-sS", "-f", "-m", "60", "-X", "POST",
                        "-F", f"torrents=@{old_backup}", "-F", f"category={plan['category']}", "-F", f"savepath={plan['savepath']}",
                        "-F", "autoTMM=false", "-F", "useDownloadPath=false", "http://127.0.0.1:8080/api/v2/torrents/add"],
                       capture_output=True, text=True, timeout=90)
    back = qb_has({up["old"]["hash"]}, 20) if r.returncode == 0 else None
    if back:
        print(f"Старая раздача {up['old']['hash'][:8]} возвращена в qBittorrent (она перепроверит файлы). Файлы не пострадали.")
    else:
        print(f"ВНИМАНИЕ: старую раздачу {up['old']['hash'][:8]} вернуть не удалось. Файлы на диске и в библиотеке целы, "
              f"но раздача больше не раздаётся; её торрент-файл сохранён в контейнере qbittorrent: {old_backup}")


def execute_grab(plan, token_file):
    e, c, meta = plan["entry"], plan["cand"], plan["meta"]
    app, url = arr_app(e["kind"])
    try:
        os.remove(token_file)
    except OSError:
        pass
    log_action(f"START grab {e['ref']} #{c['n']} {meta['hash'][:8]} «{c['title'][:80]}» via_arr={plan['via_arr']}")
    t = None
    how = ""
    if plan["via_arr"]:
        try:
            http("POST", f"{url}/api/v3/release", arr_key(app), {"guid": c["guid"], "indexerId": c["indexerId"]}, timeout=180)
            t = qb_has(meta["ids"], 40)
            how = f"через {app.capitalize()}"
        except Exception as ex:  # noqa: BLE001
            print(f"({app.capitalize()} не смог взять раздачу сам: {ex} — добавляю напрямую)")
    up = plan["update"]
    old_backup = None
    if up:
        old_h = up["old"]["hash"]
        old_backup = f"/tmp/mc-old-{old_h}.torrent"
        try:
            # копия старого торрент-файла — чтобы вернуть раздачу, если новая не добавится
            ex = subprocess.run(["docker", "exec", QBIT_CONTAINER, "curl", "-sS", "-f", "-m", "30", "-o", old_backup,
                                 f"http://127.0.0.1:8080/api/v2/torrents/export?hash={old_h}"], capture_output=True, text=True, timeout=60)
            if ex.returncode != 0:
                raise Fail(f"не сохранил старый торрент-файл: {ex.stderr.strip()}")
            qb("torrents/delete", post=f"hashes={old_h}&deleteFiles=false")
            for _ in range(10):
                if not (qb(f"torrents/info?hashes={old_h}") or []):
                    break
                time.sleep(2)
            else:
                raise Fail("qBittorrent не убрал старую раздачу")
        except Exception as ex:  # noqa: BLE001
            log_action(f"FAIL grab {e['ref']} {meta['hash'][:8]} update: {ex}")
            print(f"ОШИБКА: не удалось подготовить замену раздачи ({ex}). Ничего не изменено.")
            print(HANDOFF)
            return 1
    if t is None:
        try:
            common = ["-F", f"category={plan['category']}", "-F", f"savepath={plan['savepath']}", "-F", "autoTMM=false"]
            if up:
                common += ["-F", "useDownloadPath=false"]   # иначе qBittorrent унесёт папку со старыми файлами в incomplete
            if plan["kind"] == "torrent":
                tmp_dir = os.path.join(STATE_DIR, "tmp")
                os.makedirs(tmp_dir, exist_ok=True)
                local = os.path.join(tmp_dir, meta["hash"] + ".torrent")
                with open(local, "wb") as f:
                    f.write(plan["payload"])
                inside = f"/tmp/mc-{meta['hash']}.torrent"
                try:
                    cp = subprocess.run(["docker", "cp", local, f"{QBIT_CONTAINER}:{inside}"], capture_output=True, text=True, timeout=60)
                    if cp.returncode != 0:
                        raise Fail(f"docker cp: {cp.stderr.strip()}")
                    r = subprocess.run(["docker", "exec", QBIT_CONTAINER, "curl", "-sS", "-f", "-m", "60", "-X", "POST",
                                        "-F", f"torrents=@{inside}", *common, "http://127.0.0.1:8080/api/v2/torrents/add"],
                                       capture_output=True, text=True, timeout=90)
                finally:
                    subprocess.run(["docker", "exec", QBIT_CONTAINER, "rm", "-f", inside], capture_output=True, timeout=30)
                    try:
                        os.remove(local)
                    except OSError:
                        pass
            else:
                r = subprocess.run(["docker", "exec", QBIT_CONTAINER, "curl", "-sS", "-f", "-m", "60", "-X", "POST",
                                    "--form-string", f"urls={plan['payload']}", *common, "http://127.0.0.1:8080/api/v2/torrents/add"],
                                   capture_output=True, text=True, timeout=90)
            if r.returncode != 0:
                raise Fail(f"qBittorrent отказал: {r.stderr.strip() or r.stdout.strip()}")
            t = qb_has(meta["ids"], 30)
            how = f"напрямую в qBittorrent, категория {plan['category']}"
        except Exception as ex:  # noqa: BLE001
            log_action(f"FAIL grab {e['ref']} {meta['hash'][:8]}: {ex}")
            print(f"ОШИБКА: раздачу добавить не удалось ({ex}). Ничего не качается.")
            restore_old(plan, old_backup)
            print(HANDOFF)
            return 1
    if t is None:
        log_action(f"FAIL grab {e['ref']} {meta['hash'][:8]}: not in qbit after add")
        print("ОШИБКА: qBittorrent принял команду, но раздача в списке не появилась.")
        restore_old(plan, old_backup)
        print(HANDOFF)
        return 1
    if old_backup:
        subprocess.run(["docker", "exec", QBIT_CONTAINER, "rm", "-f", old_backup], capture_output=True, timeout=30)
    log_action(f"DONE grab {e['ref']} {meta['hash'][:8]} {how}")
    if up:
        print(f"ГОТОВО: раздача {up['old']['hash'][:8]} заменена новым составом {t['hash'][:8]} на месте.")
        print(f"   qBittorrent сейчас перепроверит старые файлы ({up['reuse']} шт.) и докачает новые ({gb(up['added_bytes'])}).")
        print(f"   После закачки новые серии раскладываются так: stuck → import {t['hash'][:8]} …")
        print("Следить за закачкой: команда downloads.")
        return 0
    print(f"ГОТОВО: раздача добавлена {how}.")
    print(f"   {t['hash'][:8]}  {t['name']}  {gb(meta['size'])}  [{t['state']}]")
    print("Следить за закачкой: команда downloads. Если после 100% тайтл не появится в Jellyfin — команда stuck.")
    return 0


def cmd_downloads(_args):
    rows = []
    for t in sorted(qb("torrents/info") or [], key=lambda t: -t.get("added_on", 0)):
        if t.get("progress", 0) >= 1:
            continue
        eta = t.get("eta", 0)
        eta_s = "неизвестно" if eta <= 0 or eta >= 8640000 else (f"{eta // 3600} ч {eta % 3600 // 60} мин" if eta >= 3600 else f"{max(1, eta // 60)} мин")
        rows.append(f"{t['hash'][:8]}  {t['progress'] * 100:5.1f}%  {t.get('dlspeed', 0) / 2**20:5.1f} МБ/с  осталось {eta_s:<12} "
                    f"сидов {t.get('num_seeds', 0):<3} [{t['state']}]  {t['name']}  ({gb(t['size'])})")
    if not rows:
        print("Сейчас ничего не качается: все раздачи в qBittorrent скачаны полностью.")
        return 0
    print("\n".join(rows))
    print(f"\nКачается: {len(rows)}. Свободно на {MEDIA_HOST}: {gb(shutil.disk_usage(MEDIA_HOST).free)}.")
    return 0


# ---------- что нового: вышедшие серии, новые сезоны, покрытие на трекерах ----------
TZ_NAME = "Asia/Tbilisi"


def parse_utc(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def local_day(d):
    try:
        import zoneinfo
        d = d.astimezone(zoneinfo.ZoneInfo(TZ_NAME))
    except Exception:  # noqa: BLE001
        pass
    return d.strftime("%d.%m.%Y")


def ranges(nums):
    nums = sorted(set(nums))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}–{nums[j]}")
        i = j + 1
    return ", ".join(out)


def series_state(s, eps):
    """Что нового по сериалу. Старые сезоны, которых в библиотеке нет совсем, считаются ненужными."""
    now = dt.datetime.now(dt.timezone.utc)
    eps = [x for x in eps if x["seasonNumber"] > 0]
    for x in eps:
        x["_air"] = parse_utc(x.get("airDateUtc"))
    have = sorted({x["seasonNumber"] for x in eps if x["hasFile"]})
    top = max(have) if have else None
    missing = {}
    for x in eps:
        sn = x["seasonNumber"]
        if x["hasFile"] or not x["_air"] or x["_air"] > now:
            continue
        if sn in have or (top is not None and sn > top) or (top is None and s.get("monitored")):
            missing.setdefault(sn, []).append(x)
    backlog = {}   # давно вышедшие сезоны новее скачанных, которые никто не отслеживает: это осознанный пропуск, не новость
    for sn in list(missing):
        xs = missing[sn]
        if sn not in have and not any(x.get("monitored") for x in xs) and (now - max(x["_air"] for x in xs)).days > 365:
            backlog[sn] = missing.pop(sn)
    future = sorted((x for x in eps if x["_air"] and x["_air"] > now), key=lambda x: x["_air"])
    aired_seasons = {x["seasonNumber"] for x in eps if x["_air"] and x["_air"] <= now}
    announced = []
    for sn in sorted({x["seasonNumber"] for x in eps} | {z["seasonNumber"] for z in s.get("seasons", []) if z["seasonNumber"] > 0}):
        if sn > (top or 0) and sn not in aired_seasons:
            first = next((x for x in future if x["seasonNumber"] == sn), None)
            announced.append((sn, first["_air"] if first else None))
    return {"have": have, "missing": missing, "backlog": backlog, "next": future[0] if future else None, "announced": announced,
            "aired": {sn: [x for x in eps if x["seasonNumber"] == sn and x["_air"] and x["_air"] <= now] for sn in aired_seasons}}


def state_lines(st):
    lines = []
    for sn, xs in sorted(st["missing"].items()):
        unmon = "" if any(x.get("monitored") for x in xs) else " (не отслеживается — Sonarr сам не скачает)"
        last = max(x["_air"] for x in xs)
        word = "серия" if len(xs) == 1 else "серии"
        lines.append(f"вышло и не скачано: сезон {sn}, {word} {ranges(x['episodeNumber'] for x in xs)} "
                     f"(последняя вышла {local_day(last)}){unmon}")
    nx = st["next"]
    if nx:
        lines.append(f"следующая серия: S{nx['seasonNumber']:02d}E{nx['episodeNumber']:02d} — {local_day(nx['_air'])}")
    for sn, when in st["announced"]:
        if not (nx and nx["seasonNumber"] == sn):
            lines.append(f"объявлен сезон {sn}: " + (f"с {local_day(when)}" if when else "даты пока нет"))
    return lines


def title_episodes(title):
    """Диапазон серий, заявленный в названии раздачи: (с, по) или None."""
    for rx, kind in ((r"(?i)S\d{1,2}E(\d{1,3})\s*[-–—]\s*E?(\d{1,3})(?!\d)", "ab"),
                     (r"(?i)(?<!\d)(\d{1,3})\s*[-–—]\s*(\d{1,3})\s*(?:из|of)\s*(?:\d+|X+|\?+)", "ab"),
                     (r"(?i)(?<![a-z])E(\d{1,3})\s*(?:of|из)\s*\d+", "1a"),
                     (r"(?i)(?<![\d-])(\d{1,3})\s*(?:из|of)\s*(?:\d+|X+|\?+)", "1a"),
                     (r"\((\d{1,3})\s*[—–-]\s*(\d{1,3})\)", "ab"),
                     (r"(?i)S\d{1,2}E(\d{1,3})(?!\d)", "aa")):
        m = re.search(rx, title)
        if m:
            a = int(m.group(1))
            b = int(m.group(2)) if kind == "ab" else a
            return (1, a) if kind == "1a" else (a, b)
    return None


def cmd_news(args):
    if not args.ref:
        return news_all()
    e = find_entry(args.ref)
    if e["kind"] == "movie":
        m = http("GET", f"{RADARR_URL}/api/v3/movie/{e['id']}", arr_key("radarr")) or {}
        print(f"{e['ref']}  {e['title']} ({e['year']})")
        print("   в библиотеке: " + library_now(e)[0])
        for label, k in (("в кино с", "inCinemas"), ("цифровой релиз", "digitalRelease"), ("диск", "physicalRelease")):
            d = parse_utc(m.get(k))
            if d:
                print(f"   {label}: {local_day(d)}")
        print(f"   статус: {m.get('status')}; Radarr считает доступным к закачке: {'да' if m.get('isAvailable') else 'нет'}")
        print(f"Искать раздачи: search {e['ref']}")
        return 0
    key = arr_key("sonarr")
    s = http("GET", f"{SONARR_URL}/api/v3/series/{e['id']}", key)
    st = series_state(s, http("GET", f"{SONARR_URL}/api/v3/episode?seriesId={e['id']}", key) or [])
    names = search_names(e)
    print(f"{e['ref']}  {names[0]} ({e['year']})")
    print("   в библиотеке: " + library_now(e)[0])
    for l in state_lines(st) or ["новых вышедших серий нет, дат следующих серий нет"]:
        print(f"   {l}")
    for sn, xs in sorted(st["backlog"].items()):
        print(f"   старый сезон {sn} не скачан и не отслеживается ({len(xs)} серий) — проверить его можно с --season {sn}")
    st["missing"].update({sn: xs for sn, xs in st["backlog"].items() if sn == args.season})
    season = args.season if args.season is not None else (min(st["missing"]) if st["missing"] else None)
    if season is None:
        print("\nНа трекерах искать нечего: всё вышедшее уже в библиотеке.")
        return 0
    miss = sorted(x["episodeNumber"] for x in st["missing"].get(season, []))
    aired_n = len(st["aired"].get(season, []))
    air_year = min((x["_air"].year for x in st["aired"].get(season, [])), default=None)
    if not miss:
        print(f"\nВ сезоне {season} недостающих вышедших серий нет.")
        return 0
    print(f"\nИщу на трекерах раздачи с сериями {ranges(miss)} сезона {season} (до 2 минут)…", flush=True)
    names, queries, notes, cands = gather_candidates(e, season, args.query)
    for c in cands:
        cov = title_episodes(c["title"])
        years = [int(y) for y in re.findall(r"(?<!\d)(19\d\d|20\d\d)(?!\d)", c["title"])]
        if cov and (cov[1] > aired_n + 1 or (air_year and years and all(abs(y - air_year) > 1 for y in years))):
            cov = None            # «24 из 24» от другого сезона: серий больше, чем вышло, или не тот год
        c["cov"] = cov
        c["new"] = [m for m in miss if cov and cov[0] <= m <= cov[1]]
    cands.sort(key=lambda c: (not c["new"], RU_RANK[c["ru"]], c["seeders"] == 0, -c["seeders"]))
    cands = cands[:SEARCH_SHOW]
    for n, c in enumerate(cands, 1):
        c["n"] = n
    save_search(e, season, cands)
    for n in notes:
        print(f"Замечание: {n}")
    good = [c for c in cands if c["new"] and c["ru"] in ("да", "вер.") and c["seeders"] > 0]
    if good:
        print()
        print(" №  рус    сиды    размер  серии   трекер          название")
        for c in good:
            t = c["title"] if len(c["title"]) <= 140 else c["title"][:137] + "…"
            cov = f"{c['cov'][0]}–{c['cov'][1]}"
            print(f"{c['n']:>2}  {c['ru']:<5} {c['seeders']:>5}  {gb(c['size']):>8}  {cov:<6}  {c['indexer'][:14]:<14}  {t}")
        print()
        print(f"Есть на трекерах: серии {ranges(m for c in good for m in c['new'])} сезона {season} с русской озвучкой.")
        print(f"План закачки: grab {e['ref']} <№>   (номера действуют 1 час). Если такая раздача уже скачана в старом составе —")
        print("grab сам предложит обновить её на месте и докачать только новые серии.")
        return 0
    ru_known = [c for c in cands if c.get("cov") and c["ru"] in ("да", "вер.")]
    foreign = [c for c in cands if c["new"] and c["ru"] not in ("да", "вер.")]
    print()
    print(f"Русской раздачи с сериями {ranges(miss)} сезона {season} на трекерах пока нет.")
    if ru_known:
        best = max(c["cov"][1] for c in ru_known)
        print(f"Лучшее, что есть с русской озвучкой: серии по {best}-ю.")
    if foreign:
        print(f"Без русской озвучки эти серии есть в {len(foreign)} раздач(ах) (смотри search {e['ref']} --season {season}).")
    unknown = [c for c in cands if not c.get("cov") and c["ru"] in ("да", "вер.")]
    if unknown:
        print(f"Ещё {len(unknown)} русских раздач(и) не указывают серии в названии — их видно в search {e['ref']} --season {season}.")
    return 0


def news_all():
    key = arr_key("sonarr")
    series = http("GET", f"{SONARR_URL}/api/v3/series", key) or []
    jf = jellyfin_view() or {}
    with concurrent.futures.ThreadPoolExecutor(6) as ex:
        all_eps = list(ex.map(lambda s: http("GET", f"{SONARR_URL}/api/v3/episode?seriesId={s['id']}", key) or [], series))
    out_now, out_soon, out_tba, quiet, old = [], [], [], [], []
    for s, eps in zip(series, all_eps):
        st = series_state(s, eps)
        name = (jf.get(c2h(s.get("path") or "")) or {}).get("name") or s["title"]
        head = f"series:{s['id']:<3} {name}"
        lines = state_lines(st)
        for sn, xs in sorted(st["backlog"].items()):
            old.append(f"{name} — сезон {sn} ({len(xs)} серий)")
        if st["missing"]:
            out_now.append((head, lines))
        elif st["next"] or any(w for _sn, w in st["announced"]):
            out_soon.append((min([x for x in [st["next"]["_air"] if st["next"] else None] + [w for _sn, w in st["announced"]] if x]), head, lines))
        elif st["announced"]:
            out_tba.append((head, lines))
        else:
            quiet.append(name)
    if out_now:
        print("ВЫШЛО, НО НЕ СКАЧАНО")
        for head, lines in out_now:
            print(f"  {head}")
            for l in lines:
                print(f"      {l}")
        print()
    if out_soon:
        print("СКОРО")
        for _when, head, lines in sorted(out_soon, key=lambda x: x[0]):
            print(f"  {head}")
            for l in lines:
                print(f"      {l}")
        print()
    if out_tba:
        print("ОБЪЯВЛЕНО, ДАТЫ НЕТ")
        for head, lines in out_tba:
            print(f"  {head} — " + "; ".join(lines))
        print()
    movies = [m for m in http("GET", f"{RADARR_URL}/api/v3/movie", arr_key("radarr")) or [] if not m.get("hasFile")]
    if movies:
        print("ФИЛЬМЫ БЕЗ ФАЙЛА")
        for m in movies:
            dates = []
            for label, k in (("кино", "inCinemas"), ("цифра", "digitalRelease"), ("диск", "physicalRelease")):
                d = parse_utc(m.get(k))
                if d:
                    dates.append(f"{label} {local_day(d)}")
            avail = "можно искать" if m.get("isAvailable") else "ещё не вышел в цифре"
            print(f"  movie:{m['id']:<4} {m.get('title')} ({m.get('year')}) — {avail}" + (f"; {', '.join(dates)}" if dates else "; дат нет"))
        print()
    if old:
        print("Старые сезоны, которых нет в библиотеке (не отслеживаются, это не новости): " + "; ".join(old))
    if quiet:
        print(f"Без новостей ({len(quiet)}): " + ", ".join(sorted(quiet)))
    if not (out_now or out_soon or out_tba or movies):
        print("Новостей нет: всё вышедшее скачано, новых сезонов не объявлено.")
    if out_now:
        print("\nПроверить, есть ли эти серии на трекерах с русской озвучкой: news series:<номер>")
    return 0


# ---------- диагностика: всё ли работает и почему тайтл не качается ----------
STACK = ("jellyfin", "sonarr", "radarr", "prowlarr", "bazarr", "qbittorrent", "seerr", "flaresolverr",
         "searcharr", "janitorr", "homepage")
DEAD_HOURS = 3            # столько часов без сидов и без движения — раздача считается мёртвой
LOG_NOISE = re.compile(r"(?i)(CheckHealth|ApplicationCheckUpdate|ApplicationUpdate|ServerSideNotification|\[52[0-9]:52[0-9]\]|services\.(sonarr|radarr)\.|servarr\.com)")
DISK_ERR = "I/O error|medium error|reset (high|super)-speed USB|USB disconnect|EXT4-fs error|Buffer I/O"


def doctor_all():
    ok, notes, problems = [], [], []
    now = dt.datetime.now(dt.timezone.utc)

    # диск
    mounted = os.path.ismount(MEDIA_HOST)
    if not mounted:
        problems.append((f"диск {MEDIA_HOST} НЕ смонтирован — библиотека недоступна, Jellyfin покажет пустоту или ошибку",
                         "ничего не запускай (ни закачки, ни импорт, ни удаление). Это задача для Claude."))
    else:
        opts = ""
        try:
            for line in open("/proc/mounts"):
                f = line.split()
                if f[1] == MEDIA_HOST:
                    opts = f[3]
        except OSError:
            pass
        du = shutil.disk_usage(MEDIA_HOST)
        pct = 100 * du.used / du.total
        text = f"диск {MEDIA_HOST}: свободно {gb(du.free)} из {gb(du.total)} (занято {pct:.0f}%)"
        if "ro" in opts.split(","):
            problems.append((f"диск {MEDIA_HOST} смонтирован только для чтения (обычно после ошибок диска)", "Это задача для Claude."))
        elif pct >= 92 or du.free < MIN_FREE_AFTER:
            problems.append((text + " — места почти нет, закачки будут останавливаться",
                             "предложи хозяину удалить досмотренное (скилл media-delete)."))
        elif pct >= 85:
            notes.append(text + " — место заканчивается")
        else:
            ok.append(text)
    try:
        j = subprocess.run(["journalctl", "-k", "--since", "-24h", "--no-pager"], capture_output=True, text=True, timeout=30).stdout
        bad = [l for l in j.splitlines() if re.search(DISK_ERR, l)]
        if bad:
            notes.append(f"в журнале ядра за сутки {len(bad)} записей об ошибках диска/USB (последняя: {bad[-1][:110]}) — покажи хозяину, это для Claude")
        else:
            ok.append("ошибок диска и USB в журнале ядра за сутки нет")
    except (OSError, subprocess.TimeoutExpired):
        pass

    # контейнеры
    try:
        out = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}|{{.State}}|{{.Status}}"],
                             capture_output=True, text=True, timeout=30).stdout
        seen = {l.split("|")[0]: l.split("|")[1:] for l in out.splitlines() if "|" in l}
        down, fresh = [], []
        for name in STACK:
            st = seen.get(name)
            if not st:
                down.append(f"{name} (контейнера нет)")
            elif st[0] != "running" or "unhealthy" in st[1]:
                down.append(f"{name} ({st[1]})")
            elif re.search(r"Up (\d+ seconds|About a minute|[1-9] minutes?)\b", st[1]) or "starting" in st[1]:
                fresh.append(name)
        if down:
            problems.append(("не работают контейнеры: " + ", ".join(down),
                             "если сейчас около 03:00 — это ночной бэкап, стек вернётся через минуту; иначе это задача для Claude."))
        else:
            ok.append(f"контейнеры медиастека: {len(STACK)} из {len(STACK)} работают")
        if fresh:
            notes.append("недавно перезапущены (меньше 10 минут назад): " + ", ".join(fresh) + " — сервисы могут ещё прогреваться")
    except (OSError, subprocess.TimeoutExpired) as ex:
        problems.append((f"не удалось спросить docker ({ex})", "Это задача для Claude."))

    # сервисы и их собственные проверки
    alive = []
    for app, url, ver in (("sonarr", SONARR_URL, "v3"), ("radarr", RADARR_URL, "v3"), ("prowlarr", PROWLARR_URL, "v1")):
        try:
            key = arr_key(app)
            for h in http("GET", f"{url}/api/{ver}/health", key, timeout=20) or []:
                if h.get("source") == "UpdateCheck":
                    continue
                msg = f"{app.capitalize()} сообщает: {h.get('message')}"
                (problems if h.get("type") == "error" else notes).append((msg, "Это задача для Claude.") if h.get("type") == "error" else msg)
            alive.append(app.capitalize())
        except Exception as ex:  # noqa: BLE001
            problems.append((f"{app.capitalize()} не отвечает ({ex})", "Это задача для Claude."))
    for name, url in (("Jellyfin", f"{JELLYFIN_URL}/System/Info/Public"), ("Seerr", f"{SEERR_URL}/api/v1/status/appdata"),
                      ("FlareSolverr", FLARE_URL.replace("/v1", "/health"))):
        try:
            http("GET", url, {}, timeout=15)
            alive.append(name)
        except Exception as ex:  # noqa: BLE001
            problems.append((f"{name} не отвечает ({ex})", "Это задача для Claude."))
    if alive:
        ok.append("отвечают: " + ", ".join(alive))

    # трекеры
    try:
        pk = arr_key("prowlarr")
        idx = {i["id"]: i for i in http("GET", f"{PROWLARR_URL}/api/v1/indexer", pk, timeout=20) or []}
        blocked = []
        for s_ in http("GET", f"{PROWLARR_URL}/api/v1/indexerstatus", pk, timeout=20) or []:
            till = parse_utc(s_.get("disabledTill"))
            if till and till > now:
                blocked.append(f"{(idx.get(s_.get('indexerId')) or {}).get('name', s_.get('indexerId'))} (до {local_time(till)})")
        off = [i["name"] for i in idx.values() if not i.get("enable")]
        if blocked:
            notes.append("трекеры временно отключены из-за ошибок: " + ", ".join(blocked) +
                         " — поиск идёт без них; обычно проходит само, если держится сутки — для Claude")
        else:
            ok.append(f"трекеры: включено {len(idx) - len(off)}, отключённых из-за ошибок нет")
        if off:
            notes.append("трекеры выключены вручную: " + ", ".join(off))
    except Exception as ex:  # noqa: BLE001
        notes.append(f"состояние трекеров узнать не удалось ({ex})")

    # qBittorrent
    try:
        tr = qb("transfer/info") or {}
        torrents = qb("torrents/info") or []
        if tr.get("connection_status") == "disconnected":
            problems.append(("qBittorrent не в сети (connection_status=disconnected) — ничего не качается и не раздаётся",
                             "Это задача для Claude."))
        inc = [t for t in torrents if t.get("progress", 0) < 1]
        ok.append(f"qBittorrent: в сети, раздач {len(torrents)}, из них качается {len(inc)}"
                  + (f" ({tr.get('dl_info_speed', 0) / 2**20:.1f} МБ/с)" if inc else ""))
        for t in torrents:
            name = f"{t['hash'][:8]} «{t['name'][:60]}»"
            if t["state"] in ("error", "missingFiles"):
                problems.append((f"раздача {name} в состоянии {t['state']}",
                                 "файлы раздачи пропали или диск отдал ошибку. Это задача для Claude."))
            elif t.get("progress", 0) < 1 and t["state"] in ("stoppedDL", "pausedDL"):
                notes.append(f"раздача {name} остановлена недокачанной ({t['progress'] * 100:.0f}%)")
            elif t.get("progress", 0) < 1 and t["state"] in ("stalledDL", "metaDL"):
                idle_h = (time.time() - max(t.get("last_activity") or 0, t.get("added_on") or 0)) / 3600
                if t.get("num_seeds", 0) == 0 and idle_h >= DEAD_HOURS:
                    problems.append((f"раздача {name} не качается: {t['progress'] * 100:.0f}%, сидов нет уже {idle_h:.0f} ч",
                                     "скорее всего раздача мёртвая — предложи хозяину выбрать другую (скилл media-find)."))
            elif "checking" in t["state"].lower():
                notes.append(f"раздача {name} перепроверяется — это нормально, трогать не нужно")
    except Exception as ex:  # noqa: BLE001
        problems.append((f"qBittorrent не отвечает ({ex})", "Это задача для Claude."))

    # очереди импорта
    try:
        stuck = cosmetic = 0
        by_hash = {t["hash"].lower(): t for t in (qb("torrents/info") or [])}
        for kind in ("series", "movie"):
            for h, recs in queue_by_hash(kind).items():
                if not any(r.get("trackedDownloadState") in STUCK_STATES or
                           (r.get("status") == "completed" and r.get("trackedDownloadStatus") in ("warning", "error")) for r in recs):
                    continue
                vids = video_files(torrent_files(by_hash[h])) if h in by_hash else []
                if vids and all(st.st_nlink > 1 for _p, st in vids):
                    cosmetic += 1        # всё уже импортировано вручную, запись в очереди ничего не значит
                else:
                    stuck += 1
        if stuck:
            notes.append(f"в очередях Sonarr/Radarr {stuck} раздач(и) скачаны, но не разложены в библиотеку — подробности: команда stuck")
        else:
            ok.append("очереди импорта: застрявших нет" + (f" ({cosmetic} запись — уже импортировано вручную, это не проблема)" if cosmetic else ""))
    except Exception:  # noqa: BLE001
        pass

    # ошибки в журналах *arr
    for app, url in (("sonarr", SONARR_URL), ("radarr", RADARR_URL)):
        try:
            page = http("GET", f"{url}/api/v3/log?page=1&pageSize=50&sortKey=time&sortDirection=descending&level=error",
                        arr_key(app), timeout=20) or {}
            recent = [r for r in page.get("records", []) if (parse_utc(r.get("time")) or now) > now - dt.timedelta(hours=24)
                      and not LOG_NOISE.search(f"{r.get('logger')} {r.get('message')}")]
            if recent:
                notes.append(f"{app.capitalize()}: {len(recent)} ошибок в журнале за сутки, последняя: {recent[0].get('message', '')[:140]}")
        except Exception:  # noqa: BLE001
            pass

    print(f"ПРОВЕРКА МЕДИАСЕРВЕРА  ({local_day(now)} {local_time(now)})\n")
    for p, todo in problems:
        print(f"ПРОБЛЕМА   {p}\n           → {todo}")
    for n in notes:
        print(f"ЗАМЕЧАНИЕ  {n}")
    for o in ok:
        print(f"ОК         {o}")
    print()
    if problems:
        print(f"Итог: проблем — {len(problems)}, замечаний — {len(notes)}. Сам ничего не перезапускай и не чини.")
    elif notes:
        print(f"Итог: серьёзных проблем нет, замечаний — {len(notes)}.")
    else:
        print("Итог: всё работает.")
    print("Почему не качается конкретный тайтл: doctor movie:<номер> или doctor series:<номер>")
    return 0


def local_time(d):
    try:
        import zoneinfo
        d = d.astimezone(zoneinfo.ZoneInfo(TZ_NAME))
    except Exception:  # noqa: BLE001
        pass
    return d.strftime("%H:%M")


def queue_lines(kind, e):
    """(строки про очередь, есть ли застрявшее, есть ли качающееся) для тайтла."""
    idf = "seriesId" if kind == "series" else "movieId"
    torrents = {t["hash"].lower(): t for t in (qb("torrents/info") or [])}
    lines, stuck, active = [], False, False
    for h, recs in queue_by_hash(kind).items():
        mine = [r for r in recs if r.get(idf) == e["id"]]
        if not mine:
            continue
        t = torrents.get(h)
        bad = [r for r in mine if r.get("trackedDownloadState") in STUCK_STATES
               or (r.get("status") == "completed" and r.get("trackedDownloadStatus") in ("warning", "error"))]
        if bad:
            stuck = True
            lines.append(f"{h[:8]} «{mine[0].get('title', '')[:70]}» — скачано, но не разложено: {'; '.join(queue_reasons(bad)[:2])}")
        elif t:
            active = True
            lines.append(f"{h[:8]} «{t['name'][:70]}» — качается: {t.get('progress', 0) * 100:.0f}%, "
                         f"{t.get('dlspeed', 0) / 2**20:.1f} МБ/с, сидов {t.get('num_seeds', 0)} [{t['state']}]")
        else:
            lines.append(f"{h[:8]} «{mine[0].get('title', '')[:70]}» — в очереди, но раздачи в qBittorrent нет")
    return lines, stuck, active


def history_lines(kind, e, limit=5):
    app, url = arr_app(kind)
    idf = "movieId" if kind == "movie" else "seriesId"
    names = {"grabbed": "взята раздача", "downloadFolderImported": "импортировано", "downloadFailed": "закачка не удалась",
             "movieFileDeleted": "файл удалён", "episodeFileDeleted": "файл удалён", "downloadIgnored": "закачка пропущена",
             "movieFileRenamed": "файл переименован", "episodeFileRenamed": "файл переименован"}
    try:
        hist = http("GET", f"{url}/api/v3/history/{kind}?{idf}={e['id']}", arr_key(app)) or []
    except Exception:  # noqa: BLE001
        return [], []
    hist.sort(key=lambda r: r.get("date") or "", reverse=True)
    seen, out = set(), []
    for r in hist:
        k = (r.get("eventType"), r.get("sourceTitle"))
        if k in seen:
            continue
        seen.add(k)
        d = parse_utc(r.get("date"))
        out.append(f"{local_day(d) if d else '?'} — {names.get(r.get('eventType'), r.get('eventType'))}: {(r.get('sourceTitle') or '')[:80]}")
        if len(out) >= limit:
            break
    return out, hist


def profile_name(app, url, pid):
    try:
        return next((p["name"] for p in http("GET", f"{url}/api/v3/qualityprofile", arr_key(app)) or [] if p["id"] == pid), str(pid))
    except Exception:  # noqa: BLE001
        return str(pid)


def doctor_title(ref):
    e = find_entry(ref)
    kind = e["kind"]
    app, url = arr_app(kind)
    key = arr_key(app)
    name = search_names(e)[0]
    print(f"{e['ref']}  {name} ({e['year']})")
    qlines, stuck, active = queue_lines(kind, e)
    hlines, hist = history_lines(kind, e)
    verdict = []
    if kind == "movie":
        m = http("GET", f"{url}/api/v3/movie/{e['id']}", key) or {}
        now_text, langs = library_now(e)
        print(f"   отслеживается: {'да' if m.get('monitored') else 'НЕТ'}; профиль качества: {profile_name(app, url, m.get('qualityProfileId'))}")
        print(f"   в библиотеке: {now_text}")
        dates = [f"{lab} {local_day(parse_utc(m[k]))}" for lab, k in (("в кино с", "inCinemas"), ("цифровой релиз", "digitalRelease"),
                                                                      ("диск", "physicalRelease")) if parse_utc(m.get(k))]
        print(f"   выход: {', '.join(dates) or 'дат нет'}; Radarr считает доступным к закачке: {'да' if m.get('isAvailable') else 'НЕТ'}")
        if m.get("hasFile"):
            if langs and "Russian" not in langs and langs != {"Unknown"}:
                verdict.append(f"фильм скачан, но без русской дорожки. Поискать русскую версию: search {e['ref']}")
            else:
                verdict.append("фильм скачан и лежит в библиотеке. Если его не видно в Jellyfin — это задача для Claude.")
        elif stuck:
            verdict.append("фильм скачан, но не разложен в библиотеку → команда stuck, затем import (скилл media-import).")
        elif active:
            verdict.append("фильм сейчас качается → следить: команда downloads.")
        elif not m.get("monitored"):
            verdict.append(f"Radarr за фильмом не следит и сам его не скачает. Найти раздачу вручную: search {e['ref']}")
        elif not m.get("isAvailable"):
            verdict.append("фильм ещё не вышел в цифре, поэтому Radarr его не ищет — это нормально. "
                           f"Если раздачи уже могли появиться, проверь вручную: search {e['ref']}")
        elif any(r.get("eventType") == "downloadFailed" for r in hist[:3]):
            verdict.append(f"последняя закачка не удалась. Выбрать другую раздачу: search {e['ref']}")
        else:
            verdict.append("Radarr следит за фильмом, но подходящей раздачи сам не нашёл или не взял. "
                           f"Что есть на трекерах и за что Radarr их отклоняет: search {e['ref']}")
    else:
        s = http("GET", f"{url}/api/v3/series/{e['id']}", key) or {}
        st = series_state(s, http("GET", f"{url}/api/v3/episode?seriesId={e['id']}", key) or [])
        prof = profile_name(app, url, s.get("qualityProfileId"))
        seasons = ", ".join(f"{z['seasonNumber']}{'' if z.get('monitored') else ' (не отсл.)'}" for z in s.get("seasons", []) if z["seasonNumber"] > 0)
        print(f"   отслеживается: {'да' if s.get('monitored') else 'НЕТ'}; сезоны: {seasons}; профиль качества: {prof}; тип: {s.get('seriesType')}")
        print(f"   в библиотеке: {library_now(e)[0]}")
        for l in state_lines(st) or ["всё вышедшее скачано, дат следующих серий нет"]:
            print(f"   {l}")
        for sn, xs in sorted(st["backlog"].items()):
            print(f"   старый сезон {sn} не скачан и не отслеживается ({len(xs)} серий)")
        if stuck:
            verdict.append("часть серий скачана, но не разложена в библиотеку → команда stuck, затем import (скилл media-import).")
        if active:
            verdict.append("серии сейчас качаются → следить: команда downloads.")
        if not st["missing"]:
            if not stuck and not active:
                verdict.append("всё вышедшее уже в библиотеке — качать нечего." +
                               (" Новые серии ещё не вышли." if st["next"] or st["announced"] else ""))
        elif not stuck and not active:
            sn = min(st["missing"])
            xs = st["missing"][sn]
            if not s.get("monitored") or not any(x.get("monitored") for x in xs):
                verdict.append(f"вышедшие серии сезона {sn} не отслеживаются — Sonarr сам их не скачает. "
                               f"Проверить трекеры и скачать вручную: news {e['ref']}")
            elif "RUS-only" in prof:
                verdict.append(f"профиль «{prof}» берёт только раздачи с русской озвучкой, а она появляется на трекерах позже эфира; "
                               f"кроме того, русские паки Sonarr часто не распознаёт сам. Проверить трекеры: news {e['ref']}")
            else:
                verdict.append("Sonarr следит за сериями, но подходящей раздачи сам не нашёл или не взял. "
                               f"Что есть на трекерах: news {e['ref']}  (или search {e['ref']} --season {sn})")
    print("   очередь: " + ("пусто" if not qlines else ""))
    for l in qlines:
        print(f"      {l}")
    print("   последние события: " + ("нет" if not hlines else ""))
    for l in hlines:
        print(f"      {l}")
    print()
    for v in verdict:
        print(f"ВЫВОД: {v}")
    return 0


def cmd_doctor(args):
    return doctor_title(args.ref) if args.ref else doctor_all()


# ---------- добавление нового тайтла (заявка в Seerr) ----------
ANIME_KEYWORD = 210024        # по этому ключевому слову TMDB Seerr отправляет сериал в аниме-папку и аниме-профиль
LOOKUP_TTL = 60 * 60


def seerr(method, path, body=None, timeout=60):
    return http(method, f"{SEERR_URL}/api/v1/{path}", {"X-Api-Key": seerr_settings()["main"]["apiKey"]}, body, timeout)


def on_server(kind, tmdb, tvdb=0):
    for e in catalog():
        if e["kind"] == kind and ((tmdb and e["tmdb"] == tmdb) or (tvdb and e["tvdb"] == tvdb)):
            return e
    return None


def cmd_lookup(args):
    query = " ".join(args.query).strip()
    if not query:
        raise Fail("после lookup нужно название, например: lookup дюна")
    try:   # Seerr отвергает «+» вместо пробела — кодируем через %20
        res = seerr("GET", "search?" + urllib.parse.urlencode({"query": query, "page": 1, "language": "ru"},
                                                               quote_via=urllib.parse.quote), timeout=60) or {}
    except urllib.error.HTTPError as ex:
        raise Fail(f"Seerr не принял запрос «{query}» (HTTP {ex.code}). Попробуй название короче или в оригинале.")
    have = {(e["kind"], e["tmdb"]): e for e in catalog() if e["tmdb"]}
    items = []
    for x in res.get("results", []):
        if x.get("mediaType") not in ("movie", "tv"):
            continue
        kind = "movie" if x["mediaType"] == "movie" else "series"
        date = (x.get("releaseDate") or x.get("firstAirDate") or "")[:10]
        items.append({"n": len(items) + 1, "kind": kind, "tmdb": x["id"], "title": x.get("title") or x.get("name") or "?",
                      "orig": x.get("originalTitle") or x.get("originalName") or "", "date": date,
                      "overview": re.sub(r"\s+", " ", x.get("overview") or "")[:150], "lang": x.get("originalLanguage") or ""})
        if len(items) >= 10:
            break
    if not items:
        print(f"По запросу «{query}» ничего не найдено. Попробуй оригинальное (английское) название или уточни у хозяина.")
        return 0
    for it in items:
        e = have.get((it["kind"], it["tmdb"]))
        kind = "фильм " if it["kind"] == "movie" else "сериал"
        name = it["title"] + (f" / {it['orig']}" if it["orig"] and norm(it["orig"]) != norm(it["title"]) else "")
        mark = f"  — УЖЕ НА СЕРВЕРЕ: {e['ref']}" if e else ""
        print(f"{it['n']:>2}  {kind}  {name} ({it['date'][:4] or 'год неизвестен'}){mark}")
        if it["overview"]:
            print(f"            {it['overview']}…")
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, "lookup.json"), "w") as f:
        json.dump({"time": time.time(), "query": query, "items": items}, f, ensure_ascii=False)
    print()
    print("План добавления: add <№>   (номера действуют 1 час). Тайтлы с пометкой «УЖЕ НА СЕРВЕРЕ» добавлять не нужно.")
    return 0


def build_add(args):
    try:
        cache = json.load(open(os.path.join(STATE_DIR, "lookup.json")))
    except (OSError, ValueError):
        raise Fail("сначала найди тайтл: lookup <название>")
    if time.time() - cache["time"] > LOOKUP_TTL:
        raise Fail("результаты lookup устарели (старше часа). Повтори: lookup <название>")
    it = next((x for x in cache["items"] if x["n"] == args.n), None)
    if it is None:
        raise Fail(f"в последнем lookup нет строки №{args.n} (есть 1–{len(cache['items'])}).")
    st = seerr_settings()
    now = dt.datetime.now(dt.timezone.utc)
    plan = {"item": it, "free": shutil.disk_usage(MEDIA_HOST).free, "notes": []}
    if it["kind"] == "movie":
        if args.season or args.all:
            raise Fail("--season и --all нужны только для сериалов")
        d = seerr("GET", f"movie/{it['tmdb']}?language=ru")
        ex = on_server("movie", it["tmdb"])
        if ex:
            raise Fail(f"«{it['title']}» уже есть на сервере: {ex['ref']}. Почему не качается — doctor {ex['ref']}; искать раздачу — search {ex['ref']}.")
        cfg = next((r for r in st.get("radarr", []) if r.get("isDefault") and not r.get("is4k")), None)
        if not cfg:
            raise Fail("в Seerr не настроен Radarr по умолчанию. " + HANDOFF)
        out = []
        for c in (d.get("releases") or {}).get("results", []):
            for r in c.get("release_dates", []):
                when = parse_utc(r.get("release_date"))
                if when and r.get("type") in (4, 5) and when <= now:
                    out.append(when)
        plan.update({"body": {"mediaType": "movie", "mediaId": it["tmdb"], "is4k": False},
                     "where": cfg.get("activeDirectory"), "profile": cfg.get("activeProfileName"), "app": "Radarr",
                     "title": d.get("title") or it["title"], "date": (d.get("releaseDate") or it["date"])[:10],
                     "released": bool(out), "status": d.get("status")})
        if not out:
            plan["notes"].append("фильм ещё не вышел в цифре: Radarr добавит его и начнёт искать сам после цифрового релиза")
        return plan
    d = seerr("GET", f"tv/{it['tmdb']}?language=ru")
    tvdb = (d.get("externalIds") or {}).get("tvdbId") or 0
    ex = on_server("series", it["tmdb"], tvdb)
    if ex:
        raise Fail(f"«{it['title']}» уже есть на сервере: {ex['ref']}. Новые серии и сезоны — news {ex['ref']}; "
                   f"почему не качается — doctor {ex['ref']}.")
    cfg = next((r for r in st.get("sonarr", []) if r.get("isDefault") and not r.get("is4k")), None)
    if not cfg:
        raise Fail("в Seerr не настроен Sonarr по умолчанию. " + HANDOFF)
    announced = [s["seasonNumber"] for s in d.get("seasons", []) if s.get("seasonNumber", 0) > 0 and not s.get("episodeCount")]
    seasons = [s for s in d.get("seasons", []) if s.get("seasonNumber", 0) > 0 and s.get("episodeCount")]
    listing = "; ".join(f"сезон {s['seasonNumber']}: {s.get('episodeCount', '?')} серий"
                        + (f", с {s['airDate'][:4]}" if s.get("airDate") else ", даты нет") for s in seasons)
    if not seasons:
        raise Fail(f"у «{it['title']}» в базе нет ни одного сезона — добавлять нечего.")
    if args.all:
        want = [s["seasonNumber"] for s in seasons]
    elif args.season:
        want = parse_seasons(args.season)
        bad = [n for n in want if n not in {s["seasonNumber"] for s in seasons}]
        if bad:
            raise Fail(f"у сериала нет сезона {bad[0]}. Есть: {listing}.")
    elif len(seasons) == 1:
        want = [seasons[0]["seasonNumber"]]
    else:
        raise Fail(f"у сериала несколько сезонов: {listing}. Спроси хозяина, какие качать, и повтори: "
                   f"add {args.n} --season <номера через пробел>   или   add {args.n} --all")
    anime = any(k.get("id") == ANIME_KEYWORD for k in d.get("keywords") or [])
    use_anime = anime and cfg.get("activeAnimeDirectory")
    eps = sum(s.get("episodeCount") or 0 for s in seasons if s["seasonNumber"] in want)
    plan.update({"body": {"mediaType": "tv", "mediaId": it["tmdb"], "tvdbId": tvdb, "seasons": want, "is4k": False},
                 "where": cfg.get("activeAnimeDirectory") if use_anime else cfg.get("activeDirectory"),
                 "profile": cfg.get("activeAnimeProfileName") if use_anime else cfg.get("activeProfileName"),
                 "app": "Sonarr", "title": d.get("name") or it["title"], "date": (d.get("firstAirDate") or it["date"])[:10],
                 "anime": anime, "want": want, "eps": eps, "listing": listing, "status": d.get("status"), "tvdb": tvdb})
    if announced:
        plan["notes"].append(f"сезон {', '.join(map(str, announced))} только объявлен, серий в базе ещё нет — его добавить пока нельзя")
    if not tvdb:
        plan["notes"].append("у сериала нет номера TVDB — Sonarr может его не принять")
    if "RUS-only" in (plan["profile"] or ""):
        plan["notes"].append("профиль берёт только раздачи с русской озвучкой: если её ещё нет, сериал добавится, но качаться не начнёт")
    if eps > 60:
        plan["notes"].append(f"это {eps} серий — закачка может занять десятки гигабайт")
    return plan


def print_add_plan(plan):
    it = plan["item"]
    kind = "фильм" if it["kind"] == "movie" else ("аниме-сериал" if plan.get("anime") else "сериал")
    name = plan["title"] + (f" / {it['orig']}" if it["orig"] and norm(it["orig"]) != norm(plan["title"]) else "")
    print(f"Что:      {kind} «{name}» ({plan['date'][:4] or 'год неизвестен'})")
    if it["overview"]:
        print(f"          {it['overview']}…")
    if it["kind"] == "series":
        print(f"Сезоны:   в сериале — {plan['listing']}")
        print(f"Добавляю: сезон(ы) {', '.join(map(str, plan['want']))} — {plan['eps']} серий")
    else:
        when = parse_utc(plan["date"] + "T12:00:00Z") if plan["date"] else None
        print(f"Выход:    {local_day(when) if when else 'дата неизвестна'}; в цифре уже вышел: {'да' if plan['released'] else 'нет'}")
    print(f"Куда:     {plan['app']}, папка {c2h(plan['where'] or '?')}, профиль качества «{plan['profile']}»")
    print(f"Место:    сейчас свободно {gb(plan['free'])}")
    for n in plan["notes"]:
        print(f"Замечание: {n}")
    print()
    print(f"Как: заявка в Seerr от имени хозяина → {plan['app']} добавит тайтл и сразу начнёт искать раздачу сам.")
    print("     Что он найдёт и скачает, решает он; проверить через несколько минут — doctor <ссылка>.")


def cmd_add(args):
    plan = build_add(args)
    it = plan["item"]
    sig = json.dumps([it["kind"], it["tmdb"], plan["body"].get("seasons")], sort_keys=True)
    token = hashlib.sha256(sig.encode()).hexdigest()[:8]
    token_file = os.path.join(STATE_DIR, "tokens", token)
    state = f"add {it['kind']} {it['tmdb']}"
    cmdline = f"add {args.n}" + (f" --season {' '.join(map(str, plan['want']))}" if it["kind"] == "series" else "")
    if not args.confirm:
        print("ПЛАН ДОБАВЛЕНИЯ — пока ничего не добавлено.\n")
        print_add_plan(plan)
        os.makedirs(os.path.dirname(token_file), exist_ok=True)
        with open(token_file, "w") as f:
            f.write(state)
        print()
        print("Покажи этот план хозяину целиком и дождись его явного «да».")
        print(f"Выполнить: {cmdline} --confirm {token}   (код действует 30 минут)")
        return 0
    try:
        fresh = time.time() - os.path.getmtime(token_file) < CONFIRM_TTL and open(token_file).read().strip() == state
    except OSError:
        fresh = False
    if args.confirm != token or not fresh:
        print("ОТКАЗ: код подтверждения не подходит (план изменился, код устарел или он от другого тайтла).")
        print("Ничего не добавлено. Запусти add без --confirm и покажи хозяину новый план.")
        return 1
    try:
        os.remove(token_file)
    except OSError:
        pass
    log_action(f"START add {it['kind']} tmdb={it['tmdb']} «{plan['title']}» seasons={plan['body'].get('seasons')}")
    try:
        req = seerr("POST", "request", plan["body"], timeout=90) or {}
    except urllib.error.HTTPError as ex:
        detail = ""
        try:
            detail = json.loads(ex.read().decode()).get("message", "")
        except Exception:  # noqa: BLE001
            pass
        log_action(f"FAIL add tmdb={it['tmdb']}: HTTP {ex.code} {detail}")
        print(f"ОШИБКА: Seerr не принял заявку (HTTP {ex.code} {detail}). Ничего не добавлено.")
        print(HANDOFF)
        return 1
    kind = it["kind"]
    found = None
    for _ in range(12):          # Seerr передаёт заявку в Radarr/Sonarr не мгновенно
        time.sleep(5)
        found = on_server(kind, it["tmdb"], plan.get("tvdb", 0))
        if found:
            break
    log_action(f"DONE add {kind} tmdb={it['tmdb']} request={req.get('id')} ref={found['ref'] if found else None}")
    if not found:
        print(f"Заявка №{req.get('id')} в Seerr создана, но в {plan['app']} тайтл пока не появился.")
        print("Подожди минуту и проверь командой list. Если так и не появится — " + HANDOFF)
        return 2
    print(f"ГОТОВО: «{plan['title']}» добавлен — {found['ref']} ({plan['app']}, профиль «{plan['profile']}»).")
    if kind == "movie" and not plan.get("released"):
        print(f"Фильм ещё не вышел в цифре: Radarr начнёт искать его сам после релиза. Состояние: doctor {found['ref']}")
        return 0
    print(f"{plan['app']} сейчас сам ищет раздачу. Через несколько минут проверь: doctor {found['ref']}")
    print(f"Если сам не найдёт русскую — search {found['ref']}" + (" --season <N>" if kind == "series" else "") + ".")
    return 0


# ---------- звуковые дорожки: где есть русская, где нет ----------
LANG_RU = {"rus": "русская", "eng": "английская", "jpn": "японская", "ukr": "украинская", "chi": "китайская", "zho": "китайская",
           "fre": "французская", "fra": "французская", "ger": "немецкая", "deu": "немецкая", "spa": "испанская",
           "ita": "итальянская", "kor": "корейская", "und": "без пометки языка", "": "без пометки языка"}


def file_langs(f):
    """Языки звуковых дорожек файла по данным Sonarr/Radarr (они читают сам файл при импорте)."""
    mi = f.get("mediaInfo") or {}
    raw = [x.strip().lower() for x in (mi.get("audioLanguages") or "").split("/")]
    langs = [x for x in raw if x]
    if not langs and mi:
        langs = ["und"]
    return langs


def lang_text(langs):
    seen = []
    for l in langs:
        t = LANG_RU.get(l, l)
        if t not in seen:
            seen.append(t)
    return ", ".join(seen) or "нет данных"


def audio_class(langs):
    if not langs:
        return "unknown"
    if "rus" in langs:
        return "ru"
    return "und" if all(l in ("und", "") for l in langs) else "no"


def track_lines(path):
    """Дорожки файла подробно (mediainfo читает заголовок файла): язык, формат, каналы, название."""
    out = mediainfo(path, "Audio;%Language/String%|%Format%|%Channel(s)%|%Title%\\n")
    lines = []
    for n, row in enumerate([r for r in out.splitlines() if r.strip()], 1):
        lang, fmt, ch, title = (row.split("|") + ["", "", "", ""])[:4]
        lines.append(f"{n}. {lang or 'язык не помечен'}, {fmt or '?'}" + (f", каналов {ch}" if ch else "") + (f" — «{title}»" if title else ""))
    subs = mediainfo(path, "Text;%Language/String%|%Title%\\n")
    s_ = [r.split("|")[0] or "без пометки" for r in subs.splitlines() if r.strip()]
    if s_:
        lines.append("субтитры: " + ", ".join(s_))
    return lines


def cmd_audio(args):
    if args.ref:
        return audio_title(find_entry(args.ref), args.season)
    jf = jellyfin_view() or {}
    no, und, ok_m, ok_s = [], [], 0, 0
    for m in http("GET", f"{RADARR_URL}/api/v3/movie", arr_key("radarr")) or []:
        if not m.get("hasFile"):
            continue
        langs = file_langs(m.get("movieFile") or {})
        cls = audio_class(langs)
        name = f"movie:{m['id']:<4} {m.get('title')} ({m.get('year')})"
        if cls == "ru":
            ok_m += 1
        elif cls == "no":
            no.append(f"{name} — дорожки: {lang_text(langs)}")
        else:
            und.append(f"{name} — {lang_text(langs)}")
    skey = arr_key("sonarr")
    for s in http("GET", f"{SONARR_URL}/api/v3/series", skey) or []:
        name = (jf.get(c2h(s.get("path") or "")) or {}).get("name") or s["title"]
        per = {}
        for f in http("GET", f"{SONARR_URL}/api/v3/episodefile?seriesId={s['id']}", skey) or []:
            per.setdefault(f["seasonNumber"], []).append(file_langs(f))
        for sn, files in sorted(per.items()):
            cls = [audio_class(l) for l in files]
            bad = cls.count("no")
            unk = cls.count("und") + cls.count("unknown")
            head = f"series:{s['id']:<3} {name} — сезон {sn}"
            if bad:
                other = lang_text([x for l, c in zip(files, cls) if c == "no" for x in l])
                no.append(f"{head}: без русской {bad} из {len(files)} серий (дорожки: {other})")
            if unk:
                und.append(f"{head}: {unk} из {len(files)} серий")
            if not bad and not unk:
                ok_s += 1
    if no:
        print("БЕЗ РУССКОЙ ДОРОЖКИ")
        for l in no:
            print(f"  {l}")
        print()
    if und:
        print("ЯЗЫК ДОРОЖЕК НЕ ПОМЕЧЕН (русская может быть, в файле это не указано)")
        for l in und:
            print(f"  {l}")
        print()
    print(f"С русской дорожкой: фильмов — {ok_m}, сезонов сериалов — {ok_s}.")
    if no:
        print("Подробно по тайтлу: audio <ссылка>. Искать русскую версию: search <ссылка> (скилл media-find).")
    elif not und:
        print("Вся библиотека с русской дорожкой.")
    return 0


def audio_title(e, season):
    name = search_names(e)[0]
    print(f"{e['ref']}  {name} ({e['year']})")
    if e["kind"] == "movie":
        mf = (http("GET", f"{RADARR_URL}/api/v3/movie/{e['id']}", arr_key("radarr")) or {}).get("movieFile")
        if not mf:
            print("   файла нет — проверять нечего. Почему не скачан: doctor " + e["ref"])
            return 0
        langs = file_langs(mf)
        print(f"   файл: {mf.get('relativePath')} ({gb(mf.get('size') or 0)})")
        for l in track_lines(c2h(mf["path"])) or [f"дорожки (по данным Radarr): {lang_text(langs)}"]:
            print(f"      {l}")
        cls = audio_class(langs)
        print()
        print("ВЫВОД: " + {"ru": "русская дорожка есть.",
                           "no": f"русской дорожки нет. Искать русскую версию: search {e['ref']}",
                           "und": "язык дорожек в файле не помечен — русская может быть; проверить можно только на слух.",
                           "unknown": "данных о дорожках нет."}[cls])
        return 0
    files = http("GET", f"{SONARR_URL}/api/v3/episodefile?seriesId={e['id']}", arr_key("sonarr")) or []
    eps = {x["episodeFileId"]: x for x in http("GET", f"{SONARR_URL}/api/v3/episode?seriesId={e['id']}", arr_key("sonarr")) or []
           if x.get("episodeFileId")}
    if season is not None:
        files = [f for f in files if f["seasonNumber"] == season]
    if not files:
        print("   файлов нет — проверять нечего." + (f" (сезон {season})" if season is not None else ""))
        return 0
    per = {}
    for f in files:
        per.setdefault(f["seasonNumber"], []).append(f)
    bad_seasons = []
    for sn, fs in sorted(per.items()):
        fs.sort(key=lambda f: (eps.get(f["id"]) or {}).get("episodeNumber", 0))
        cls = [audio_class(file_langs(f)) for f in fs]
        kinds = sorted({lang_text(file_langs(f)) for f in fs})
        print(f"   сезон {sn}: {len(fs)} серий; с русской — {cls.count('ru')}, без русской — {cls.count('no')}"
              + (f", без пометки языка — {cls.count('und') + cls.count('unknown')}" if cls.count("und") + cls.count("unknown") else ""))
        print(f"      наборы дорожек: {'; '.join(kinds)}")
        nums = [(eps.get(f["id"]) or {}).get("episodeNumber") for f, c in zip(fs, cls) if c == "no"]
        if nums:
            bad_seasons.append(sn)
            print(f"      без русской: серии {ranges(n for n in nums if n)}")
        if season is not None or len(per) == 1:
            print(f"      дорожки первой серии ({os.path.basename(fs[0]['path'])[:70]}):")
            for l in track_lines(c2h(fs[0]["path"])):
                print(f"         {l}")
    print()
    if bad_seasons:
        print("ВЫВОД: без русской дорожки — сезон(ы) " + ", ".join(map(str, bad_seasons)) +
              f". Искать русскую версию: search {e['ref']} --season {bad_seasons[0]}")
    else:
        print("ВЫВОД: во всех проверенных сериях русская дорожка есть (или язык не помечен)."
              + ("" if season is not None or len(per) == 1 else f" Кто озвучивал — audio {e['ref']} --season <N>."))
    return 0


# ---------- место на диске и раздачи без связи с библиотекой ----------
PRUNE_MIN_AGE_H = float(os.environ.get("MEDIA_CTL_PRUNE_MIN_AGE_H", "48"))   # переменная — только для стенда
BUSY_STATES = ("downloading", "stalledDL", "metaDL", "queuedDL", "forcedDL", "allocating", "moving", "checkingDL",
               "checkingUP", "checkingResumeData", "forcedMetaDL")


def tree_inodes(root):
    out = {}
    if os.path.isdir(root):
        out.update(walk_inodes(root))
    return out


def orphan_torrents(lib):
    """Скачанные раздачи, ни один файл которых не связан с библиотекой. -> (сироты, {hash: stat-файлы всех раздач})
    Защита: не трогаем качающиеся, стоящие в очереди Sonarr/Radarr (у неразложенной раздачи ссылок тоже нет)
    и завершённые меньше PRUNE_MIN_AGE_H часов назад."""
    torrents = qb("torrents/info") or []
    queued = set(queue_by_hash("series")) | set(queue_by_hash("movie"))
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        files = dict(zip([t["hash"].lower() for t in torrents], ex.map(torrent_files, torrents)))
    titles = {e["ref"]: e for e in catalog()}
    out = []
    for t in torrents:
        h = t["hash"].lower()
        fs = files[h]
        if not fs or t.get("progress", 0) < 1 or t["state"] in BUSY_STATES or h in queued:
            continue
        if any((st.st_dev, st.st_ino) in lib or st.st_nlink > 1 for _p, st in fs):
            continue
        done = t.get("completion_on") or t.get("added_on") or 0
        age_h = (time.time() - done) / 3600 if done > 0 else 1e9
        if age_h < PRUNE_MIN_AGE_H:
            continue
        why = "тайтла нет в библиотеке (удалён) или раздача добавлена вручную"
        if not video_files(fs):
            why = "в раздаче нет видео (звуковые дорожки или допматериалы)"
        else:
            for kind in ("series", "movie"):
                app, url = arr_app(kind)
                try:
                    recs = (http("GET", f"{url}/api/v3/history?downloadId={h.upper()}&pageSize=20", arr_key(app)) or {}).get("records", [])
                except Exception:  # noqa: BLE001
                    recs = []
                tid = next((r.get("seriesId") or r.get("movieId") for r in recs if r.get("seriesId") or r.get("movieId")), None)
                if tid and f"{kind}:{tid}" in titles:
                    e = titles[f"{kind}:{tid}"]
                    why = f"старая версия «{e['title']}» [{e['ref']}] — в библиотеке её заменила другая"
                    break
        tracker = urllib.parse.urlparse(t.get("tracker") or "").hostname or ""
        out.append({"hash": h, "name": t["name"], "size": sum(st.st_size for _p, st in fs), "ratio": t.get("ratio", 0),
                    "age_d": age_h / 24, "category": t.get("category") or "—", "why": why, "tracker": tracker,
                    "path": c2h(t.get("content_path") or "")})
    out.sort(key=lambda o: -o["size"])
    return out, files


def orphan_line(o):
    ratio = f"раздано {o['ratio']:.1f}×"
    return (f"{o['hash'][:8]}  {gb(o['size']):>9}  {ratio:<12} {o['age_d']:>4.0f} дн.  {o['name'][:70]}\n"
            f"            {o['why']}")


def cmd_space(_args):
    if not os.path.ismount(MEDIA_HOST):
        raise Fail(f"{MEDIA_HOST} не смонтирован. {HANDOFF}")
    du = shutil.disk_usage(MEDIA_HOST)
    lib = {}
    per_root = {}
    for r in LIB_ROOTS:
        ino = tree_inodes(os.path.join(MEDIA_HOST, r))
        per_root[r] = sum(v[0] for v in ino.values())
        lib.update(ino)
    dl = tree_inodes(os.path.join(MEDIA_HOST, "downloads"))
    shared = sum(v[0] for k, v in dl.items() if k in lib)
    dl_only = sum(v[0] for k, v in dl.items() if k not in lib)
    orphans, files = orphan_torrents(lib)
    in_torrent = {(st.st_dev, st.st_ino) for fs in files.values() for _p, st in fs}
    loose = {k: v for k, v in dl.items() if k not in lib and k not in in_torrent}
    print(f"ДИСК {MEDIA_HOST}: занято {gb(du.used)} из {gb(du.total)} ({100 * du.used / du.total:.0f}%), свободно {gb(du.free)}\n")
    names = {"movies": "фильмы", "tv": "сериалы", "anime": "аниме"}
    print(f"Библиотека: {gb(sum(per_root.values()))} — " + ", ".join(f"{names[r]} {gb(per_root[r])}" for r in LIB_ROOTS))
    print(f"Закачки:    {gb(dl_only)} сверх библиотеки (ещё {gb(shared)} — те же файлы, что в библиотеке, места не занимают)")
    other = []
    for d in sorted(os.listdir(MEDIA_HOST)):
        p = os.path.join(MEDIA_HOST, d)
        if d in LIB_ROOTS or d in ("downloads", "lost+found") or not os.path.isdir(p):
            continue
        size = sum(v[0] for v in tree_inodes(p).values())
        if size > 2**30:
            other.append(f"{d} {gb(size)}")
    if other:
        print("Прочее:     " + ", ".join(other))
    jf = jellyfin_view() or {}
    big = sorted(catalog(), key=lambda e: -e["size"])[:8]
    print("\nСамое большое в библиотеке:")
    for e in big:
        if not e["size"]:
            continue
        j = jf.get(e["path"])
        print(f"   {e['ref']:<10} {gb(e['size']):>9}  {(j['name'] if j else e['title'])[:50]} — {watch_text(j)}")
    print()
    if orphans:
        total = sum(o["size"] for o in orphans)
        print(f"РАЗДАЧИ БЕЗ СВЯЗИ С БИБЛИОТЕКОЙ: {len(orphans)} шт., {gb(total)} — их данные лежат только в закачках")
        for o in orphans:
            print("   " + orphan_line(o))
        print()
        print("План удаления всех: prune      выбранных: prune <код> <код> …")
    else:
        print("Раздач без связи с библиотекой нет.")
    if loose:
        size = sum(v[0] for v in loose.values())
        tops = {}
        for _k, (sz, p) in loose.items():
            rel = os.path.relpath(p, os.path.join(MEDIA_HOST, "downloads")).split(os.sep)
            tops["/".join(rel[:3])] = tops.get("/".join(rel[:3]), 0) + sz
        print(f"\nФайлы в закачках, не принадлежащие ни одной раздаче: {gb(size)}")
        for name, sz in sorted(tops.items(), key=lambda kv: -kv[1])[:6]:
            print(f"   {gb(sz):>9}  downloads/{name}")
        print("   Эти файлы media-ctl не удаляет — это задача для Claude.")
    print("\nОсвободить место удалением досмотренного: delete <ссылка> (скилл media-delete).")
    return 0


def cmd_prune(args):
    lib = {}
    for r in LIB_ROOTS:
        lib.update(tree_inodes(os.path.join(MEDIA_HOST, r)))
    orphans, _files = orphan_torrents(lib)
    by8 = {}
    if args.hashes:
        pick = []
        for ref in args.hashes:
            ref = ref.lower()
            hit = [o for o in orphans if o["hash"].startswith(ref)]
            if len(hit) != 1:
                raise Fail(f"раздача {ref} не из списка «без связи с библиотекой» (она связана с библиотекой, качается, стоит в очереди "
                           "или завершена меньше двух суток назад) — этой командой не удаляется. Список: space")
            pick.append(hit[0])
        orphans = list({o["hash"]: o for o in pick}.values())
    if not orphans:
        print("Раздач без связи с библиотекой нет — удалять нечего.")
        return 0
    total = sum(o["size"] for o in orphans)
    sig = json.dumps(sorted(o["hash"] for o in orphans))
    token = hashlib.sha256(("prune" + sig).encode()).hexdigest()[:8]
    token_file = os.path.join(STATE_DIR, "tokens", token)
    cmdline = "prune" + ("".join(" " + o["hash"][:8] for o in orphans) if args.hashes else "")
    if not args.confirm:
        print("ПЛАН ЧИСТКИ РАЗДАЧ — пока ничего не удалено.\n")
        print(f"Удаляю из qBittorrent вместе с данными {len(orphans)} раздач(и), ни один файл которых не связан с библиотекой:")
        for o in orphans:
            print("   " + orphan_line(o))
        low = [o for o in orphans if o["ratio"] < 1 and re.search(r"(rutracker|t-ru\.org|kinozal|nnm)", o["tracker"])]
        print()
        print(f"Освободится: ~{gb(total)} (сейчас свободно {gb(shutil.disk_usage(MEDIA_HOST).free)})")
        print("Библиотека не меняется: фильмы и серии в Jellyfin остаются как есть.")
        if low:
            print(f"Замечание: {len(low)} раздач(и) с русских трекеров розданы меньше, чем скачаны — после удаления рейтинг на трекере не вырастет.")
        os.makedirs(os.path.dirname(token_file), exist_ok=True)
        with open(token_file, "w") as f:
            f.write("prune")
        print()
        print("Покажи этот план хозяину целиком и дождись его явного «да».")
        print(f"Выполнить: {cmdline} --confirm {token}   (код действует 30 минут)")
        return 0
    try:
        fresh = time.time() - os.path.getmtime(token_file) < CONFIRM_TTL and open(token_file).read().strip() == "prune"
    except OSError:
        fresh = False
    if args.confirm != token or not fresh:
        print("ОТКАЗ: код подтверждения не подходит (список раздач изменился или код устарел).")
        print("Ничего не удалено. Запусти prune без --confirm и покажи хозяину новый план.")
        return 1
    try:
        os.remove(token_file)
    except OSError:
        pass
    free_before = shutil.disk_usage(MEDIA_HOST).free
    log_action(f"START prune {[o['hash'][:8] for o in orphans]} total={total}")
    hashes = "|".join(o["hash"] for o in orphans)
    problems = []
    try:
        qb("torrents/delete", post=f"hashes={hashes}&deleteFiles=true")
        left = None
        for _ in range(12):
            time.sleep(5)
            left = qb(f"torrents/info?hashes={hashes}") or []
            if not left and not any(o["path"] and os.path.lexists(o["path"]) for o in orphans):
                break
        if left:
            problems.append("qBittorrent не удалил раздачи: " + ", ".join(t["hash"][:8] for t in left))
        for o in orphans:
            if o["path"] and os.path.lexists(o["path"]):
                problems.append(f"данные раздачи остались на диске: {o['path']}")
    except Exception as ex:  # noqa: BLE001
        problems.append(f"qBittorrent: {ex}")
    free_after = shutil.disk_usage(MEDIA_HOST).free
    print(f"Удалено раздач: {len(orphans) - len(left or []) if not any('qBittorrent:' in p for p in problems) else 0} из {len(orphans)}.")
    print(f"Освободилось: {gb(max(0, free_after - free_before))}. Свободно теперь: {gb(free_after)}.")
    if problems:
        log_action(f"PARTIAL prune: {problems}")
        print("\nВЫПОЛНЕНО ЧАСТИЧНО. Осталось:")
        for p in problems:
            print(f"   - {p}")
        print(HANDOFF)
        return 2
    log_action(f"DONE prune freed={free_after - free_before}")
    print("ГОТОВО: библиотека не тронута.")
    return 0


def main():
    try:
        import signal
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)   # `media-ctl … | head` не должен заканчиваться трассировкой
    except (ImportError, AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(prog="media-ctl", description="Операции над медиа-стеком (ryzen).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list", help="что есть в библиотеке")
    p.add_argument("query", nargs="*", help="часть названия (рус/англ), необязательно")
    p = sub.add_parser("delete", help="план удаления; с --confirm — выполнить")
    p.add_argument("ref", help="movie:<id> или series:<id> из list")
    p.add_argument("--confirm", metavar="КОД", help="код из плана удаления")
    p.add_argument("--season", nargs="+", action="extend", metavar="N",
                   help="удалить только эти сезоны сериала, например --season 2 3")
    sub.add_parser("stuck", help="загрузки, которые скачались, но не попали в библиотеку")
    p = sub.add_parser("import", help="план ручного импорта раздачи; с --confirm — выполнить")
    p.add_argument("ref", help="первые 8 символов кода раздачи из stuck")
    p.add_argument("--series", metavar="N", help="номер сериала из list, если Sonarr его не распознал")
    p.add_argument("--movie", metavar="N", help="номер фильма из list, если Radarr его не распознал")
    p.add_argument("--season", type=int, metavar="N", help="сезон, если его нет в именах файлов")
    p.add_argument("--absolute", action="store_true", help="серии пронумерованы подряд через все сезоны")
    p.add_argument("--confirm", metavar="КОД", help="код из плана импорта")
    p = sub.add_parser("search", help="найти раздачи для тайтла, русская озвучка первой")
    p.add_argument("ref", help="movie:<id> или series:<id> из list")
    p.add_argument("--season", type=int, metavar="N", help="для сериала: только этот сезон")
    p.add_argument("--query", metavar="ТЕКСТ", help="дополнительный запрос: название как на трекере")
    p = sub.add_parser("grab", help="план закачки раздачи из последнего search; с --confirm — добавить")
    p.add_argument("ref", help="movie:<id> или series:<id>")
    p.add_argument("n", type=int, help="номер раздачи из таблицы search")
    p.add_argument("--confirm", metavar="КОД", help="код из плана закачки")
    sub.add_parser("downloads", help="что сейчас качается")
    sub.add_parser("space", help="чем занят диск: библиотека, закачки, раздачи без связи с библиотекой")
    p = sub.add_parser("prune", help="план удаления раздач без связи с библиотекой; с --confirm — удалить")
    p.add_argument("hashes", nargs="*", help="коды раздач из space (первые 8 символов); без них — все")
    p.add_argument("--confirm", metavar="КОД", help="код из плана чистки")
    p = sub.add_parser("audio", help="звуковые дорожки: что в библиотеке без русской; с REF — дорожки тайтла")
    p.add_argument("ref", nargs="?", help="movie:<id> или series:<id>; без него — вся библиотека")
    p.add_argument("--season", type=int, metavar="N", help="для сериала: только этот сезон, с названиями дорожек")
    p = sub.add_parser("lookup", help="найти фильм или сериал по названию, чтобы добавить на сервер")
    p.add_argument("query", nargs="*", help="название, по-русски или в оригинале")
    p = sub.add_parser("add", help="план добавления тайтла из последнего lookup; с --confirm — добавить")
    p.add_argument("n", type=int, help="номер строки из lookup")
    p.add_argument("--season", nargs="+", action="extend", metavar="N", help="для сериала: какие сезоны качать")
    p.add_argument("--all", action="store_true", help="для сериала: все сезоны")
    p.add_argument("--confirm", metavar="КОД", help="код из плана добавления")
    p = sub.add_parser("doctor", help="проверка медиасервера; с REF — почему тайтл не качается")
    p.add_argument("ref", nargs="?", help="movie:<id> или series:<id>; без него — общая проверка")
    p = sub.add_parser("news", help="что нового: вышедшие и не скачанные серии, новые сезоны; с REF — ещё и трекеры")
    p.add_argument("ref", nargs="?", help="series:<id> или movie:<id>; без него — сводка по всем")
    p.add_argument("--season", type=int, metavar="N", help="проверять на трекерах этот сезон")
    p.add_argument("--query", metavar="ТЕКСТ", help="дополнительный запрос: название как на трекере")
    args = ap.parse_args()
    try:
        if args.cmd == "list":
            args.query = " ".join(args.query)
            return cmd_list(args)
        if args.cmd == "stuck":
            return cmd_stuck(args)
        if args.cmd == "import":
            return cmd_import(args)
        if args.cmd == "search":
            return cmd_search(args)
        if args.cmd == "grab":
            return cmd_grab(args)
        if args.cmd == "downloads":
            return cmd_downloads(args)
        if args.cmd == "news":
            return cmd_news(args)
        if args.cmd == "doctor":
            return cmd_doctor(args)
        if args.cmd == "audio":
            return cmd_audio(args)
        if args.cmd == "space":
            return cmd_space(args)
        if args.cmd == "prune":
            return cmd_prune(args)
        if args.cmd == "lookup":
            return cmd_lookup(args)
        if args.cmd == "add":
            return cmd_add(args)
        return cmd_delete(args)
    except Fail as ex:
        print(f"ОШИБКА: {ex}")
        return 1
    except urllib.error.URLError as ex:
        print(f"ОШИБКА: сервис не отвечает ({ex}). {HANDOFF}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
