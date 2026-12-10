# Стенд для проверки «обновления пака» в media-ctl grab. Запускать на ryzen ПОСЛЕ make-test-series.py, которым
# создана раздача-пак v1 (папка PACK) и сериал; сериал должен быть импортирован (media-ctl import).
#   python3 -I make-test-pack-update.py v2 <seriesId>      — собрать v2 (старые файлы те же + новая серия) и v3 (серия 2 другого
#                                                            размера), подложить их как результаты поиска №1 и №2
#   python3 -I make-test-pack-update.py finish             — «докачать» новую серию: положить файл на место и перепроверить
#   python3 -I make-test-pack-update.py cleanup            — убрать исходники v2/v3 и подложенный поиск
# Ничего не качает из сети: торренты создаются локально, сидов у них нет.
import json, os, shutil, subprocess, sys, time
PACK = "Pingu.PACK.MEDIACTL-TEST"
V1 = "/mnt/media/downloads/complete/tv/" + PACK
SRC = "/mnt/media/downloads/manual/mc-test-src"
STATE = os.path.expanduser("~/.cache/media-ctl")
QB = "http://127.0.0.1:8080/api/v2/"
def qb(*a):
    return subprocess.run(["docker", "exec", "qbittorrent", "curl", "-sS", "-m", "60", *a], capture_output=True, text=True).stdout.strip()
def ffmpeg(cpath, seconds, freq):
    r = subprocess.run(["docker", "exec", "bazarr", "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc=d={seconds}:s=640x360:r=24",
                        "-f", "lavfi", "-i", f"sine=f={freq}:d={seconds}", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                        "-metadata:s:a:0", "language=rus", "-y", cpath], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
def make_torrent(src_dir_host):
    c = src_dir_host.replace("/mnt/media", "/data", 1)
    out = qb("-X", "POST", "--data-urlencode", "sourcePath=" + c, "-d", "private=true", "-d", "startSeeding=false",
             "-d", "torrentFilePath=/tmp/mc-test-make.torrent", QB + "torrentcreator/addTask")
    tid = json.loads(out)["taskID"]
    for _ in range(30):
        time.sleep(1)
        st = json.loads(qb(QB + "torrentcreator/status?taskID=" + tid))[0]
        if st["status"] in ("Finished", "Failed"):
            break
    assert st["status"] == "Finished", st
    data = subprocess.run(["docker", "exec", "qbittorrent", "cat", "/tmp/mc-test-make.torrent"], capture_output=True).stdout
    qb("-X", "POST", "-d", "taskID=" + tid, QB + "torrentcreator/deleteTask")
    subprocess.run(["docker", "exec", "qbittorrent", "rm", "-f", "/tmp/mc-test-make.torrent"])
    return data
cmd = sys.argv[1]
if cmd == "v2":
    sid = int(sys.argv[2])
    cands = []
    now = time.time()
    for n, (ver, change) in enumerate((("v2", False), ("v3", True)), 1):
        d = f"{SRC}/{ver}/{PACK}"
        os.makedirs(d, exist_ok=True)
        for f in sorted(os.listdir(V1)):
            shutil.copy2(os.path.join(V1, f), os.path.join(d, f))          # копии, не ссылки: исходники стенда отдельно от «скачанного»
        new_c = d.replace("/mnt/media", "/data", 1) + "/Pingu.S01E03.TEST.mkv"
        ffmpeg(new_c, 8, 770)
        if change:                                                           # v3: серию 2 «перезалили» — другой размер
            ffmpeg(d.replace("/mnt/media", "/data", 1) + "/Pingu.S01E02.TEST.mkv", 11, 550)
        subprocess.run(["docker", "exec", "bazarr", "chown", "-R", "1000:1000", d.replace("/mnt/media", "/data", 1)])
        data = make_torrent(d)
        os.makedirs(STATE + "/tmp", exist_ok=True)
        with open(f"{STATE}/tmp/grab-series-{sid}-{n}-{int(now)}", "wb") as f:
            f.write(data)
        cands.append({"n": n, "title": f"Pingu TEST PACK {ver} [3 из 26] RUS", "size": sum(os.path.getsize(os.path.join(d, x)) for x in os.listdir(d)),
                      "seeders": 1, "indexer": "TEST", "source": "prowlarr", "guid": "test-" + ver, "indexerId": None, "downloadUrl": "http://127.0.0.1:9/none",
                      "magnetUrl": None, "infoUrl": None, "rejections": [], "q": "?", "ru": "да"})
        print(ver, "torrent bytes", len(data), sorted(os.listdir(d)))
    os.makedirs(STATE + "/search", exist_ok=True)
    json.dump({"time": now, "ref": f"series:{sid}", "season": 1, "cands": cands}, open(f"{STATE}/search/series-{sid}.json", "w"), ensure_ascii=False)
    print("injected search results 1 (v2) and 2 (v3) for series:%d" % sid)
elif cmd == "finish":
    t = [t for t in json.loads(qb(QB + "torrents/info")) if t["name"] == PACK][0]
    shutil.copy2(f"{SRC}/v2/{PACK}/Pingu.S01E03.TEST.mkv", os.path.join(V1, "Pingu.S01E03.TEST.mkv"))
    qb("-X", "POST", "-d", "hashes=" + t["hash"], QB + "torrents/recheck")
    for _ in range(30):
        time.sleep(2)
        t = [x for x in json.loads(qb(QB + "torrents/info")) if x["hash"] == t["hash"]][0]
        if t["progress"] == 1 and "check" not in t["state"].lower():
            break
    print("torrent", t["hash"][:8], t["state"], t["progress"])
elif cmd == "cleanup":
    shutil.rmtree(SRC, ignore_errors=True)
    for d in ("search", "tmp"):
        for f in os.listdir(os.path.join(STATE, d)) if os.path.isdir(os.path.join(STATE, d)) else []:
            p = os.path.join(STATE, d, f)
            if os.path.isfile(p) and ("grab-series-" in f or f.startswith("series-")):
                try:
                    if "TEST PACK" in open(p, errors="replace").read(20000) or "grab-series-" in f:
                        os.remove(p)
                except OSError:
                    pass
    print("cleaned", not os.path.exists(SRC))
