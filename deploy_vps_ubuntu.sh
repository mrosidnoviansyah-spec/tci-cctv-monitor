#!/usr/bin/env bash
# =============================================================================
# TCI CCTV Monitor - 1-Command Cloud VPS Deploy Script (Oracle Cloud / Ubuntu)
# Fitur khusus Oracle Cloud Always Free:
#   - Otomatis membuat 2 GB Swapfile (agar lancar di VM.Standard.E2.1.Micro 1 GB RAM)
#   - Otomatis membuka port 80, 443, 8787 di iptables bawaan Ubuntu Oracle + persist
#   - Otomatis memasang Docker & menjalankan container 24/7 (restart: unless-stopped)
#   - Otomatis memasang HTTPS permanen GRATIS via Caddy + <IP>.sslip.io (atau domain Anda)
#
# Cara jalankan di VPS Ubuntu:
#   chmod +x deploy_vps_ubuntu.sh && sudo ./deploy_vps_ubuntu.sh
# =============================================================================
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

echo "================================================================="
echo "  DEPLOY TCI CCTV MONITOR 24/7 — ORACLE CLOUD / VPS UBUNTU"
echo "================================================================="

# 1. Buat Swap 2 GB jika RAM < 2 GB dan belum ada swap
TOTAL_RAM_MB="$(free -m | awk '/^Mem:/{print $2}')"
SWAP_MB="$(free -m | awk '/^Swap:/{print $2}')"
if [ "${TOTAL_RAM_MB:-2048}" -lt 2048 ] && [ "${SWAP_MB:-0}" -lt 512 ] && [ ! -f /swapfile ]; then
    echo "[1/6] RAM ${TOTAL_RAM_MB} MB terdeteksi -> membuat 2 GB Swapfile agar stabil..."
    fallocate -l 2G /swapfile 2>/dev/null || dd if=/dev/zero of=/swapfile bs=1M count=2048
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
else
    echo "[1/6] RAM (${TOTAL_RAM_MB} MB) & Swap (${SWAP_MB} MB) sudah memadai."
fi

# 2. Buka port 80, 443, 8787 di iptables bawaan Oracle Ubuntu
echo "[2/6] Membuka port firewall lokal (80, 443, 8787)..."
for p in 80 443 8787; do
    iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null || iptables -I INPUT 6 -p tcp --dport "$p" -j ACCEPT 2>/dev/null || true
done
if command -v netfilter-persistent >/dev/null 2>&1; then
    netfilter-persistent save >/dev/null 2>&1 || true
fi
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow 80/tcp >/dev/null 2>&1 || true
    ufw allow 443/tcp >/dev/null 2>&1 || true
    ufw allow 8787/tcp >/dev/null 2>&1 || true
fi

# 3. Install Docker & Docker Compose
if ! command -v docker >/dev/null 2>&1; then
    echo "[3/6] Menginstall Docker Engine..."
    curl -fsSL https://get.docker.com | sh
    systemctl enable --now docker
else
    echo "[3/6] Docker sudah terpasang."
fi

if ! docker compose version >/dev/null 2>&1; then
    apt-get update && apt-get install -y docker-compose-plugin
fi

# 4. Siapkan .env & folder data permanen
mkdir -p "$APP_DIR/data"
PUB_IP="$(curl -fsS --max-time 5 https://api.ipify.org 2>/dev/null || echo '')"
DEFAULT_DOMAIN=""
if [ -n "$PUB_IP" ]; then
    DEFAULT_DOMAIN="${PUB_IP//./-}.sslip.io"
fi

PUBLIC_HOST="${TCI_DOMAIN:-$DEFAULT_DOMAIN}"
PUBLIC_URL_VAL=""
if [ -n "$PUBLIC_HOST" ]; then
    PUBLIC_URL_VAL="https://${PUBLIC_HOST}"
fi

if [ ! -f "$APP_DIR/.env" ]; then
    echo "[4/6] Membuat file .env..."
    RAND_SECRET="$(openssl rand -hex 32 2>/dev/null || python3 -c 'import secrets; print(secrets.token_hex(32))')"
    cat > "$APP_DIR/.env" <<EOF
TZ=Asia/Jakarta
HOST=0.0.0.0
PORT=8787
TCI_DATA_DIR=/app/data
TCI_COOKIE_SECRET=$RAND_SECRET
PUBLIC_BASE_URL=$PUBLIC_URL_VAL
EOF
else
    echo "[4/6] File .env sudah ada, dipertahankan."
fi

# 5. Build & Jalankan Container TCI CCTV Monitor
echo "[5/6] Membangun & menjalankan container TCI CCTV Monitor 24/7..."
docker compose up -d --build

# 6. Pasang Caddy untuk HTTPS Permanen Otomatis (Let's Encrypt Gratis)
if [ -n "$PUBLIC_HOST" ]; then
    echo "[6/6] Memasang Caddy HTTPS otomatis untuk https://${PUBLIC_HOST} ..."
    if ! command -v caddy >/dev/null 2>&1; then
        apt-get update -y >/dev/null 2>&1
        apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl >/dev/null 2>&1
        curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg --yes 2>/dev/null || true
        curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list 2>/dev/null || true
        apt-get update -y >/dev/null 2>&1 && apt-get install -y caddy >/dev/null 2>&1 || true
    fi
    if command -v caddy >/dev/null 2>&1; then
        cat > /etc/caddy/Caddyfile <<EOF
${PUBLIC_HOST} {
    reverse_proxy 127.0.0.1:8787
}
EOF
        systemctl enable --now caddy >/dev/null 2>&1 || true
        systemctl reload caddy >/dev/null 2>&1 || systemctl restart caddy >/dev/null 2>&1 || true
    fi
fi

echo "Menunggu server siap di http://127.0.0.1:8787/health ..."
for i in $(seq 1 25); do
    if curl -fsS http://127.0.0.1:8787/health >/dev/null 2>&1; then
        echo ""
        echo "================================================================="
        echo "  SUKSES! TCI CCTV MONITOR CLOUD 24/7 SUDAH ONLINE!"
        echo "================================================================="
        if [ -n "$PUBLIC_HOST" ]; then
            echo "  URL HTTPS PERMANEN : https://${PUBLIC_HOST}"
        fi
        if [ -n "$PUB_IP" ]; then
            echo "  URL HTTP Langsung  : http://${PUB_IP}:8787"
        fi
        echo "  Login Default      : tci2026 (atau kode akses dari backup .db)"
        echo ""
        echo "  PASTIKAN di Oracle Cloud -> Subnet -> Security List (Ingress Rules):"
        echo "    TCP Port 80, 443, dan 8787 sudah dibuka untuk Source CIDR 0.0.0.0/0"
        echo ""
        echo "  Langkah terakhir di browser:"
        echo "    1. Buka URL HTTPS di atas -> login -> tab Pengaturan"
        echo "    2. Klik 'Restore / Impor Database (.db)' -> upload cctv_tci_siap_cloud_2026-12-11.db"
        echo "    3. Scan QR Python Neonize sekali -> selesai! PC lokal boleh dimatikan."
        echo "================================================================="
        exit 0
    fi
    sleep 1
done

echo "[PERINGATAN] Container belum merespons /health. Cek: docker compose logs --tail 50"
exit 1
