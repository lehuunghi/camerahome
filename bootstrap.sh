#!/usr/bin/env bash
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Chạy bằng sudo/root.' >&2; exit 1; }
command -v apt-get >/dev/null || { echo 'Cần Ubuntu/Debian.' >&2; exit 1; }
apt-get update
apt-get install -y git ca-certificates
if [[ ! -d /opt/camerahome/.git ]]; then
  if [[ -e /opt/camerahome ]]; then echo '/opt/camerahome đã tồn tại. Kiểm tra thư mục, không tự ghi đè.' >&2; exit 1; fi
  git clone https://github.com/lehuunghi/camerahome.git /opt/camerahome
fi
exec bash /opt/camerahome/install.sh "$@"
