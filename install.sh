#!/usr/bin/env bash
# Run from a checkout at /opt/camerahome. Does not replace an aaPanel vhost.
set -euo pipefail
umask 077
if [[ ${1:-} == --help ]]; then
  echo 'sudo bash install.sh --domain camera.example.com [--subnet 192.168.88] [--port 8180] [--no-model] [--password-stdin]'
  exit 0
fi
[[ $EUID == 0 ]] || { echo 'Chạy bằng sudo hoặc root.' >&2; exit 1; }
cd "$(dirname "$(readlink -f "$0")")"
[[ $PWD == /opt/camerahome ]] || { echo 'Đặt mã nguồn tại /opt/camerahome trước khi cài.' >&2; exit 1; }
command -v apt-get >/dev/null || { echo 'Bộ cài hỗ trợ Ubuntu/Debian dùng systemd.' >&2; exit 1; }
command -v systemctl >/dev/null || { echo 'Máy cần systemd.' >&2; exit 1; }
# Validate CLI before installing packages; setup.py validates all values before writing.
setup_args=(); model=yes
while (($#)); do
  case "$1" in
    --domain|--subnet|--port) (($#>=2)) || exit 2; setup_args+=("$1" "$2"); shift 2;;
    --password-stdin) setup_args+=("$1"); shift;;
    --no-model) model=no; shift;;
    *) echo "Tham số không hợp lệ: $1" >&2; exit 2;;
  esac
done
apt-get update
apt-get install -y ca-certificates curl git openssl python3 iproute2
if ! command -v docker >/dev/null; then
  tmp=$(mktemp); trap 'rm -f "$tmp"' EXIT
  curl --fail --location --proto '=https' --tlsv1.2 https://get.docker.com -o "$tmp"
  sh "$tmp"
fi
if ! docker compose version >/dev/null 2>&1; then
  apt-get install -y docker-compose-plugin || apt-get install -y docker-compose-v2
fi
systemctl enable --now docker
# Do not silently migrate a running legacy Frigate deployment.
if [[ ! -f /opt/camerahome-data/native-enabled ]] && docker ps --format '{{.Names}}' | grep -qx frigate; then
  echo 'Phát hiện Frigate đang chạy: cần lập kế hoạch chuyển đổi trước, không ghi đè cấu hình.' >&2; exit 1
fi
python3 deploy/setup.py "${setup_args[@]}"
if [[ $model == yes ]]; then python3 deploy/download-model.py; fi
docker network inspect camera_backend >/dev/null 2>&1 || docker network create camera_backend
# Pin the registry-resolved digest on first install. Retain an existing pin on reruns.
if ! grep -q '^GO2RTC_IMAGE=' deploy/.env; then
  docker pull alexxit/go2rtc:latest
  printf 'GO2RTC_IMAGE=%s\n' "$(docker image inspect alexxit/go2rtc:latest --format '{{index .RepoDigests 0}}')" >> deploy/.env
fi
docker compose -p camerahome -f deploy/native.compose.yaml build
docker compose -p camerahome -f deploy/native.compose.yaml run --rm --no-deps engine python service.py --prepare
install -m 644 deploy/camerahome-lan.service deploy/camerahome-lan.timer deploy/camerahome-purge.service deploy/camerahome-purge.path /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now camerahome-lan.timer camerahome-purge.path
docker compose -p camerahome -f deploy/native.compose.yaml up -d --no-build
python3 deploy/healthcheck.py
echo 'Đã cài 3 dịch vụ. Đăng nhập admin qua tên miền HTTPS sau khi cấu hình aaPanel.'
echo 'Mẫu reverse proxy: /opt/camerahome-data/aapanel-proxy.conf'
echo 'Hướng dẫn: /opt/camerahome/docs/CAI-DAT-VA-SU-DUNG.md'
