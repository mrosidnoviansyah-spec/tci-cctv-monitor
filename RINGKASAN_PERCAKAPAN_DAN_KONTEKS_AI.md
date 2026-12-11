# Ringkasan Percakapan & Konteks Lanjutan AI — TCI All-Branch CCTV Monitor

> **Cara Melanjutkan Percakapan Ini di Komputer Lain (Antigravity / AI Editor):**
> 1. Ekstrak folder `cctv-monitor-tci` di komputer baru (misal di Server Kantor / PC 24 Jam).
> 2. Buka folder `cctv-monitor-tci` sebagai **Active Workspace** di Antigravity.
> 3. Buka chat baru dan ketik:
>    *"Tolong baca file `RINGKASAN_PERCAKAPAN_DAN_KONTEKS_AI.md` dan `PANDUAN_PENGGUNAAN.md` untuk memahami konteks percakapan dan sistem monitoring CCTV TCI yang sudah dibangun sebelumnya, lalu bantu saya melanjutkan."*
> 4. Transkrip lengkap percakapan asli juga tersimpan di folder `riwayat_percakapan/`.

---

## 1. Latar Belakang & Tujuan Sistem
- **Kebutuhan Pengguna:** Otomatisasi pengecekan harian **280 kamera CCTV di 14 lokasi cabang TCI** (100% merk **Hikvision** yang terhubung ke **1 akun Hik-Connect Cloud**) tanpa harus mengecek 1-per-1 setiap pagi, menghasilkan format teks laporan harian **Defect List CCTV TCI All Branch** (`TEMUAN`, `CCTV PENDING`, `SELESAI`, `RECAP`), bisa diakses **online oleh seluruh tim**, serta dapat dikirim otomatis ke **Grup WhatsApp** dari **Server Kantor / PC Windows 24 Jam**.

---

## 2. Arsitektur & File Utama di Folder `cctv-monitor-tci`
- `app.py` — Web Server Dual-Stack (IPv6 + IPv4) berbasis `ThreadingHTTPServer` di **port `8787`** (dipilih `8787` karena port `8090` di PC Hikvision dipakai oleh servis latar belakang `nginx` milik iVMS-4200/WebComponents), dilengkapi:
  - Penjadwal otomatis harian (`daily_scheduler_worker`, default jam `07:30`).
  - Proteksi Login **Kode Akses Tim** (`tci_session` cookie bertanda tangan HMAC, default kode akses: `tci2026`).
  - Sensor otomatis (`********`) untuk seluruh password Hik-Connect & token WhatsApp di API agar aman saat diakses online oleh tim.
  - Pengelola **Cloudflare Tunnel (`cloudflared.exe`)** terintegrasi (`--online`) untuk menghasilkan link publik HTTPS gratis (`https://*.trycloudflare.com`).
- `checkers.py` — Mesin pengecek status kamera:
  - **Hik-Connect Cloud P2P (`hikconnect` v3.5+):** Memperbaiki bug *pagination* pada server regional Asia Tenggara (`apiisgp.hik-connect.com`) yang membatasi 8 NVR per respons dengan memakai `offset += len(batch)` sehingga ke-15 NVR terbaca utuh dalam ~1,2 detik.
  - **Filter Otomatis Slot Kosong (`signalStatus != 2`):** Mengabaikan slot channel NVR yang tidak dipasangi kamera (`signalStatus == 2`) sehingga penomoran `cam1`..`camN` sama persis 100% dengan urutan kotak kamera di aplikasi HP Hik-Connect.
  - **Smart Auto-Matcher (`smart_auto_match_and_apply`):** Mencocokkan otomatis seluruh NVR di 1 akun Hik-Connect ke 14 cabang TCI tanpa input SN manual.
  - **Cadangan Lokal:** Mendukung Hikvision ISAPI (`HTTPDigestAuth`) dan `branch_agent.py`.
- `database.py` & `data/cctv_tci.db` — Database SQLite berisi konfigurasi, akun yang sudah tersimpan, pemetaan 14 Serial Number NVR cabang TCI, serta riwayat tanggal awal mati (`offline_since`) sejak Oktober–Desember 2026 agar status `TEMUAN` vs `CCTV PENDING` vs `SELESAI` terklasifikasi akurat setiap pergantian hari.
- `report_formatter.py` — Generator teks laporan WhatsApp sesuai format baku TCI + perhitungan `RECAP` otomatis bebas salah hitung.
- `whatsapp_sender.py` — Pengirim laporan otomatis ke Grup WhatsApp via **Fonnte API**, **WAHA Self-Hosted (Docker)**, atau **Custom Webhook**, lengkap dengan penarik daftar ID Grup WA (`@g.us`).
- `static/index.html` — Antarmuka Web Dashboard lengkap (Monitoring, Auto-Sync Hik-Connect, Pengaturan Jadwal/WA/Password Tim, Log Riwayat, dan Bar Bagikan Link Online Tim).
- `install_and_run.bat` & `register_autostart_windows.bat` — Skrip 1-klik instalasi, *runner* online, dan pendaftaran Auto-Start di Windows Task Scheduler.

---

## 3. Daftar 14 Cabang TCI & Serial Number NVR yang Sudah Terpetakan di Database
1. `PLB JKT JL DENPASAR` -> `AX5328456` (30 Cam)
2. `TPP JKT JL DENPASAR` -> `K09718279` (16 Cam)
3. `PLB CAKUNG` (*JKT Yard Cakung*) -> `FS3785832` (26 Cam)
4. `PLB MARUNDA MAKMUR` -> `AX5281397` (32 Cam)
5. `GU MARUNDA MAKMUR` -> `J70433213` (16 Cam)
6. `GUDANG SHANTUI` -> `GQ8438896` (8 Cam)
7. `WAREHOUSE MM` -> `AX5328990` (32 Cam)
8. `MEDAN I` (*PLB MEDAN I*) -> `FM9839924` (24 Cam)
9. `MEDAN II` (*PLB MEDAN II*) -> `G10992791` (16 Cam)
10. `PLB GRESIK` -> `AD6914798` (27 Cam)
11. `GU GRESIK` -> `AA6933684` (7 Cam)
12. `PKR` -> `FN6734941` (14 Cam)
13. `MOROWALI` -> `FH6832894` (22 Cam)
14. `BALIKPAPAN` -> `GG7313414` (10 Cam)
*(Terdapat pula NVR ke-15 di akun Hik-Connect: `MM` dengan SN `GE4174926` — 14 kamera, yang bisa ditambahkan sewaktu-waktu lewat tombol `+ Buat Lokasi Baru` di tab Pemetaan NVR).*

---

## 4. Cara Menjalankan di Komputer Baru
1. Pastikan komputer baru memiliki **Python 3.10+** (centang *"Add Python to PATH"* saat instalasi Python).
2. Ekstrak seluruh isi ZIP, buka folder `cctv-monitor-tci`, lalu klik dua kali **`install_and_run.bat`**.
3. Dashboard langsung terbuka di `http://localhost:8787` beserta **Link Online HTTPS Tim** di bagian paling atas halaman.
4. Untuk menyala otomatis 24 jam setiap Windows hidup, klik kanan **`register_autostart_windows.bat`** -> **Run as Administrator**.
