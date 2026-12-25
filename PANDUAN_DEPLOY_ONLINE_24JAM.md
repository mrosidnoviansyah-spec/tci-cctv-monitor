# Panduan Website Online 24 Jam — TCI All-Branch CCTV Monitor

Aplikasi **TCI CCTV Monitor** kini telah siap berjalan **online 24 jam** melalui dua opsi sekaligus:
1. **Aktif Langsung 24/7 di PC/Server Windows ini** (Watchdog latar belakang + Auto-Start saat Windows hidup + Cloudflare Quick Tunnel HTTPS otomatis menyambung ulang jika internet putus).
2. **Paket Siap Deploy ke Cloud Hosting 24/7** (Render, Railway, atau VPS Linux dengan Docker) agar website tetap online 24 jam penuh dengan **URL tetap** meskipun PC kantor dimatikan.

---

## Bagian 1 — Mengelola Website 24 Jam di PC Windows Ini

### File Penting
- **`cek_link_online.bat`** — Klik 2x kapan saja untuk melihat status server dan **Link HTTPS Publik terbaru** (`https://*.trycloudflare.com`).
- **`data/current_online_url.txt`** — Selalu menyimpan link publik aktif terbaru secara otomatis.
- **`start_background_24x7.vbs`** — Menjalankan server + Cloudflare Tunnel di latar belakang (tanpa jendela hitam) dengan watchdog auto-restart.
- **`stop_server_24x7.bat`** — Menghentikan server 24/7 jika diperlukan.
- **`register_autostart_windows.bat`** — Mendaftarkan auto-start otomatis saat Windows login (sudah diaktifkan).

### Catatan Penting Agar PC Tetap Online 24 Jam
1. Pastikan pengaturan Power Windows diatur agar **PC tidak Sleep** (*Control Panel $\rightarrow$ Power Options $\rightarrow$ Put the computer to sleep: Never*).
2. Karena menggunakan **Cloudflare Quick Tunnel (Gratis tanpa akun)**, alamat `https://xxxxx.trycloudflare.com` akan berganti jika PC direstart atau tunnel tersambung ulang. Cek link terbaru kapan saja via **`cek_link_online.bat`** atau kotak hijau di bagian atas dashboard `http://localhost:8787`.
3. *(Opsional Upgrade Domain Permanen di PC ini)*: Jika suatu saat Anda membuat **Cloudflare Zero Trust Named Tunnel** (gratis dengan domain sendiri), cukup set environment variable `CLOUDFLARE_TUNNEL_TOKEN` dan `CLOUDFLARE_PUBLIC_URL`, maka alamat website tidak akan pernah berubah.

---

## Bagian 2 — Deploy ke Cloud Hosting 24/7 (URL Permanen, Tanpa PC Kantor Menyala)

Semua file konfigurasi cloud sudah disiapkan di folder `cctv-monitor-tci/`:
- `Dockerfile` & `.dockerignore` (Python 3.12, zona waktu `Asia/Jakarta` WIB, healthcheck `/health`)
- `docker-compose.yml` (untuk VPS Linux)
- `render.yaml` (untuk Render.com)
- `railway.json` & `Procfile` (untuk Railway / Koyeb)
- `.gitignore` (melindungi `data/cctv_tci.db` & rahasia agar **tidak ikut ter-upload** ke GitHub)

### Opsi A — Deploy di Render.com (Paling Mudah via GitHub)
1. Buat repository **Private** di GitHub, lalu push isi folder `cctv-monitor-tci/` (`.gitignore` sudah otomatis mengecualikan database & binary lokal).
2. Buka `https://dashboard.render.com` $\rightarrow$ **New +** $\rightarrow$ **Blueprint**, pilih repo Anda.
3. Render akan otomatis membaca `render.yaml`, membuat Persistent Disk (`/var/data` agar riwayat kamera tidak hilang saat restart), dan meminta pengisian Environment Variables:
   - `TCI_TEAM_ACCESS_CODE`: Kode login tim (misal `tci2026` atau kode rahasia baru)
   - `TCI_HIK_USERNAME`: Email / username akun Hik-Connect
   - `TCI_HIK_PASSWORD`: Password akun Hik-Connect
   - `TCI_FONNTE_TOKEN` & `TCI_FONNTE_TARGET` *(opsional, bisa juga diisi dari tab Pengaturan di web)*
4. Setelah deploy selesai, website langsung aktif 24 jam di URL permanen `https://tci-cctv-monitor.onrender.com`!
5. Masuk ke tab **Pemetaan NVR Hik-Connect** dan klik **Auto-Sync** sekali untuk menyinkronkan semua 14 cabang.

### Opsi B — Deploy di Railway.app
1. Push folder `cctv-monitor-tci/` ke GitHub Private repo.
2. Di `https://railway.app`, pilih **New Project $\rightarrow$ Deploy from GitHub repo**.
3. Railway otomatis mendeteksi `Dockerfile` dan `railway.json`.
4. Tambahkan **Volume** dan mount ke `/app/data` agar database SQLite permanen.
5. Tambahkan Variables: `TZ=Asia/Jakarta`, `TCI_DATA_DIR=/app/data`, `TCI_COOKIE_SECRET=<string-acak>`, serta opsional `TCI_TEAM_ACCESS_CODE`, `TCI_HIK_USERNAME`, `TCI_HIK_PASSWORD`.
6. Klik **Generate Domain** di tab Settings $\rightarrow$ Networking untuk mendapatkan URL HTTPS permanen 24 jam.

### Opsi C — Deploy di VPS Linux (Ubuntu/Debian) dengan Docker
1. Salin folder `cctv-monitor-tci/` ke VPS (boleh sekalian salin `data/cctv_tci.db` via SFTP agar seluruh akun & histori langsung terbawa!).
2. Jalankan di VPS:
   ```bash
   docker compose up -d --build
   ```
3. Website aktif 24/7 di `http://IP_VPS:8787` (atau pasang Nginx/Caddy + SSL Let's Encrypt untuk domain `https://cctv.namaperusahaan.com`).

---

## Endpoint Monitoring Uptime
Server menyediakan endpoint healthcheck ringan tanpa login:
- `GET /health` atau `GET /api/health` $\rightarrow$ `{"ok": true, "status": "healthy", "server_time": "..."}`
Cocok dipasangkan ke layanan pemantau uptime gratis seperti **UptimeRobot** agar Anda mendapat notifikasi jika server down.
