# Стенд для сквозного теста media-ctl delete: фиктивный фильм + фиктивная раздача. Ничего не качает.
import json, os, re, subprocess, time, urllib.request
def key(): return re.search(r"<ApiKey>(.*?)</ApiKey>", open("/opt/appdata/radarr/config.xml").read()).group(1)
H={"X-Api-Key":key(),"Content-Type":"application/json"}
def call(m,p,b=None):
    r=urllib.request.Request("http://127.0.0.1:7878/api/v3/"+p,method=m,headers=H,data=json.dumps(b).encode() if b is not None else None)
    raw=urllib.request.urlopen(r,timeout=60).read(); return json.loads(raw) if raw else None
def qb(*a):
    p=subprocess.run(["docker","exec","qbittorrent","curl","-sS","-m","30",*a],capture_output=True,text=True); return p.stdout.strip(), p.stderr.strip()
ex=[m for m in call("GET","movie") if m["tmdbId"]==10378]
if ex: mv=ex[0]; print("already in radarr", mv["id"])
else:
    lk=call("GET","movie/lookup/tmdb?tmdbId=10378")
    prof=call("GET","movie")[0]["qualityProfileId"]
    lk.update({"qualityProfileId":prof,"rootFolderPath":"/data/movies","monitored":False,"minimumAvailability":"released","addOptions":{"searchForMovie":False,"monitor":"none"}})
    mv=call("POST","movie",lk); print("added", mv["id"], mv["title"], mv["path"])
lib=mv["path"].replace("/data","/mnt/media",1)
dl="/mnt/media/downloads/complete/movies/Big.Buck.Bunny.2008.MEDIACTL-TEST.mkv"
if not os.path.exists(dl):
    with open(dl,"wb") as f: f.write(os.urandom(2*1024*1024))
os.makedirs(lib,exist_ok=True)
dst=os.path.join(lib,"Big Buck Bunny (2008) MEDIACTL-TEST.mkv")
if not os.path.exists(dst): os.link(dl,dst)
print("nlink",os.stat(dl).st_nlink, dst)
cdl=dl.replace("/mnt/media","/data",1)
print("ver",qb("http://127.0.0.1:8080/api/v2/app/webapiVersion"))
out,err=qb("-X","POST","--data-urlencode","sourcePath="+cdl,"-d","private=true","-d","startSeeding=false","-d","torrentFilePath=/tmp/mediactl-test.torrent","http://127.0.0.1:8080/api/v2/torrentcreator/addTask")
print("addTask",out,err)
tid=json.loads(out)["taskID"]
for _ in range(20):
    time.sleep(1); st,_e=qb("http://127.0.0.1:8080/api/v2/torrentcreator/status?taskID="+tid); st=json.loads(st)[0]
    if st["status"] in ("Finished","Failed"): break
print("task",st["status"],st.get("errorMessage"))
out,err=qb("-X","POST","-F","torrents=@/tmp/mediactl-test.torrent","-F","savepath=/data/downloads/complete/movies","-F","stopped=true","-F","skip_checking=true","-F","autoTMM=false","http://127.0.0.1:8080/api/v2/torrents/add")
print("add",out,err)
qb("-X","POST","-d","taskID="+tid,"http://127.0.0.1:8080/api/v2/torrentcreator/deleteTask")
time.sleep(3)
out,_e=qb("http://127.0.0.1:8080/api/v2/torrents/info")
print([(t["hash"][:8],t["state"],t["category"],t["content_path"]) for t in json.loads(out) if "MEDIACTL" in t["name"]])
print("MOVIE_ID",mv["id"])
