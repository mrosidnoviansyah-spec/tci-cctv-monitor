#!/usr/bin/env bash
# =============================================================================
# TCI CCTV Monitor - 1-Command Cloud VPS Deploy Script (Ubuntu / Debian)
# Cocok untuk: Oracle Cloud Always Free, IDCloudHost, Biznet Gio, Hetzner, Vultr, DO
# Jalankan di VPS Linux:
#   chmod +x deploy_vps_ubuntu.sh && sudo ./deploy_vps_ubuntu.sh
# =============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "================================================================="
echo "  DEPLOY TCI CCTV MONITOR 24/7 (CLOUD VPS DOCKER)"
echo "================================================================="

if ! command -v docker >/dev/null 2>&1; then
    echo "[1/4] Menginstall Docker Engine..."
    curl -fsSL https://get.docker.com | sh
    systemctl enable --now docker
else
    echo "[1/4] Docker sudah terpasang."
fi

if ! docker compose version >/dev/null 2>&1; then
    echo "[1b] Menginstall Docker Compose plugin..."
    apt-get update && apt-get install -y docker-compose-plugin
fi

mkdir -p "$APP_DIR/data"

if [ ! -f "$APP_DIR/.env" ]; then
    echo "[2/4] Membuat file .env awal..."
    RAND_SECRET="$(openssl rand -hex 32 2>/dev/null || python3 -c 'import secrets; print(secrets.token_hex(32))')"
    cat > "$APP_DIR/.env" <<EOF
TZ=Asia/Jakarta
HOST=0.0.0.0
PORT=8787
TCI_DATA_DIR=/app/data
TCI_COOKIE_SECRET=$RAND_SECRET
EOF
    echo "      File .env dibuat. Anda dapat mengeditnya jika perlu."
else
    echo "[2/4] File .env sudah ada, dipertahankan."
fi

echo "[3/4] Membangun & menjalankan container 24/7 (restart: unless-stopped)..."
docker compose up -d --build

echo "[4/4] Memverifikasi healthcheck lokal..."
for i in $(seq 1 20); do
    if curl -fsS http://127.0.0.1:8787/health >/dev/null 2>&1; then
        echo ""
        echo "================================================================="
        echo "  SUKSES! TCI CCTV MONITOR CLOUD 24/7 SUDAH AKTIF!"
        echo "================================================================="
        PUB_IP="$(curl -fsS --max-time 4 https://api.ipify.org 2>/dev/null || echo 'IP_VPS_ANDA')"
        echo "  Akses HTTP     : http://${PUB_IP}:8787"
        echo "  Cek Log        : docker compose logs -f"
        echo "  Update Kode    : git pull && docker compose up -d --build"
        echo ""
        echo "  Langkah lanjut :"
        echo "  1. Pastikan port TCP 8787 dibuka di Firewall / Security List VPS."
        echo "  2. Login Dashboard -> tab Pengaturan -> Restore Backup Database (.db)"
        echo "     agar seluruh 15 cabang & histori langsung pindah!"
        echo "  3. Untuk HTTPS permanen gratis, arahkan domain/Caddy atau Cloudflare ke port 8787."
        echo "================================================================="
        exit 0
    fi
    sleep 1
done

echo "[PERINGATAN] Container belum merespons /health. Cek log dengan: docker compose logs --tail 50"
exit 1
