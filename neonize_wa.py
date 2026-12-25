"""
Self-Hosted 100% Free Local WhatsApp Multi-Device Engine via Python `neonize` (whatsmeow).
Zero external gateway quota, zero browser required, persistent SQLite session in `data/wa_neonize.sqlite3`.
Supports:
  - Live QR Code PNG generation (base64 data URI) directly for Dashboard scanning
  - Auto-reconnect on 24/7 server restart once linked
  - Listing joined WhatsApp Groups (`120363xxxx@g.us`)
  - Sending messages to Group JIDs or phone numbers
"""

from __future__ import annotations

import base64
from datetime import datetime
import io
import logging
import os
import re
import threading
from typing import Any, Dict, List, Optional, Tuple

from database import DATA_DIR

logger = logging.getLogger("tci_cctv.neonize")

try:
    from neonize.client import NewClient
    from neonize.events import ConnectedEv, DisconnectedEv, LoggedOutEv, PairStatusEv
    from neonize.utils import build_jid
    import qrcode

    NEONIZE_AVAILABLE = True
    NEONIZE_IMPORT_ERROR = ""
except Exception as _imp_exc:
    NEONIZE_AVAILABLE = False
    NEONIZE_IMPORT_ERROR = str(_imp_exc)


def _qr_bytes_to_data_url(qr_data: bytes) -> str:
    qr_text = qr_data.decode("utf-8", errors="replace") if isinstance(qr_data, bytes) else str(qr_data)
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(qr_text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _parse_target_jid(raw_target: str) -> Any:
    t = raw_target.strip()
    if "@" in t:
        user_part, server_part = t.split("@", 1)
        return build_jid(user_part.strip(), server=server_part.strip())
    digits = re.sub(r"[^0-9]", "", t)
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    return build_jid(digits, server="s.whatsapp.net")


class NeonizeWAManager:
    def __init__(self, session_path: Optional[str] = None) -> None:
        self._session_path = session_path or os.path.join(DATA_DIR, "wa_neonize.sqlite3")
        self._lock = threading.Lock()
        self._client: Any = None
        self._thread: Optional[threading.Thread] = None
        self._status: str = "disconnected"  # disconnected | starting | qr_ready | connected | error
        self._qr_data_url: str = ""
        self._qr_updated_at: str = ""
        self._phone: str = ""
        self._push_name: str = ""
        self._last_error: str = ""
        self._should_run: bool = False

    def has_saved_session(self) -> bool:
        try:
            return os.path.isfile(self._session_path) and os.path.getsize(self._session_path) > 4096
        except Exception:
            return False

    def _refresh_me_locked(self, client: Any) -> None:
        try:
            me = client.get_me()
            if me and getattr(me, "JID", None) and getattr(me.JID, "User", ""):
                self._phone = str(me.JID.User)
            if me and getattr(me, "PushName", ""):
                self._push_name = str(me.PushName)
        except Exception:
            pass

    def _build_client(self) -> Any:
        os.makedirs(os.path.dirname(self._session_path), exist_ok=True)
        client = NewClient(self._session_path)

        @client.event.qr
        def on_qr(_c: Any, qr_bytes: bytes) -> None:
            try:
                data_url = _qr_bytes_to_data_url(qr_bytes)
                with self._lock:
                    self._qr_data_url = data_url
                    self._qr_updated_at = datetime.now().strftime("%H:%M:%S")
                    self._status = "qr_ready"
                    self._last_error = ""
                logger.info("Neonize WA: QR Code baru siap di-scan di Dashboard (%s).", self._qr_updated_at)
            except Exception as exc:
                logger.exception("Neonize WA: gagal membuat gambar QR: %s", exc)

        @client.event(PairStatusEv)
        def on_pair(c: Any, ev: Any) -> None:
            user_id = ""
            try:
                if getattr(ev, "ID", None) and getattr(ev.ID, "User", ""):
                    user_id = str(ev.ID.User)
            except Exception:
                pass
            with self._lock:
                self._status = "connected"
                self._qr_data_url = ""
                self._last_error = ""
                if user_id:
                    self._phone = user_id
                self._refresh_me_locked(c)
            logger.info("Neonize WA: berhasil tertaut ke WhatsApp (%s).", self._phone or "OK")

        @client.event(ConnectedEv)
        def on_connected(c: Any, _ev: Any) -> None:
            with self._lock:
                self._status = "connected"
                self._qr_data_url = ""
                self._last_error = ""
                self._refresh_me_locked(c)
            logger.info("Neonize WA: terhubung ke server WhatsApp (%s).", self._phone or "OK")

        @client.event(DisconnectedEv)
        def on_disconnected(_c: Any, _ev: Any) -> None:
            with self._lock:
                if self._status == "connected":
                    self._status = "starting"
            logger.warning("Neonize WA: koneksi terputus sementara, menyambung ulang...")

        @client.event(LoggedOutEv)
        def on_logged_out(_c: Any, _ev: Any) -> None:
            with self._lock:
                self._status = "disconnected"
                self._qr_data_url = ""
                self._phone = ""
                self._push_name = ""
                self._last_error = "Perangkat WhatsApp di-logout dari HP. Silakan scan QR ulang."
                self._should_run = False
            logger.warning("Neonize WA: perangkat di-logout dari WhatsApp HP.")

        return client

    def start(self) -> Dict[str, Any]:
        if not NEONIZE_AVAILABLE:
            with self._lock:
                self._status = "error"
                self._last_error = f"Library neonize belum terpasang: {NEONIZE_IMPORT_ERROR}"
            return self.get_status()

        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.get_status()
            self._should_run = True
            self._status = "starting"
            self._last_error = ""
            self._qr_data_url = ""

            def _runner() -> None:
                while True:
                    with self._lock:
                        if not self._should_run:
                            break
                    try:
                        client = self._build_client()
                        with self._lock:
                            self._client = client
                        client.connect()
                    except Exception as exc:
                        logger.warning("Neonize WA loop berakhir: %s", exc)
                        with self._lock:
                            self._last_error = str(exc)
                            if self._should_run:
                                self._status = "error"
                    finally:
                        with self._lock:
                            self._client = None

                    with self._lock:
                        if not self._should_run:
                            self._status = "disconnected"
                            break
                    threading.Event().wait(5.0)

            self._thread = threading.Thread(
                target=_runner, name="tci-neonize-wa", daemon=True
            )
            self._thread.start()

        return self.get_status()

    def stop(self) -> Dict[str, Any]:
        client_ref = None
        with self._lock:
            self._should_run = False
            client_ref = self._client
            self._qr_data_url = ""
            self._status = "disconnected"
        if client_ref is not None:
            try:
                client_ref.stop()
            except Exception:
                pass
            try:
                client_ref.disconnect()
            except Exception:
                pass
        return self.get_status()

    def logout(self) -> Dict[str, Any]:
        client_ref = None
        with self._lock:
            self._should_run = False
            client_ref = self._client
            self._qr_data_url = ""
            self._phone = ""
            self._push_name = ""
            self._last_error = ""
            self._status = "disconnected"
        if client_ref is not None:
            try:
                client_ref.logout()
            except Exception:
                pass
            try:
                client_ref.stop()
            except Exception:
                pass
        # Wait briefly for SQLite handle release then remove session file so next connect shows fresh QR
        threading.Event().wait(0.8)
        for suffix in ("", "-wal", "-shm"):
            fp = self._session_path + suffix
            try:
                if os.path.isfile(fp):
                    os.remove(fp)
            except Exception:
                pass
        return self.get_status()

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            client = self._client
            status = self._status
            if client is not None and status != "connected":
                try:
                    if client.is_logged_in and client.is_connected:
                        self._status = "connected"
                        self._qr_data_url = ""
                        self._refresh_me_locked(client)
                        status = "connected"
                except Exception:
                    pass
            return {
                "available": NEONIZE_AVAILABLE,
                "status": status,
                "connected": status == "connected",
                "phone": self._phone,
                "push_name": self._push_name,
                "qr_data_url": self._qr_data_url if status == "qr_ready" else "",
                "qr_updated_at": self._qr_updated_at,
                "has_session": self.has_saved_session(),
                "error": self._last_error,
            }

    def list_groups(self) -> Tuple[bool, List[Dict[str, str]], str]:
        if not NEONIZE_AVAILABLE:
            return False, [], f"Library neonize belum terpasang: {NEONIZE_IMPORT_ERROR}"
        with self._lock:
            client = self._client
            status = self._status
        if client is None or status != "connected":
            return (
                False,
                [],
                "WhatsApp Python (Neonize) belum terhubung. Klik 'Hubungkan / Tampilkan QR' lalu scan QR di Dashboard terlebih dahulu.",
            )
        try:
            raw_groups = client.get_joined_groups() or []
            groups: List[Dict[str, str]] = []
            for g in raw_groups:
                jid_obj = getattr(g, "JID", None)
                if not jid_obj or not getattr(jid_obj, "User", ""):
                    continue
                server = getattr(jid_obj, "Server", "") or "g.us"
                gid = f"{jid_obj.User}@{server}"
                gname_obj = getattr(g, "GroupName", None)
                gname = (getattr(gname_obj, "Name", "") if gname_obj else "") or gid
                groups.append({"id": gid, "name": str(gname)})
            groups.sort(key=lambda x: x["name"].lower())
            return True, groups, f"Ditemukan {len(groups)} grup WhatsApp dari Python Neonize."
        except Exception as exc:
            return False, [], f"Gagal mengambil daftar grup Neonize: {exc}"

    def send_text(self, target: str, message: str) -> Tuple[bool, str]:
        if not NEONIZE_AVAILABLE:
            return False, f"Library neonize belum terpasang: {NEONIZE_IMPORT_ERROR}"
        targets = [t.strip() for t in str(target or "").split(",") if t.strip()]
        if not targets:
            return False, "Target ID Grup WA (misal 120363xxxx@g.us) atau nomor WA belum diisi."
        with self._lock:
            client = self._client
            status = self._status
        if client is None or status != "connected":
            return (
                False,
                "WhatsApp Python (Neonize) belum terhubung. Buka tab Pengaturan → klik Hubungkan / Scan QR terlebih dahulu.",
            )

        sent_ok: List[str] = []
        errors: List[str] = []
        for t in targets:
            try:
                jid = _parse_target_jid(t)
                client.send_message(jid, message)
                sent_ok.append(t)
            except Exception as exc:
                errors.append(f"{t}: {exc}")

        if sent_ok and not errors:
            return True, f"Terkirim via Python Neonize ke {', '.join(sent_ok)}"
        if sent_ok and errors:
            return True, f"Sebagian terkirim ({', '.join(sent_ok)}); gagal: {'; '.join(errors)}"
        return False, f"Gagal kirim via Python Neonize: {'; '.join(errors)}"


neonize_manager = NeonizeWAManager()
