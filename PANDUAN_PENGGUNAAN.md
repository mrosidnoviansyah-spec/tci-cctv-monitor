# Panduan Setup Sistem Otomatis Pengecekan CCTV TCI (14 Lokasi / Semua Cabang)

Sistem ini dirancang khusus untuk **TCI (Full Hikvision via Hik-Connect Cloud)** yang dijalankan di **Server Kantor / PC 24 Jam** dan mengirim laporan **Defect List CCTV** otomatis setiap pagi ke **Grup WhatsApp**.

---

## 1. Cara Menjalankan di Server Kantor / PC 24 Jam

1. Copy seluruh folder `cctv-monitor-tci` ke Server Kantor / PC Windows yang menyala 24 jam (pastikan sudah terpasang **Python 3.10+**).
2. Klik dua kali file **`install_and_run.bat`**.
   - Script otomatis menginstal library `hikconnect` dan membuka **Web Dashboard** di `http://localhost:8787` (bisa juga dibuka dari laptop lain satu jaringan kantor lewat `http://IP_SERVER_KANTOR:8787`).
3. Agar server otomatis jalan kembali jika PC restart/mati lampu, klik kanan **`register_autostart_windows.bat`** -> **Run as Administrator**.

---

## 2. Menghubungkan Akun Hik-Connect (Tanpa Cek 1-per-1 Lagi)

> **Rekomendasi Terbaik (Penting):**
> Buat **1 akun Hik-Connect khusus monitoring** menggunakan **Email** (misal `monitoring.cctv@tci.co.id`, jangan aktifkan OTP SMS 2FA).
> Lalu dari aplikasi Hik-Connect utama Anda di HP, masuk ke menu **Share Device (Bagikan Perangkat)** dan bagikan semua NVR cabang (akses *Live View* saja) ke akun email tersebut.
> **Manfaatnya:** Akun Hik-Connect di HP pribadi Anda tidak akan pernah ter-*logout* saat server mengecek semua cabang setiap pagi.

### Langkah Pemetaan NVR (Hanya Sekali di Awal):
1. Buka Web Dashboard (`http://localhost:8787`) -> klik tab **⚙️ Pengaturan Akun, Jadwal & Grup WA**.
2. Isi **Username/Email** dan **Password** Hik-Connect, pilih server regional **Asia Tenggara / Indonesia (`apiisgp.hik-connect.com`)**, lalu klik **Simpan Semua Pengaturan**.
3. Pindah ke tab **🔗 Pemetaan NVR Hik-Connect (14 Cabang)** -> klik tombol **🔍 Tarik Daftar NVR dari Hik-Connect**.
4. Sistem akan menampilkan seluruh NVR Hikvision beserta **Serial Number (9 karakter)** dan jumlah channelnya. Pilih nama cabang TCI di sebelahnya lalu klik **Pasangkan**.
5. Untuk NVR 32-channel yang kameranya tidak terpasang penuh (misal **PLB Gresik 27 Camera** atau **PLB Jkt Jl. Denpasar 30 Camera**), klik tombol **Edit / Pasang SN** pada cabang tersebut dan pastikan kolom **Daftar Nomor Channel Aktif** sesuai (contoh: `1-27` atau `1-20, 22-28`) supaya slot NVR yang memang kosong tidak ikut terhitung offline.

---

## 3. Menghubungkan Pengiriman Otomatis ke Grup WhatsApp

Karena API resmi Meta WhatsApp Cloud tidak mengizinkan bot mengirim pesan ke **Grup WhatsApp internal**, sistem ini menyediakan 2 opsi paling stabil untuk Grup WA kantor:

### Opsi A — Menggunakan Fonnte (Paling Praktis, Tanpa Ribet)
1. Daftar di `https://fonnte.com`, hubungkan nomor WA pengirim laporan (scan QR), lalu salin **Token Device**.
2. Di Web Dashboard tab **⚙️ Pengaturan**, pilih Gateway **Fonnte API**, tempel **Token**, lalu klik tombol **📋 Pilih Grup**.
3. Pilih nama Grup WhatsApp TCI Anda dari daftar dropdown (ID grup berformat `120363xxxx@g.us` akan terisi otomatis).
4. Klik **🧪 Kirim Pesan Tes WA** untuk memastikan pesan masuk ke grup.

### Opsi B — Menggunakan WAHA Self-Hosted (100% Gratis di Server Kantor)
1. Jika di server kantor ada Docker, jalankan container WAHA:
   ```powershell
   docker run -d --restart=always -p 3000:3000 --name waha devlikeapro/waha
   ```
2. Buka `http://localhost:3000/dashboard`, scan QR WhatsApp menggunakan nomor khusus bot laporan kantor.
3. Di Web Dashboard CCTV TCI tab **⚙️ Pengaturan**, pilih **WAHA Self-Hosted**, klik **📋 Pilih Grup**, lalu klik **Simpan Semua Pengaturan**.

---

## 4. Akses Online untuk Seluruh Tim (Dari HP / Luar Kantor / Cabang)

Sistem ini sudah dilengkapi **Portal Online HTTPS Gratis (Cloudflare Tunnel)** dan **Proteksi Login Kode Akses Tim**:

1. Saat dijalankan lewat **`install_and_run.bat`**, server otomatis membuka:
   - **Link Lokal Server:** `http://localhost:8787`
   - **Link WiFi / LAN Kantor (Tetap):** `http://IP_SERVER_KANTOR:8787`
   - **Link Internet Publik HTTPS (Bisa dibuka tim dari HP / luar kota tanpa VPN):** `https://xxxxx.trycloudflare.com` (otomatis tampil di kotak hijau paling atas dashboard!).
2. Klik tombol **📋 Copy Link + Password Tim** di bagian atas dashboard untuk membagikan link beserta **Kode Akses Tim** ke rekan satu tim Anda.
3. **Keamanan Terjamin:**
   - Siapa pun yang membuka link publik dari luar wajib memasukkan **Kode Akses Tim** (bawaan: `tci2026`, bisa Anda ganti kapan saja di tab **⚙️ Pengaturan $\rightarrow$ Keamanan Akses Online Tim**).
   - Password akun Hik-Connect dan Token WhatsApp **disensor penuh (`********`)** di sisi server sehingga tidak pernah bisa dilihat oleh pengunjung browser mana pun.
4. *(Opsional — Jika ingin nama domain tetap permanen seperti `https://cctv.namaperusahaan.com`)*: Anda dapat mendaftarkan *Named Tunnel* gratis di dashboard Cloudflare Zero Trust lalu menjalankan `cloudflared.exe service install <TOKEN>`.

---

## 5. Cara Kerja Otomatisasi Setiap Pagi

- Begitu jam di server menunjukkan waktu jadwal (misal **`07:30`**):
  1. Server menarik status *signal* semua channel kamera dari seluruh NVR cabang secara paralel (selesai dalam **±5–10 detik**).
  2. Kamera yang kemarin `ON` dan pagi ini `OFF` otomatis masuk ke **`TEMUAN :`** dengan tanggal hari ini.
  3. Kamera yang sudah mati dari hari-hari sebelumnya otomatis tetap di **`CCTV PENDING :`** dengan **tanggal awal mati tetap terjaga** (data histori per `09-12-2026` sudah dimasukkan ke database awal sehingga tidak ter-reset!).
  4. Kamera pending yang pagi ini sudah kembali menyala otomatis masuk ke **`SELESAI :`**.
  5. Bagian **`RECAP :`** menghitung jumlah `ON` dan `OFF` tiap cabang secara otomatis 100% akurat.
  6. Laporan langsung terkirim otomatis ke **Grup WhatsApp**.
