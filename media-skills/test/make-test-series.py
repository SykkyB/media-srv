# Стенд для сквозного теста media-ctl stuck/import: фиктивный сериал в Sonarr (unmonitored, без поиска)
# + раздача из трёх 8-секундных тестовых роликов с «плохими» именами. Ничего не качает из сети.
# Запуск на ryzen: python3 -I make-test-series.py ; уборка: media-ctl delete series:<N> (план → --confirm)
import json, os, re, subprocess, sys, time, urllib.parse, urllib.request
TERM = "Pingu"
FOLDER = "Pingu.MEDIACTL-TEST"
NAMES = ["Pingu.S01Е" + "01.TEST.mkv", "Pingu.S01Е" + "02.TEST.mkv", "03. Pingu TEST.mkv"]  # Е = кириллическая Е
if len(sys.argv) > 2:   # свой набор: make-test-series.py <папка> <файл> [<файл> ...]
    FOLDER, NAMES = sys.argv[1], sys.argv[2:]
def key(): return re.search(r"<ApiKey>(.*?)</ApiKey>", open("/opt/appdata/sonarr/config.xml").read()).group(1)
H = {"X-Api-Key": key(), "Content-Type": "application/json"}
def call(m, p, b=None):
    r = urllib.request.Request("http://127.0.0.1:8989/api/v3/" + p, method=m, headers=H, data=json.dumps(b).encode() if b is not None else None)
    raw = urllib.request.urlopen(r, timeout=120).read(); return json.loads(raw) if raw else None
def qb(*a):
    p = subprocess.run(["docker", "exec", "qbittorrent", "curl", "-sS", "-m", "30", *a], capture_output=True, text=True); return p.stdout.strip()
QB = "http://127.0.0.1:8080/api/v2/"
lk = call("GET", "series/lookup?term=" + urllib.parse.quote(TERM))[0]
ex = [s for s in call("GET", "series") if s["tvdbId"] == lk["tvdbId"]]
if ex:
    sr = ex[0]; print("already in sonarr", sr["id"])
else:
    prof = call("GET", "series")[0]["qualityProfileId"]
    lk.update({"qualityProfileId": prof, "rootFolderPath": "/data/tv", "monitored": False, "seasonFolder": True,
               "addOptions": {"monitor": "none", "searchForMissingEpisodes": False, "searchForCutoffUnmetEpisodes": False}})
    for s in lk.get("seasons", []): s["monitored"] = False
    sr = call("POST", "series", lk); print("added", sr["id"], sr["title"], sr["path"])
d = "/mnt/media/downloads/complete/tv/" + FOLDER
os.makedirs(d, exist_ok=True)
for i, n in enumerate(NAMES):
    if os.path.exists(os.path.join(d, n)): continue
    cp = "/data/downloads/complete/tv/" + FOLDER + "/" + n
    r = subprocess.run(["docker", "exec", "bazarr", "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc=d=8:s=640x360:r=24", "-f", "lavfi", "-i", f"sine=f={440+i*110}:d=8",
                        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-metadata:s:a:0", "language=rus", "-y", cp], capture_output=True, text=True)
    print("ffmpeg", n, r.returncode, r.stderr.strip()[:200])
subprocess.run(["docker", "exec", "bazarr", "chown", "-R", "1000:1000", "/data/downloads/complete/tv/" + FOLDER])
print(os.listdir(d))
out = qb("-X", "POST", "--data-urlencode", "sourcePath=/data/downloads/complete/tv/" + FOLDER, "-d", "private=true", "-d", "startSeeding=false", "-d", "torrentFilePath=/tmp/mediactl-test.torrent", QB + "torrentcreator/addTask")
tid = json.loads(out)["taskID"]
for _ in range(30):
    time.sleep(1); st = json.loads(qb(QB + "torrentcreator/status?taskID=" + tid))[0]
    if st["status"] in ("Finished", "Failed"): break
print("task", st["status"], st.get("errorMessage"))
added = qb("-X", "POST", "-F", "torrents=@/tmp/mediactl-test.torrent", "-F", "savepath=/data/downloads/complete/tv", "-F", "category=tv-sonarr", "-F", "stopped=true", "-F", "autoTMM=false", QB + "torrents/add")
print("add", added)
new_hash = json.loads(added)["added_torrent_ids"][0]
qb("-X", "POST", "-d", "taskID=" + tid, QB + "torrentcreator/deleteTask")
subprocess.run(["docker", "exec", "qbittorrent", "rm", "-f", "/tmp/mediactl-test.torrent"])
time.sleep(2)
t = [t for t in json.loads(qb(QB + "torrents/info")) if t["hash"] == new_hash][0]
qb("-X", "POST", "-d", "hashes=" + t["hash"], QB + "torrents/recheck")
for _ in range(20):
    time.sleep(2); t = [x for x in json.loads(qb(QB + "torrents/info")) if x["hash"] == t["hash"]][0]
    if t["progress"] == 1 and "check" not in t["state"].lower(): break
print("torrent", t["hash"][:8], t["state"], t["progress"], t["category"], t["content_path"])
print("SERIES_ID", sr["id"])
