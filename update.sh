#!/usr/bin/env bash
set -euo pipefail
umask 077
[[ $EUID == 0 ]] || { echo 'Chạy bằng sudo/root.' >&2; exit 1; }
cd /opt/camerahome
if [[ -n $(git status --porcelain --untracked-files=normal) ]]; then
  echo 'Có thay đổi cục bộ. Lưu/commit chúng trước khi cập nhật; không tự xóa thay đổi.' >&2; exit 1
fi
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup=/opt/camerahome-data/upgrade-backups/$stamp
mkdir -p "$backup"
chmod 700 "$backup"
git rev-parse HEAD > "$backup/commit"
cp deploy/.env "$backup/deploy.env"
cp /opt/frigate/config/config.yml "$backup/config.yml"
cp -a /opt/camerahome-auth "$backup/auth"
for name in camerahome-camerahome camerahome-engine; do
  docker image inspect "$name:latest" >/dev/null 2>&1 && docker tag "$name:latest" "$name:before-$stamp"
done
python3 - "$backup" <<'PY'
import json,shutil,sqlite3,sys
from pathlib import Path
root=Path('/opt/camerahome-data');dest=Path(sys.argv[1])/'app-data';dest.mkdir(mode=0o700)
for file in root.iterdir():
    if file.is_file() and file.name!='native-index.sqlite' and not file.name.endswith(('-wal','-shm')):shutil.copy2(file,dest/file.name)
index=root/'native-index.sqlite'
if index.exists():
    with sqlite3.connect(index) as src,sqlite3.connect(dest/'native-index.sqlite') as target:src.backup(target)
PY
git fetch origin main
git checkout --detach origin/main
python3 deploy/upgrade_env.py
docker compose -p camerahome -f deploy/native.compose.yaml build
docker compose -p camerahome -f deploy/native.compose.yaml run --rm --no-deps -v /opt/camerahome/tests:/tests:ro -v /opt/camerahome/scripts:/scripts:ro -v /opt/camerahome/web:/web:ro -v /opt/camerahome/deploy:/deploy:ro engine python -m unittest discover -s /tests -v
docker compose -p camerahome -f deploy/native.compose.yaml run --rm --no-deps engine python service.py --prepare
install -m 644 deploy/camerahome-lan.service deploy/camerahome-lan.timer deploy/camerahome-purge.service deploy/camerahome-purge.path /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now camerahome-lan.timer camerahome-purge.path
docker compose -p camerahome -f deploy/native.compose.yaml up -d --no-build
python3 deploy/healthcheck.py
echo "Đã cập nhật. Bản sao cấu hình/chỉ mục riêng: $backup"
echo "Ảnh trước cập nhật: camerahome-camerahome:before-$stamp và camerahome-engine:before-$stamp"
