#!/bin/bash
# Раскладывает media-skills по местам. Запускать с Mac из этой папки: ./install.sh
#   scripts/media-ctl.py   -> ryzen:/opt/media-srv/scripts/   (репо media-srv, коммит отдельно)
#   scripts/dji-sort.py    -> ~/.local/bin/dji-sort (работает на Mac: карта и SSD подключены к нему) + копия в репо на ryzen
#   bin/media-ctl          -> ~/.local/bin/                    (обёртка: ssh до ryzen)
#   bin/home-ctl           -> ~/.local/bin/                    (сводка по дому: ssh на ryzen и flint2, только чтение)
#   skills/<имя>/          -> ~/.strata/data/agent/skills-live/<имя>/
#   shared/*               -> в каждую папку скилла (общая справка)
#   bin skills shared test install.sh -> ryzen:/opt/media-srv/media-skills/ (копия для git)
# Папки скиллов в skills-live кладутся «руками»: Strata такие не удаляет и не
# перезаписывает (в .strata-skills.json их вносить НЕ надо — это список её собственных).
set -euo pipefail
cd "$(dirname "$0")"
STRATA_SKILLS="$HOME/.strata/data/agent/skills-live"

python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" scripts/media-ctl.py
python3 -c "import ast,sys; ast.parse(open(sys.argv[1]).read())" scripts/dji-sort.py
scp -q -o BatchMode=yes scripts/media-ctl.py scripts/dji-sort.py ryzen4700:/opt/media-srv/scripts/
ssh -o BatchMode=yes ryzen4700 'chmod +x /opt/media-srv/scripts/media-ctl.py /opt/media-srv/scripts/dji-sort.py'
echo "ryzen: /opt/media-srv/scripts/media-ctl.py, dji-sort.py (копия для git; сам dji-sort работает на Mac)"

mkdir -p "$HOME/.local/bin"
install -m 755 bin/media-ctl "$HOME/.local/bin/media-ctl"
install -m 755 bin/home-ctl "$HOME/.local/bin/home-ctl"
install -m 755 scripts/dji-sort.py "$HOME/.local/bin/dji-sort"
echo "mac:   ~/.local/bin/media-ctl, home-ctl, dji-sort"

# копия исходников скиллов в репо media-srv (коммитится там же, где media-ctl.py)
rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' bin skills shared test install.sh ryzen4700:/opt/media-srv/media-skills/
echo "ryzen: /opt/media-srv/media-skills/ (копия исходников)"

for d in skills/*/; do
  name=$(basename "$d")
  mkdir -p "$STRATA_SKILLS/$name"
  cp "$d"* "$STRATA_SKILLS/$name/"
  case "$name" in                              # общая справка: своя для media-* и для home-*
    home-*)  cp shared/home-infra.md "$STRATA_SKILLS/$name/";;
    media-*) cp shared/media-infra.md "$STRATA_SKILLS/$name/";;
  esac
  echo "strata: skills-live/$name"
done
