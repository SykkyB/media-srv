# media-srv

Self-hosted media stack on `home-server` (Ryzen 4700U): Jellyfin + Sonarr/Radarr/Prowlarr/Bazarr + qBittorrent + Seerr + Searcharr + Janitorr, fronted by a Homepage dashboard.

Configs on NVMe (`/opt/appdata`), media on WD My Passport 2TB mounted at `/mnt/media` (ext4). Single filesystem under `/mnt/media` so Sonarr/Radarr can hardlink instead of copy.

Resource limits, healthchecks, and host-wide log rotation are wired up per [Otus best-practices](https://habr.com/ru/companies/otus/articles/1034390/) — see "Resource limits" section below.

## Layout on host

```
/opt/appdata/<service>/   configs, DBs (NVMe)
/mnt/media/downloads/     qBittorrent downloads
/mnt/media/movies/        Radarr destination
/mnt/media/tv/            Sonarr destination
```

Inside containers: `/mnt/media` is mounted as `/data` for *arr/qBit. Jellyfin sees `movies/` and `tv/` read-only.

## Ports / URLs

| Service     | Direct (LAN)            | Pretty (via Caddy + LAN DNS)             |
|-------------|-------------------------|------------------------------------------|
| Jellyfin    | http://192.168.100.5:8096 | https://jellyfin.media.sys-lab.xyz     |
| qBittorrent | http://192.168.100.5:8080 | https://qbit.media.sys-lab.xyz         |
| Prowlarr    | http://192.168.100.5:9696 | https://prowlarr.media.sys-lab.xyz     |
| Sonarr      | http://192.168.100.5:8989 | https://sonarr.media.sys-lab.xyz       |
| Radarr      | http://192.168.100.5:7878 | https://radarr.media.sys-lab.xyz       |
| Bazarr      | http://192.168.100.5:6767 | https://bazarr.media.sys-lab.xyz       |
| Seerr       | http://192.168.100.5:5055 | https://seerr.media.sys-lab.xyz        |
| Searcharr   | — (Telegram-only, no HTTP) | —                                      |
| Janitorr    | — (no web server)         | — (scheduler only, no UI/HTTP)         |
| Homepage    | http://192.168.100.5:3000 | https://homepage.media.sys-lab.xyz     |

The "pretty" URLs go through:

```
AdGuard Home on flint2 (DNS rewrite *.media.sys-lab.xyz → 192.168.100.5)
   ↓
Caddy on ryzen :443 (wildcard cert *.media.sys-lab.xyz from Let's Encrypt DNS-01 via Cloudflare)
   ↓
service on its localhost port
```

Access only via LAN / WireGuard (vpn.sys-lab.xyz). No public exposure — the pretty URLs resolve to 192.168.100.5 only inside the home network and over the WireGuard tunnel.

## Setup

1. Host prep (one-off, see [docs/SETUP.md](docs/SETUP.md)) — ext4 on the HDD, hd-idle, render group, VA-API libs.
2. `git clone` this repo to `/opt/media-srv` on the server.
3. `cp .env.example .env` and edit (PUID/PGID/RENDER_GID/TZ).
4. `./scripts/deploy.sh` — pulls images and starts the stack.
5. First-run wiring inside the UIs (Prowlarr → qBittorrent → Sonarr/Radarr → Jellyfin → Seerr): see [docs/SETUP.md](docs/SETUP.md).

> **Migrating from Jellyseerr → Seerr.** Seerr (`ghcr.io/seerr-team/seerr`) is the official successor to the now-deprecated Overseerr/Jellyseerr and auto-migrates the existing DB on first start. To keep a rollback, this compose points Seerr at a **new** config dir (`/opt/appdata/seerr`) rather than reusing `jellyseerr/`:
>
> ```sh
> docker compose stop jellyseerr 2>/dev/null || true        # if the old one is still up
> sudo cp -a /opt/appdata/jellyseerr /opt/appdata/seerr      # copy DB so Jellyseerr stays intact for rollback
> sudo chown -R 1000:1000 /opt/appdata/seerr                 # Seerr runs as node user UID 1000
> docker compose up -d seerr                                 # first start runs the auto-migration
> docker compose logs -f seerr                               # confirm "migration" completes, then check :5055
> ```
>
> Migration is irreversible *on the migrated copy* — that's why we work on `seerr/`, not in place. Once Seerr is verified, the old `jellyseerr/` dir can be deleted.

## Operations

- **Deploy / update:** `./scripts/deploy.sh`
- **Backup:** `./scripts/backup.sh` (restic → `/backup` CIFS on flint2). Initialize once with `./scripts/restic-init.sh`.
- **Watchdog:** `scripts/watchdog-check.sh` runs from cron every minute, alerts to `flint2_watchdog_bot` on Telegram if a container is down or an HTTP probe fails.
- **Russian-audio guard:** `scripts/rus-audio-guard.py` runs daily at 11:00 UTC (15:00 Tbilisi). Finds movies whose file has no Russian audio (Radarr CF score < 100 **and** no `rus` track per ffprobe), asks Radarr to `MoviesSearch` them (newest first, max 5/day; older than 60 days only on Mondays) and reports to Telegram. Radarr makes the grab decision itself — the script never picks a release. Skip list: `/opt/appdata/rus-audio-guard/ignore.txt` (tmdbId per line; for AVI / single-track Russian originals that carry no language tags). Test: `--dry-run -v`; end-to-end: `--force <radarrMovieId>` with a movie already at cutoff.

## media-ctl — one CLI for routine operations

`scripts/media-ctl.py` wraps the routine jobs on this stack (delete a title everywhere, import a stuck
download, find a release with Russian audio, check what is new, diagnose, add a title, check audio
tracks, see what fills the disk) into deterministic commands. It exists so that a small local model —
or a person — only has to run one command, show the plan to the owner and wait for a yes. All the
gotchas live in the script, not in anyone's head.

Everything that changes state works the same way: without `--confirm` a command prints a **plan** and a
one-time **code** (a hash of that plan, valid for 30 minutes); with `--confirm <code>` it executes
exactly that plan and refuses if the state has changed since. Executed actions are logged to
`/opt/appdata/media-ctl/actions.log`.

```bash
python3 -I /opt/media-srv/scripts/media-ctl.py list [text]            # titles with refs (movie:5, series:14), size, who watched
python3 -I /opt/media-srv/scripts/media-ctl.py delete REF [--season N ...]
python3 -I /opt/media-srv/scripts/media-ctl.py stuck                  # downloaded but never imported, and why
python3 -I /opt/media-srv/scripts/media-ctl.py import HASH8 [--series N | --movie N] [--season N | --absolute]
python3 -I /opt/media-srv/scripts/media-ctl.py search REF [--season N] [--query TEXT]
python3 -I /opt/media-srv/scripts/media-ctl.py grab REF NUMBER        # plan: what is inside, whose dub; updates a pack in place
python3 -I /opt/media-srv/scripts/media-ctl.py downloads
python3 -I /opt/media-srv/scripts/media-ctl.py news [REF]             # aired but missing, next air dates, releases covering them
python3 -I /opt/media-srv/scripts/media-ctl.py doctor [REF]           # stack health; why a title is not downloading
python3 -I /opt/media-srv/scripts/media-ctl.py lookup TITLE           # then: add NUMBER [--season N ... | --all]  (Seerr request)
python3 -I /opt/media-srv/scripts/media-ctl.py audio [REF] [--season N]
python3 -I /opt/media-srv/scripts/media-ctl.py space                  # then: prune [HASH8 ...]  (torrents with no link to the library)
```

Read-only commands: `list`, `stuck`, `search`, `downloads`, `news`, `doctor`, `lookup`, `audio`, `space`.

`media-skills/` is a copy of the Mac-side sources that drive this from the owner's Mac:

- `bin/media-ctl` — wrapper that runs the script over ssh; `bin/home-ctl` — read-only summary of the whole
  home setup and of backup freshness (`status`, `backups`);
- `skills/<name>/SKILL.md` — instructions for the local model (Strata), one skill per job;
- `shared/*.md` — glossary the skills point to; `test/` — stands that build a dummy title and torrent so
  that delete / import / pack update can be exercised without touching the real library;
- `install.sh` — run on the Mac from the working copy: puts the script here, the wrappers into
  `~/.local/bin`, the skills into Strata, and refreshes this copy.

`scripts/dji-sort.py` (drone footage → archive → Immich) follows the same plan-and-code pattern; it runs
on the Mac, where the card and the archive SSD are attached.

Full description in Russian, with the guards and why each exists: `HOME-INFRA.md` §6.9 (repo
`flint2-xray-web-console`).

## Resource limits

Every container in `docker-compose.yml` has `deploy.resources.limits` (memory + CPU) and most have a `healthcheck`. Approximate ceiling per container:

| Container | Memory limit | CPU limit |
|-----------|-------------:|----------:|
| jellyfin | 4G | 4.0 |
| qbittorrent | 2G | 2.0 |
| sonarr | 1G | 1.0 |
| radarr | 1G | 1.0 |
| bazarr | 768M | 0.5 |
| prowlarr | 512M | 0.5 |
| seerr | 512M | 0.5 |
| searcharr | 256M | 0.25 |
| janitorr | 512M | 0.5 |
| homepage | 256M | 0.5 |

Total ceiling ~10.25 GiB out of the 32 GiB host. Healthcheck `interval/timeout/retries/start_period` are shared via a YAML anchor (`x-healthcheck-defaults`). Jellyfin keeps its image's built-in healthcheck; Searcharr has no HTTP interface so it's container-state-only. **Janitorr** (jvm-stable) runs as a scheduler and does *not* start a web server (nothing listens on 8978), so its healthcheck is process-liveness: `grep -qa JanitorrApplication /proc/*/cmdline`.

Docker log rotation is host-wide (`/etc/docker/daemon.json` — `max-size: 10m`, `max-file: 3`), applies to this stack and the other Docker stacks on the host.

## Files

- `docker-compose.yml` — the stack.
- `.env.example` — template for `.env` (real `.env` is gitignored).
- `scripts/deploy.sh` — `git pull && docker compose pull && docker compose up -d`.
- `scripts/backup.sh` / `restic-init.sh` / `restore.sh` — restic against `/backup`.
- `scripts/watchdog-check.sh` — health probe with Telegram alerts.
- `scripts/rus-audio-guard.py` — daily re-search of movies without Russian audio (see Operations).
- `docs/SETUP.md` — first-time setup steps and per-service wiring.
- `docs/janitorr-application.yml.example` — Janitorr config template (see "Janitorr" below).

## Janitorr — auto-cleanup of watched seasons / old media

[Janitorr](https://github.com/Schaka/janitorr) talks to Sonarr / Radarr / Jellyfin / Jellyseerr and deletes media via their APIs, so the *arr DB stays in sync (no orphaned monitored episodes).

First-run setup:

1. **Create config dir on host:**
   ```sh
   sudo mkdir -p /opt/appdata/janitorr/{config,logs}
   sudo chown -R "$(id -u):$(id -g)" /opt/appdata/janitorr
   ```
2. **Copy template:** `cp docs/janitorr-application.yml.example /opt/appdata/janitorr/config/application.yml`
3. **Get API keys** and put them into `application.yml`:
   - Sonarr / Radarr / Prowlarr / Bazarr: Settings → General → API Key
   - Jellyfin: Dashboard → API Keys → "+"
   - Jellyseerr: Settings → General → API Key
4. **KEEP `dry-run: true`** for the first run. Tail logs and confirm what it WOULD delete looks sane:
   ```sh
   docker compose up -d janitorr
   docker compose logs -f janitorr
   ```
5. Once you trust it, flip `dry-run: false` in `application.yml` and restart: `docker compose restart janitorr`.

What the default template does:

- **Episode deletion** — for shows tagged `janitorr_episodes` in Sonarr, deletes episodes older than 30 days (keeps last 10 in the latest season). Until you tag at least one show, nothing happens.
- **Tag-based deletion** — three retention tags (`janitorr_7d`, `janitorr_30d`, `janitorr_now`). Tag a show in Sonarr → after the matching TTL, Janitorr deletes via the *arr API.
- **Free-space-based (`media-deletion`) — off**. Opt in later if disk pressure becomes a thing.
- **Exclusion tag `janitorr_keep`** — applied to any show/movie in Sonarr/Radarr, prevents Janitorr from touching it.
- **Jellyfin favorites excluded** (`exclude-favorited: true`) — anything you favorited in the Jellyfin UI is also safe.
- **"Whole show" off** — deletes season-by-season, not entire series in one go.

### Janitorr workflow — three real use cases

| Goal | How |
|------|-----|
| Auto-prune long-running shows you watch weekly (e.g. South Park) | In Sonarr, tag the show with `janitorr_episodes`. After 30 days, old episodes age out, but always 10 latest are kept. |
| Auto-cleanup one-shot series (you binge → done) | In Sonarr, tag with `janitorr_7d`. Watch it. 7 days after grab, files + Sonarr entry are gone. |
| One-off bulk cleanup of already-watched seasons you don't need | Two options. **Cleanest:** Sonarr UI → Series → "Manage Episodes" → select seasons → Delete files. **Via Janitorr:** tag those shows with `janitorr_now` (TTL 1d), wait one cycle. |

### About "delete watched" specifically

Janitorr's `episode-deletion` is **age-based by default** — it uses Sonarr's grab history, not Jellyfin watch status. To make Janitorr respect what was actually watched, you'd run [Jellystat](https://github.com/CyferShepard/Jellystat) or Streamystats as an extra container and enable the corresponding section in `application.yml`. Without that, "delete X days after I watched it" isn't quite what happens — it's "delete X days after Sonarr grabbed it." For most shows the difference is small; for shows you sit on for months before watching, you'd want Jellystat. (Not adding it now; flag if you want it.)
