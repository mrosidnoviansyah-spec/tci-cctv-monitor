"""
Main 24/7 Web Server, Automated Daily Scheduler & Secure Team Online Portal
for TCI All-Branch CCTV Monitor.

Features:
  - Dual-Stack IPv6 + IPv4 HTTP server (port 8787, zero conflict with Hikvision nginx 8090)
  - Built-in Team Login Gate (HMAC-signed HttpOnly cookie) for public/LAN visitors
  - Complete secret masking (Hik-Connect password & WhatsApp tokens never leave the server)
  - Built-in Cloudflare Tunnel manager (`--online` or 1-click toggle in Dashboard) for free HTTPS public access
"""

from __future__ import annotations

import argparse
import copy
from datetime import datetime
import hashlib
import hmac
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from logging.handlers import RotatingFileHandler
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv_file(env_path: str) -> None:
    """Loads key=value pairs from .env without overriding existing OS environment variables."""
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8-sig") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key.startswith("export "):
                    key = key[7:].strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                    val = val[1:-1]
                if key and key not in os.environ:
                    # On Windows, POSIX TZ values like "Asia/Jakarta" break C-runtime localtime (fall back to UTC).
                    if os.name == "nt" and key == "TZ" and "/" in val:
                        continue
                    os.environ[key] = val
    except Exception:
        pass


_load_dotenv_file(os.path.join(BASE_DIR, ".env"))

from checkers import (
    hikconnect_pool,
    run_all_branches_check_sync,
    run_all_nvr_storage_check_sync,
    run_historical_playback_check_sync,
    smart_auto_match_and_apply,
)
from database import (
    DATA_DIR,
    DB_PATH,
    apply_branch_scan_result,
    clear_check_logs,
    clear_weekly_snapshots,
    delete_branch,
    delete_check_log,
    delete_daily_branch_snapshot,
    generate_historical_archive_for_date,
    get_all_branches_with_cameras,
    get_all_device_storage,
    get_branches_for_date,
    get_recent_logs,
    get_settings,
    get_weekly_recap,
    has_archive_for_date,
    import_whatsapp_report_archive,
    init_db,
    list_archived_dates,
    manual_update_camera,
    record_check_log,
    record_daily_branch_snapshots,
    rename_region_group,
    reorder_branches,
    save_branch_config,
    save_device_storage_result,
    sync_historical_week_snapshots,
    update_settings,
    upsert_daily_branch_snapshot,
)
from email_reporter import (
    DAY_NAME_MAP,
    build_weekly_email_package,
    delete_email_attachment,
    read_custom_email_attachment,
    send_weekly_report_email,
    test_smtp_connection,
    update_email_attachment,
    upload_builtin_ss_override,
    upload_custom_email_attachment,
)
from neonize_wa import neonize_manager
from report_formatter import build_daily_report
from whatsapp_sender import list_whatsapp_groups, send_whatsapp_report

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
try:
    os.makedirs(DATA_DIR, exist_ok=True)
    _file_handler = RotatingFileHandler(
        os.path.join(DATA_DIR, "server.log"),
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    _file_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logging.getLogger().addHandler(_file_handler)
except Exception:
    pass
logger = logging.getLogger("tci_cctv.server")

STATIC_DIR = os.path.join(BASE_DIR, "static")

_SCAN_LOCK = threading.Lock()
_SERVER_BOUND_PORT = 8787
MASK = "********"


def _load_or_create_cookie_secret() -> str:
    env_secret = (os.environ.get("TCI_COOKIE_SECRET") or "").strip()
    if env_secret:
        return env_secret
    secret_file = os.path.join(DATA_DIR, ".cookie_secret")
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        if os.path.isfile(secret_file):
            val = open(secret_file, "r", encoding="utf-8").read().strip()
            if len(val) >= 32:
                return val
        val = secrets.token_hex(32)
        with open(secret_file, "w", encoding="utf-8") as f:
            f.write(val)
        return val
    except Exception:
        return secrets.token_hex(32)


_COOKIE_SECRET = _load_or_create_cookie_secret()


def get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


class OnlineTunnelManager:
    """Manages 24/7 public HTTPS access via Tailscale Funnel/Serve or Cloudflare Tunnel."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None
        self._public_url: str = ""
        self._status: str = "stopped"
        self._last_error: str = ""
        self._desired_running: bool = False
        self._local_port: int = 8787
        self._ts_monitor_started: bool = False
        self._lock = threading.Lock()

    def _get_provider(self) -> str:
        raw = (os.environ.get("TUNNEL_PROVIDER") or "").strip().lower()
        if raw in ("tailscale", "tailscale_funnel", "funnel"):
            return "tailscale_funnel"
        if raw in ("tailscale_serve", "serve"):
            return "tailscale_serve"
        if raw in ("cloudflare", "cloudflared"):
            return "cloudflare"
        if (os.environ.get("TAILSCALE_PUBLIC_URL") or "").strip():
            return "tailscale_funnel"
        return "cloudflare"

    def _find_tailscale_binary(self) -> Optional[str]:
        found = shutil.which("tailscale")
        if found:
            return found
        for candidate in (
            r"C:\Program Files\Tailscale\tailscale.exe",
            r"C:\Program Files (x86)\Tailscale\tailscale.exe",
        ):
            if os.path.isfile(candidate):
                return candidate
        return None

    def _run_tailscale_cmd(self, binary: str, args: List[str], timeout: int = 15) -> Tuple[int, str, str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.run(
                [binary, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=creationflags,
            )
            return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
        except subprocess.TimeoutExpired:
            return -1, "", "Perintah tailscale timeout."
        except Exception as exc:
            return -1, "", str(exc)

    def _query_tailscale_state(self, binary: str, local_port: int, provider: str) -> Dict[str, Any]:
        rc, out, err = self._run_tailscale_cmd(binary, ["status", "--json"], timeout=10)
        if rc != 0 or not out:
            return {
                "connected": False,
                "dns_name": "",
                "public_url": "",
                "active": False,
                "error": err or out or "Tailscale service tidak aktif.",
            }
        try:
            st = json.loads(out)
        except Exception:
            return {
                "connected": False,
                "dns_name": "",
                "public_url": "",
                "active": False,
                "error": "Gagal membaca status JSON Tailscale.",
            }

        backend = str(st.get("BackendState") or "")
        self_node = st.get("Self") or {}
        dns_name = str(self_node.get("DNSName") or "").rstrip(".")
        if backend != "Running" or not dns_name:
            return {
                "connected": False,
                "dns_name": dns_name,
                "public_url": "",
                "active": False,
                "error": f"Tailscale belum login/aktif (status: {backend or 'unknown'}). Jalankan AKTIFKAN_TAILSCALE_24JAM.bat.",
            }

        public_url = f"https://{dns_name}"
        subcmd = "funnel" if provider == "tailscale_funnel" else "serve"
        s_rc, s_out, _ = self._run_tailscale_cmd(binary, [subcmd, "status", "--json"], timeout=10)
        active = False
        if s_rc == 0 and s_out:
            try:
                cfg = json.loads(s_out)
                web = cfg.get("Web") or {}
                host_key = f"{dns_name}:443"
                host_cfg = web.get(host_key) or {}
                handlers = host_cfg.get("Handlers") or {}
                root_proxy = str((handlers.get("/") or {}).get("Proxy") or "")
                port_match = f":{local_port}" in root_proxy
                if provider == "tailscale_funnel":
                    allow_funnel = cfg.get("AllowFunnel") or {}
                    active = bool(allow_funnel.get(host_key)) and port_match
                else:
                    active = port_match
            except Exception:
                active = False

        return {
            "connected": True,
            "dns_name": dns_name,
            "public_url": public_url,
            "active": active,
            "error": "",
        }

    def _ensure_tailscale_locked(self, binary: str, local_port: int, provider: str) -> None:
        state = self._query_tailscale_state(binary, local_port, provider)
        if not state["connected"]:
            self._status = "error"
            self._public_url = (os.environ.get("TAILSCALE_PUBLIC_URL") or os.environ.get("PUBLIC_BASE_URL") or "").strip()
            self._last_error = state["error"]
            return

        public_url = state["public_url"]
        if state["active"]:
            self._public_url = public_url
            self._status = "online"
            self._last_error = ""
            self._persist_public_url(public_url)
            return

        subcmd = "funnel" if provider == "tailscale_funnel" else "serve"
        rc, out, err = self._run_tailscale_cmd(binary, [subcmd, "--bg", str(local_port)], timeout=20)
        combined = f"{out}\n{err}".strip()
        if rc == 0:
            self._public_url = public_url
            self._status = "online"
            self._last_error = ""
            self._persist_public_url(public_url)
            logger.info("===========================================================")
            logger.info("  TAILSCALE %s 24 JAM AKTIF: %s", subcmd.upper(), public_url)
            logger.info("===========================================================")
            return

        url_match = re.search(r"(https://login\.tailscale\.com/\S+)", combined)
        if url_match:
            self._last_error = f"Aktifkan Funnel di Tailscale Admin dulu: {url_match.group(1)}"
        else:
            self._last_error = (combined or f"Gagal mengaktifkan tailscale {subcmd}.")[:240]
        self._public_url = public_url
        self._status = "error"
        logger.warning("Tailscale %s belum aktif: %s", subcmd, self._last_error)

    def _start_tailscale_monitor_locked(self) -> None:
        if self._ts_monitor_started:
            return
        self._ts_monitor_started = True

        def _monitor() -> None:
            while True:
                threading.Event().wait(45.0)
                with self._lock:
                    if not self._desired_running:
                        continue
                    provider = self._get_provider()
                    if provider not in ("tailscale_funnel", "tailscale_serve"):
                        continue
                    ts_bin = self._find_tailscale_binary()
                    if not ts_bin:
                        self._status = "missing_binary"
                        self._last_error = "Tailscale belum terpasang di PC ini."
                        continue
                    self._ensure_tailscale_locked(ts_bin, self._local_port, provider)

        threading.Thread(target=_monitor, name="tailscale-monitor", daemon=True).start()

    def _find_binary(self) -> Optional[str]:
        local_exe = os.path.join(BASE_DIR, "cloudflared.exe")
        if os.path.isfile(local_exe):
            return local_exe
        found = shutil.which("cloudflared")
        if found:
            return found
        # Common winget install location on Windows
        winget_dir = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages")
        if os.path.isdir(winget_dir):
            for entry in os.listdir(winget_dir):
                if "cloudflared" in entry.lower():
                    candidate = os.path.join(winget_dir, entry, "cloudflared.exe")
                    if os.path.isfile(candidate):
                        return candidate
        prog_path = r"C:\Program Files (x86)\cloudflared\cloudflared.exe"
        if os.path.isfile(prog_path):
            return prog_path
        prog64_path = r"C:\Program Files\cloudflared\cloudflared.exe"
        if os.path.isfile(prog64_path):
            return prog64_path
        return None

    def _persist_public_url(self, url: str) -> None:
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            url_file = os.path.join(DATA_DIR, "current_online_url.txt")
            with open(url_file, "w", encoding="utf-8") as f:
                f.write(
                    f"URL={url}\n"
                    f"UPDATED_AT={datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                )
        except Exception:
            pass

    def _spawn_process_locked(self, binary: str, local_port: int) -> None:
        named_token = (os.environ.get("CLOUDFLARE_TUNNEL_TOKEN") or "").strip()
        named_public_url = (
            os.environ.get("CLOUDFLARE_PUBLIC_URL")
            or os.environ.get("PUBLIC_BASE_URL")
            or ""
        ).strip()

        if named_token:
            cmd = [binary, "tunnel", "--no-autoupdate", "run", "--token", named_token]
            self._public_url = named_public_url
        else:
            cmd = [
                binary,
                "tunnel",
                "--url",
                f"http://127.0.0.1:{local_port}",
                "--no-autoupdate",
            ]
            self._public_url = ""

        self._last_error = ""
        self._status = "starting"

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )

        proc_ref = self._proc

        def _reader() -> None:
            url_re = re.compile(r"(https://[a-zA-Z0-9\-]+\.trycloudflare\.com)")
            announced_named = False
            assert proc_ref.stdout is not None
            for line in proc_ref.stdout:
                clean_line = line.strip()
                m = url_re.search(clean_line)
                if m:
                    found_url = m.group(1)
                    with self._lock:
                        self._public_url = found_url
                        self._status = "online"
                        self._last_error = ""
                    self._persist_public_url(found_url)
                    logger.info("===========================================================")
                    logger.info("  LINK ONLINE TIM AKTIF: %s", found_url)
                    logger.info("===========================================================")
                elif named_token and "Registered tunnel connection" in clean_line:
                    with self._lock:
                        self._status = "online"
                        self._last_error = ""
                    if named_public_url:
                        self._persist_public_url(named_public_url)
                    if not announced_named:
                        announced_named = True
                        logger.info("===========================================================")
                        logger.info(
                            "  TUNNEL PERMANEN CLOUDFLARE AKTIF: %s",
                            named_public_url or "(cek hostname di Cloudflare Zero Trust)",
                        )
                        logger.info("===========================================================")
                elif "ERR" in clean_line or "failed" in clean_line.lower():
                    safe_msg = clean_line.replace(named_token, "[REDACTED]") if named_token else clean_line
                    logger.warning("cloudflared: %s", safe_msg)
                    with self._lock:
                        if self._status != "online":
                            self._last_error = safe_msg[:220]

            should_restart = False
            with self._lock:
                if self._proc is proc_ref:
                    self._proc = None
                    if self._desired_running:
                        self._status = "reconnecting"
                        self._last_error = "Koneksi Cloudflare Tunnel terputus, menyambung ulang..."
                        should_restart = True
                    else:
                        self._status = "stopped"
                        self._public_url = ""

            if should_restart:
                logger.warning("Cloudflare Tunnel berhenti tak terduga; menyambung ulang dalam 5 detik...")
                threading.Event().wait(5.0)
                with self._lock:
                    if self._desired_running and self._proc is None:
                        b = self._find_binary()
                        if b:
                            self._spawn_process_locked(b, self._local_port)

        threading.Thread(target=_reader, name="cloudflared-reader", daemon=True).start()

    def start(self, local_port: int = 8787) -> Dict[str, Any]:
        with self._lock:
            self._local_port = local_port
            self._desired_running = True
            provider = self._get_provider()
            if provider in ("tailscale_funnel", "tailscale_serve"):
                ts_bin = self._find_tailscale_binary()
                if not ts_bin:
                    self._desired_running = False
                    self._status = "missing_binary"
                    self._last_error = "Tailscale belum terpasang. Jalankan AKTIFKAN_TAILSCALE_24JAM.bat."
                    return self._build_info_locked(local_port)
                self._status = "starting"
                self._ensure_tailscale_locked(ts_bin, local_port, provider)
                self._start_tailscale_monitor_locked()
                return self._build_info_locked(local_port)

            if self._proc is not None and self._proc.poll() is None:
                return self._build_info_locked(local_port)

            binary = self._find_binary()
            if not binary:
                self._desired_running = False
                self._status = "missing_binary"
                self._last_error = "cloudflared belum ditemukan."
                return self._build_info_locked(local_port)

            self._spawn_process_locked(binary, local_port)
            return self._build_info_locked(local_port)

    def stop(self, local_port: int = 8787) -> Dict[str, Any]:
        with self._lock:
            self._desired_running = False
            provider = self._get_provider()
            if provider in ("tailscale_funnel", "tailscale_serve"):
                ts_bin = self._find_tailscale_binary()
                if ts_bin:
                    subcmd = "funnel" if provider == "tailscale_funnel" else "serve"
                    self._run_tailscale_cmd(ts_bin, [subcmd, "--https=443", "off"], timeout=10)
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=3)
                except Exception:
                    self._proc.kill()
            self._proc = None
            self._public_url = ""
            self._status = "stopped"
            return self._build_info_locked(local_port)

    def _build_info_locked(self, local_port: int = 8787) -> Dict[str, Any]:
        provider = self._get_provider()
        lan_ip = get_lan_ip()
        env_public_url = (
            os.environ.get("TAILSCALE_PUBLIC_URL")
            or os.environ.get("PUBLIC_BASE_URL")
            or os.environ.get("RENDER_EXTERNAL_URL")
            or ""
        ).strip()
        if not env_public_url:
            railway_domain = (os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "").strip()
            if railway_domain:
                env_public_url = (
                    railway_domain
                    if railway_domain.startswith(("http://", "https://"))
                    else f"https://{railway_domain}"
                )

        if provider in ("tailscale_funnel", "tailscale_serve"):
            has_ts = self._find_tailscale_binary() is not None
            ts_online = self._status == "online" and bool(self._public_url or env_public_url)
            return {
                "tunnel_running": ts_online,
                "tunnel_mode": provider,
                "tunnel_provider": provider,
                "status": self._status,
                "public_url": self._public_url or env_public_url,
                "lan_url": f"http://{lan_ip}:{local_port}",
                "has_cloudflared": has_ts,
                "has_tailscale": has_ts,
                "error": self._last_error,
            }

        running = self._proc is not None and self._proc.poll() is None
        if not running and self._status in ("online", "starting") and not self._desired_running:
            self._status = "stopped"
            self._public_url = ""
        effective_public_url = (self._public_url if running else "") or env_public_url
        is_permanent = bool((os.environ.get("CLOUDFLARE_TUNNEL_TOKEN") or "").strip())
        return {
            "tunnel_running": running,
            "tunnel_mode": "permanent" if is_permanent else "quick",
            "tunnel_provider": "cloudflare",
            "status": "online" if (env_public_url and not running) else self._status,
            "public_url": effective_public_url,
            "lan_url": f"http://{lan_ip}:{local_port}",
            "has_cloudflared": self._find_binary() is not None,
            "has_tailscale": self._find_tailscale_binary() is not None,
            "error": self._last_error,
        }

    def info(self, local_port: int = 8787) -> Dict[str, Any]:
        with self._lock:
            return self._build_info_locked(local_port)


tunnel_manager = OnlineTunnelManager()


def sanitize_settings_for_client(raw_settings: Dict[str, Any]) -> Dict[str, Any]:
    """Masks all passwords and API tokens before sending settings to the browser."""
    safe = copy.deepcopy(raw_settings)
    for acc in safe.get("hikconnect_accounts", []):
        if acc.get("password"):
            acc["password"] = MASK
    for secret_key in ("fonnte_token", "waha_api_key", "webhook_secret", "agent_api_key", "email_smtp_password"):
        if safe.get(secret_key):
            safe[secret_key] = MASK
    return safe


def merge_masked_settings(incoming: Dict[str, Any], db_path: str = DB_PATH) -> Dict[str, Any]:
    """Preserves stored secrets in DB when browser submits MASK ('********') or blank password."""
    existing = get_settings(db_path)
    merged = copy.deepcopy(incoming)

    if "hikconnect_accounts" in merged and isinstance(merged["hikconnect_accounts"], list):
        old_by_id = {
            a.get("id", "default"): a for a in existing.get("hikconnect_accounts", [])
        }
        for acc in merged["hikconnect_accounts"]:
            aid = acc.get("id", "default")
            if acc.get("password") in ("", MASK, None):
                acc["password"] = (old_by_id.get(aid) or {}).get("password", "")

    for secret_key in ("fonnte_token", "waha_api_key", "webhook_secret", "agent_api_key", "email_smtp_password"):
        if secret_key in merged and merged[secret_key] in ("", MASK, None):
            merged[secret_key] = existing.get(secret_key, "")

    return merged


def make_auth_token(access_code: str) -> str:
    return hmac.new(
        _COOKIE_SECRET.encode("utf-8"),
        f"tci-team:{access_code}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def is_direct_localhost_request(client_ip: str, headers: Dict[str, str]) -> bool:
    """
    True ONLY when accessed directly on the server PC's local browser (not via Tailscale Funnel/Serve,
    Cloudflare Tunnel, or LAN). Reverse proxies connect from 127.0.0.1/::1 but set forwarding headers
    and a public `Host` header (`*.ts.net`, `*.trycloudflare.com`), so external visitors NEVER bypass login!
    """
    lower_hdrs = {k.lower(): v for k, v in headers.items()}
    if any(
        h in lower_hdrs
        for h in (
            "cf-connecting-ip",
            "x-forwarded-for",
            "x-forwarded-host",
            "tailscale-user-login",
        )
    ):
        return False
    host = (lower_hdrs.get("host") or "").split(":")[0].strip("[]").lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False
    norm_ip = (client_ip or "").strip("[]").lower()
    return norm_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")


def is_request_authenticated(
    client_ip: str, headers: Dict[str, str], db_path: str = DB_PATH
) -> bool:
    settings = get_settings(db_path)
    if not settings.get("require_login_online", True):
        return True
    access_code = str(settings.get("team_access_code") or "").strip()
    if not access_code:
        return True
    if is_direct_localhost_request(client_ip, headers):
        return True

    cookie_raw = headers.get("Cookie") or headers.get("cookie") or ""
    if not cookie_raw:
        return False
    c = SimpleCookie()
    try:
        c.load(cookie_raw)
    except Exception:
        return False
    morsel = c.get("tci_session")
    if not morsel:
        return False
    expected = make_auth_token(access_code)
    return hmac.compare_digest(morsel.value, expected)


LOGIN_PAGE_HTML = """<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Login Tim — TCI CCTV Monitor</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script>
    tailwind.config = { corePlugins: { preflight: false } };
  </script>
  <style>
    @keyframes iosLoginIn {
      from { opacity: 0; transform: translate3d(0, 20px, 0) scale(0.95); }
      to   { opacity: 1; transform: translate3d(0, 0, 0) scale(1); }
    }
    @keyframes iosShake {
      0%, 100% { transform: translate3d(0,0,0); }
      20%, 60% { transform: translate3d(-7px,0,0); }
      40%, 80% { transform: translate3d(7px,0,0); }
    }
    body {
      margin: 0; min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center;
      background-color: #09090b;
      color: #fafafa;
      font-family: -apple-system, BlinkMacSystemFont, 'SF Pro Display', 'SF Pro Text', 'Segoe UI', system-ui, sans-serif;
      -webkit-font-smoothing: antialiased;
      padding: 16px;
    }
    .box {
      background: #141417;
      border: 1px solid rgba(255, 255, 255, 0.09);
      border-radius: 20px;
      max-width: 390px; width: 100%; padding: 28px 24px;
      box-shadow: 0 20px 50px rgba(0, 0, 0, 0.55);
      animation: iosLoginIn 0.26s cubic-bezier(0.18, 0.98, 0.28, 1) both;
      will-change: transform, opacity;
    }
    .box.shake { animation: iosShake 0.32s ease; }
    h1 { margin: 0 0 6px; font-size: 1.18rem; letter-spacing: -0.02em; }
    p { margin: 0 0 18px; font-size: 0.84rem; color: #8e8e93; }
    input {
      width: 100%; box-sizing: border-box; padding: 11px 13px; background: #09090b;
      border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 11px; color: #fff; font-size: 0.94rem;
      margin-bottom: 14px; transition: border-color 0.16s ease, box-shadow 0.16s ease;
    }
    input:focus { outline: none; border-color: #0a84ff; box-shadow: 0 0 0 3px rgba(10, 132, 255, 0.24); }
    button {
      width: 100%; padding: 11px; border: 1px solid rgba(10, 132, 255, 0.4); border-radius: 11px;
      background: #0a84ff;
      color: #fff; font-weight: 600; font-size: 0.92rem; cursor: pointer;
      transition: transform 0.16s cubic-bezier(0.18, 0.98, 0.28, 1), filter 0.14s ease;
    }
    button:hover { filter: brightness(1.08); }
    button:active { transform: scale(0.97); }
    .err { color: #ff8a82; font-size: 0.83rem; margin-bottom: 12px; display: none; }
  </style>
</head>
<body>
  <div class="box" id="loginBox">
    <div class="flex items-center gap-2.5 mb-4">
      <span class="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-zinc-800 border border-white/10 text-zinc-100">
        <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M16 10l4.553-2.276A1 1 0 0 1 22 8.618v6.764a1 1 0 0 1-1.447.894L16 14"/><rect x="2" y="6" width="14" height="12" rx="2.5"/></svg>
      </span>
      <div>
        <h1 class="!m-0">TCI CCTV Monitor</h1>
        <div class="text-xs text-zinc-500">PT Transcon Indonesia</div>
      </div>
    </div>
    <p>Masukkan Kode Akses Tim untuk membuka dashboard pemantauan CCTV cabang.</p>
    <div class="err" id="errBox">Kode akses salah, silakan coba lagi.</div>
    <form onsubmit="doLogin(event)">
      <input type="password" id="codeInp" placeholder="Kode Akses Tim TCI" autofocus required />
      <button type="submit" id="btnLogin">Masuk ke Dashboard</button>
    </form>
  </div>
  <footer class="mt-6 text-center text-[11px] text-zinc-500">
    <div>© 2026 PT Transcon Indonesia · CCTV Monitoring System</div>
    <div class="text-zinc-600 mt-0.5">IT Infrastructure &amp; Security Operations · All Rights Reserved</div>
  </footer>
  <script>
    async function doLogin(e) {
      e.preventDefault();
      const btn = document.getElementById('btnLogin');
      const box = document.getElementById('loginBox');
      btn.disabled = true;
      const res = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code: document.getElementById('codeInp').value })
      });
      const data = await res.json();
      if (data.ok) {
        window.location.href = '/';
      } else {
        document.getElementById('errBox').style.display = 'block';
        box.classList.remove('shake');
        void box.offsetWidth;
        box.classList.add('shake');
        btn.disabled = false;
      }
    }
  </script>
</body>
</html>
"""


def parse_channels_input(raw: Any) -> List[int]:
    if isinstance(raw, list):
        return sorted({int(x) for x in raw if str(x).strip().isdigit() and int(x) > 0})
    if isinstance(raw, int):
        return list(range(1, raw + 1))
    text = str(raw or "").strip()
    if not text:
        return []
    channels = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            if bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                start, end = int(bounds[0].strip()), int(bounds[1].strip())
                if 0 < start <= end <= 256:
                    channels.update(range(start, end + 1))
        elif part.isdigit() and int(part) > 0:
            channels.add(int(part))
    return sorted(channels)


def execute_scheduled_or_manual_job(
    trigger_source: str,
    send_wa: bool = False,
    only_branch_id: str | None = None,
    report_date: str | None = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    with _SCAN_LOCK:
        scan_info = run_all_branches_check_sync(
            report_date=report_date,
            only_branch_id=only_branch_id,
            db_path=db_path,
        )
        record_daily_branch_snapshots(
            snapshot_date=report_date,
            branch_id=only_branch_id,
            source="auto",
            db_path=db_path,
        )
        report = build_daily_report(report_date=report_date, db_path=db_path)

        wa_sent = False
        wa_status = ""
        if send_wa:
            settings = get_settings(db_path)
            wa_sent, wa_status = send_whatsapp_report(report["report_text"], settings)

        record_check_log(
            trigger_source=trigger_source,
            summary=report["summary"],
            wa_sent=wa_sent,
            wa_status=wa_status,
            report_text=report["report_text"],
            db_path=db_path,
        )

        return {
            "scan": scan_info,
            "report": report,
            "wa_sent": wa_sent,
            "wa_status": wa_status,
        }


def execute_weekly_email_job(
    trigger_source: str,
    settings_override: Optional[Dict[str, Any]] = None,
    week_mode: Optional[str] = None,
    custom_week_start: Optional[str] = None,
    refresh_storage: Optional[bool] = None,
    override_to: Optional[str] = None,
    is_test: bool = False,
    custom_subject: Optional[str] = None,
    custom_html: Optional[str] = None,
    custom_plain_text: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    cfg = settings_override if settings_override is not None else get_settings(db_path)
    do_refresh = (
        bool(refresh_storage)
        if refresh_storage is not None
        else bool(cfg.get("email_auto_refresh_storage", True))
    )
    storage_refreshed = False
    if do_refresh and not is_test:
        try:
            run_all_nvr_storage_check_sync(only_branch_id=None, db_path=db_path)
            storage_refreshed = True
        except Exception as st_exc:
            logger.warning("Refresh storage sebelum kirim email mingguan gagal (tetap pakai data terakhir): %s", st_exc)

    res = send_weekly_report_email(
        settings=cfg,
        week_mode=week_mode,
        custom_week_start=custom_week_start,
        override_to=override_to,
        is_test=is_test,
        custom_subject=custom_subject,
        custom_html=custom_html,
        custom_plain_text=custom_plain_text,
        db_path=db_path,
    )
    res["storage_refreshed"] = storage_refreshed
    ts_now = datetime.now().strftime("%Y-%m-%d %H:%M")
    status_line = f"{ts_now} — {'BERHASIL' if res.get('ok') else 'GAGAL'}: {res.get('status', '')}"
    if not is_test:
        update_settings({"last_weekly_email_status": status_line}, db_path=db_path)
        try:
            rep = build_daily_report(db_path=db_path)
            record_check_log(
                trigger_source=trigger_source,
                summary=rep["summary"],
                wa_sent=bool(res.get("ok")),
                wa_status=f"[EMAIL] {res.get('status', '')}",
                report_text=f"Subject: {res.get('subject', '')}\nPeriode: {res.get('period_title', '')}",
                db_path=db_path,
            )
        except Exception:
            pass
    return res


def daily_scheduler_worker(stop_event: threading.Event, db_path: str = DB_PATH) -> None:
    logger.info("Background Daily & Weekly Email Scheduler TCI aktif.")
    while not stop_event.wait(20.0):
        try:
            settings = get_settings(db_path)
            now = datetime.now()
            today_str = now.strftime("%Y-%m-%d")

            # 1. Daily CCTV Check & Auto-WA Schedule
            if settings.get("schedule_enabled", True) and (settings.get("last_scheduled_run_date") or "") != today_str:
                sched_time = (settings.get("schedule_time") or "07:30").strip()
                should_fire = False
                try:
                    sh, sm = [int(x) for x in sched_time.split(":", 1)]
                    sched_dt = now.replace(hour=sh, minute=sm, second=0, microsecond=0)
                    diff_sec = (now - sched_dt).total_seconds()
                    # 5-minute grace window so brief restarts at scheduled minute still trigger
                    should_fire = 0 <= diff_sec <= 300
                except Exception:
                    should_fire = now.strftime("%H:%M") == sched_time

                if should_fire:
                    logger.info("Menjalankan jadwal pengecekan otomatis harian pada %s...", sched_time)
                    update_settings({"last_scheduled_run_date": today_str}, db_path=db_path)
                    auto_wa = bool(settings.get("auto_send_whatsapp", False))
                    res = execute_scheduled_or_manual_job(
                        trigger_source=f"Jadwal Otomatis ({sched_time})",
                        send_wa=auto_wa,
                        db_path=db_path,
                    )
                    logger.info(
                        "Jadwal harian selesai. Online=%s, Offline=%s, WA=%s (%s)",
                        res["report"]["summary"]["total_online"],
                        res["report"]["summary"]["total_offline"],
                        res["wa_sent"],
                        res["wa_status"],
                    )

            # 2. Weekly Automated Email Schedule (Default: Every Wednesday / Rabu)
            if settings.get("email_weekly_enabled", False) and (settings.get("last_weekly_email_date") or "") != today_str:
                day_key = str(settings.get("email_schedule_day") or "wednesday").strip().lower()
                target_wd, day_label_id = DAY_NAME_MAP.get(day_key, (2, "Rabu"))
                if now.weekday() == target_wd:
                    email_time = (settings.get("email_schedule_time") or "08:30").strip()
                    should_send_email = False
                    try:
                        eh, em = [int(x) for x in email_time.split(":", 1)]
                        email_dt = now.replace(hour=eh, minute=em, second=0, microsecond=0)
                        ediff = (now - email_dt).total_seconds()
                        should_send_email = 0 <= ediff <= 300
                    except Exception:
                        should_send_email = now.strftime("%H:%M") == email_time

                    if should_send_email:
                        logger.info(
                            "Menjalankan jadwal kirim Email Mingguan otomatis (%s %s)...",
                            day_label_id,
                            email_time,
                        )
                        update_settings({"last_weekly_email_date": today_str}, db_path=db_path)
                        eres = execute_weekly_email_job(
                            trigger_source=f"Email Mingguan Otomatis ({day_label_id} {email_time})",
                            db_path=db_path,
                        )
                        logger.info(
                            "Jadwal Email Mingguan selesai. OK=%s (%s)",
                            eres.get("ok"),
                            eres.get("status"),
                        )
        except Exception as exc:
            logger.exception("Error pada daily_scheduler_worker: %s", exc)


def dispatch_api_request(
    method: str,
    path: str,
    query: Dict[str, List[str]],
    headers: Dict[str, str],
    body: Dict[str, Any],
    db_path: str = DB_PATH,
) -> Tuple[int, Dict[str, Any]]:
    if method == "GET" and path == "/api/dashboard":
        today_iso = datetime.now().strftime("%Y-%m-%d")
        raw_date = (query.get("date") or [None])[0]
        eff_date = today_iso
        if raw_date:
            try:
                eff_date = datetime.strptime(raw_date[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
            except Exception:
                eff_date = today_iso
        branches, has_archive, archive_source = get_branches_for_date(eff_date, db_path)
        for b in branches:
            b["has_isapi_password"] = bool(b.get("isapi_password"))
            b.pop("isapi_password", None)
        report = build_daily_report(report_date=eff_date, db_path=db_path)
        weekly = get_weekly_recap(
            week_start=eff_date, selected_date=eff_date, db_path=db_path
        )
        archived_dates = list_archived_dates(db_path)
        settings = get_settings(db_path)
        logs = get_recent_logs(limit=15, db_path=db_path)
        wa_prov = (settings.get("wa_provider") or "fonnte").lower().strip()
        neonize_st = neonize_manager.get_status()
        if wa_prov == "neonize":
            wa_target = (settings.get("neonize_target") or "").strip()
            wa_ready = bool(wa_target and neonize_st.get("connected"))
        elif wa_prov == "fonnte":
            wa_ready = bool((settings.get("fonnte_token") or "").strip() and (settings.get("fonnte_target") or "").strip())
            wa_target = (settings.get("fonnte_target") or "").strip()
        elif wa_prov == "waha":
            wa_ready = bool((settings.get("waha_chat_id") or "").strip())
            wa_target = (settings.get("waha_chat_id") or "").strip()
        else:
            wa_ready = bool((settings.get("webhook_url") or "").strip())
            wa_target = (settings.get("webhook_url") or "").strip()
        total_slots_all = sum(int(b.get("nvr_total_channels") or 0) for b in branches)
        used_slots_all = sum(int(b.get("used_channels_count") or b.get("total_cameras") or 0) for b in branches)
        unused_slots_all = sum(int(b.get("unused_channels_count") or 0) for b in branches)
        slot_util_all = round((used_slots_all / total_slots_all) * 100.0, 1) if total_slots_all > 0 else 0.0
        return 200, {
            "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "today": today_iso,
            "selected_date": eff_date,
            "is_historical": eff_date < today_iso,
            "has_archive": has_archive,
            "archive_source": archive_source,
            "archived_dates": archived_dates,
            "branches": branches,
            "slot_summary": {
                "total_nvrs": len(branches),
                "total_slots": total_slots_all,
                "used_slots": used_slots_all,
                "unused_slots": unused_slots_all,
                "utilization_pct": slot_util_all,
            },
            "report": report,
            "weekly": weekly,
            "online_info": {
                **tunnel_manager.info(_SERVER_BOUND_PORT),
                "require_login_online": settings.get("require_login_online", True),
                "team_access_code": settings.get("team_access_code", "tci2026"),
            },
            "schedule": {
                "enabled": settings.get("schedule_enabled", True),
                "time": settings.get("schedule_time", "07:30"),
                "auto_send_whatsapp": settings.get("auto_send_whatsapp", False),
                "wa_provider": wa_prov,
                "wa_configured": wa_ready,
                "wa_target": wa_target,
                "neonize_status": neonize_st.get("status", "disconnected"),
                "neonize_connected": bool(neonize_st.get("connected")),
                "neonize_phone": neonize_st.get("phone", ""),
                "last_scheduled_run_date": settings.get("last_scheduled_run_date", ""),
                "email_weekly_enabled": bool(settings.get("email_weekly_enabled", False)),
                "email_schedule_day": settings.get("email_schedule_day", "wednesday"),
                "email_schedule_time": settings.get("email_schedule_time", "08:30"),
                "email_configured": bool(
                    (settings.get("email_smtp_host") or "").strip()
                    and (settings.get("email_to") or "").strip()
                ),
                "last_weekly_email_date": settings.get("last_weekly_email_date", ""),
                "last_weekly_email_status": settings.get("last_weekly_email_status", ""),
            },
            "hikconnect_accounts": [
                {
                    "id": a.get("id", "default"),
                    "label": a.get("label") or a.get("username") or a.get("id", "default"),
                    "username": a.get("username", ""),
                    "base_url": a.get("base_url") or "https://apiisgp.hik-connect.com",
                    "has_password": bool(a.get("password")),
                }
                for a in (settings.get("hikconnect_accounts") or [])
            ],
            "logs": logs,
        }

    if method == "GET" and path == "/api/weekly":
        week_start = (query.get("week_start") or query.get("date") or [None])[0]
        selected_date = (query.get("selected_date") or query.get("date") or [None])[0]
        target_raw = (query.get("target") or ["90"])[0]
        try:
            target_pct = max(1.0, min(100.0, float(target_raw)))
        except Exception:
            target_pct = 90.0
        return 200, get_weekly_recap(
            week_start=week_start,
            target_pct=target_pct,
            selected_date=selected_date,
            db_path=db_path,
        )

    if method == "POST" and path == "/api/weekly/snapshot":
        try:
            branch_id = str(body.get("branch_id") or "").strip()
            snapshot_date = str(body.get("snapshot_date") or "").strip()
            if not branch_id or not snapshot_date:
                return 400, {"ok": False, "error": "branch_id dan snapshot_date wajib diisi."}
            week_start = body.get("week_start") or snapshot_date
            selected_date = body.get("selected_date") or snapshot_date
            if body.get("delete"):
                deleted = delete_daily_branch_snapshot(
                    branch_id=branch_id, snapshot_date=snapshot_date, db_path=db_path
                )
                recap = get_weekly_recap(
                    week_start=week_start, selected_date=selected_date, db_path=db_path
                )
                return 200, {"ok": True, "deleted": deleted, "weekly": recap}
            saved = upsert_daily_branch_snapshot(
                branch_id=branch_id,
                snapshot_date=snapshot_date,
                online_cameras=body.get("online_cameras"),
                total_cameras=body.get("total_cameras"),
                percentage=body.get("percentage"),
                db_path=db_path,
            )
            recap = get_weekly_recap(
                week_start=week_start, selected_date=selected_date, db_path=db_path
            )
            return 200, {"ok": True, "snapshot": saved, "weekly": recap}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/weekly/clear":
        try:
            week_start = body.get("week_start") or None
            clear_all = bool(body.get("clear_all", False))
            also_clear_archives = bool(body.get("also_clear_archives", False))
            scope = body.get("scope") or None
            target_date = body.get("target_date") or None
            selected_date = body.get("selected_date") or target_date or week_start
            cleared = clear_weekly_snapshots(
                week_start=week_start,
                clear_all=clear_all,
                also_clear_archives=also_clear_archives,
                scope=scope,
                target_date=target_date,
                db_path=db_path,
            )
            recap = get_weekly_recap(
                week_start=week_start or target_date,
                selected_date=selected_date,
                db_path=db_path,
            )
            return 200, {"ok": True, "cleared": cleared, "weekly": recap}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "GET" and path == "/api/storage":
        return 200, get_all_device_storage(db_path=db_path)

    if method == "POST" and path == "/api/storage/check":
        only_branch_id = body.get("branch_id") or None
        try:
            scan = run_all_nvr_storage_check_sync(
                only_branch_id=only_branch_id, db_path=db_path
            )
            storage = get_all_device_storage(db_path=db_path)
            return 200, {"ok": True, "scan": scan, "storage": storage}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/storage/update":
        try:
            branch_id = str(body.get("branch_id") or "").strip()
            if not branch_id:
                return 400, {"ok": False, "error": "branch_id wajib diisi."}
            payload = dict(body)
            payload["source"] = "manual"
            saved = save_device_storage_result(branch_id, payload, db_path=db_path)
            storage = get_all_device_storage(db_path=db_path)
            return 200, {"ok": True, "saved": saved, "storage": storage}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/tunnel/toggle":
        action = body.get("action", "start")
        if action == "stop":
            info = tunnel_manager.stop(_SERVER_BOUND_PORT)
        else:
            info = tunnel_manager.start(_SERVER_BOUND_PORT)
        return 200, {"ok": True, "online_info": info}

    if method == "POST" and path == "/api/logs/delete":
        try:
            if bool(body.get("clear_all", False)):
                deleted = clear_check_logs(db_path=db_path)
            else:
                raw_id = body.get("id")
                try:
                    log_id = int(raw_id)
                except (TypeError, ValueError):
                    return 400, {"ok": False, "error": "ID riwayat tidak valid."}
                if log_id <= 0:
                    return 400, {"ok": False, "error": "ID riwayat tidak valid."}
                deleted = delete_check_log(log_id, db_path=db_path)
                if deleted == 0:
                    return 404, {"ok": False, "error": "Riwayat pengecekan tidak ditemukan."}
            logs = get_recent_logs(limit=15, db_path=db_path)
            return 200, {"ok": True, "deleted": deleted, "logs": logs}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/check":
        send_wa = bool(body.get("send_wa", False))
        branch_id = body.get("branch_id") or None
        today_iso = datetime.now().strftime("%Y-%m-%d")
        raw_date = body.get("report_date") or None
        eff_date = today_iso
        if raw_date:
            try:
                eff_date = datetime.strptime(str(raw_date)[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
            except Exception:
                return 400, {"ok": False, "error": "Format tanggal tidak valid (gunakan YYYY-MM-DD)."}

        if eff_date > today_iso:
            return 400, {
                "ok": False,
                "error": "Tanggal masa depan belum dapat dicek. Pilih hari ini atau tanggal sebelumnya.",
            }

        if eff_date < today_iso:
            # 1. Try REAL NVR HDD Playback check via Hik-Connect Cloud ISAPI across all branches!
            pb_scan = run_historical_playback_check_sync(
                eff_date, only_branch_id=branch_id, db_path=db_path
            )
            if pb_scan.get("has_hikconnect") and pb_scan.get("checked_ok", 0) > 0:
                mode_tag = "historical_playback"
            else:
                # Fallback when Hik-Connect credentials are not configured (offline / test mode)
                was_archived = has_archive_for_date(eff_date, db_path)
                generate_historical_archive_for_date(
                    eff_date, overwrite=False, db_path=db_path
                )
                mode_tag = "historical_archive" if was_archived else "historical_generated"

            synced_rows = sync_historical_week_snapshots(eff_date, db_path=db_path)
            report = build_daily_report(report_date=eff_date, db_path=db_path)
            weekly = get_weekly_recap(
                week_start=eff_date, selected_date=eff_date, db_path=db_path
            )
            wa_sent = False
            wa_status = ""
            if send_wa:
                settings = get_settings(db_path)
                wa_sent, wa_status = send_whatsapp_report(report["report_text"], settings)
            if mode_tag == "historical_playback":
                disp_dt = datetime.strptime(eff_date, "%Y-%m-%d").strftime("%d-%m-%Y")
                record_check_log(
                    trigger_source=f"Cek Playback NVR ({disp_dt})",
                    summary=report["summary"],
                    wa_sent=wa_sent,
                    wa_status=wa_status,
                    report_text=report["report_text"],
                    db_path=db_path,
                )
            return 200, {
                "ok": True,
                "mode": mode_tag,
                "selected_date": eff_date,
                "scan": pb_scan,
                "synced_snapshots": synced_rows,
                "report": report,
                "weekly": weekly,
                "wa_sent": wa_sent,
                "wa_status": wa_status,
            }

        res = execute_scheduled_or_manual_job(
            trigger_source=f"Cek Manual ({branch_id})" if branch_id else "Cek Manual Semua Cabang",
            send_wa=send_wa,
            only_branch_id=branch_id,
            report_date=eff_date,
            db_path=db_path,
        )
        weekly = get_weekly_recap(
            week_start=eff_date, selected_date=eff_date, db_path=db_path
        )
        return 200, {
            "ok": True,
            "mode": "live_scan",
            "selected_date": eff_date,
            **res,
            "weekly": weekly,
        }

    if method == "POST" and path == "/api/archive/import-report":
        report_text = str(body.get("report_text") or "").strip()
        report_date = (body.get("report_date") or "").strip() or None
        if not report_text:
            return 400, {"ok": False, "error": "Tempel (paste) teks laporan Defect List WA terlebih dahulu."}
        try:
            imp = import_whatsapp_report_archive(
                report_text=report_text, report_date=report_date, db_path=db_path
            )
            arch_dt = imp["archive_date"]
            return 200, {
                "ok": True,
                "imported": imp,
                "selected_date": arch_dt,
                "report": build_daily_report(report_date=arch_dt, db_path=db_path),
                "weekly": get_weekly_recap(
                    week_start=arch_dt, selected_date=arch_dt, db_path=db_path
                ),
                "archived_dates": list_archived_dates(db_path),
            }
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/hikconnect/auto-sync":
        settings = get_settings(db_path)
        accounts = settings.get("hikconnect_accounts", [])
        req_acc_id = str(body.get("account_id") or "").strip()
        target_acc = None
        if req_acc_id:
            target_acc = next((dict(a) for a in accounts if a.get("id") == req_acc_id), None)
        if not target_acc:
            default_cand = dict(accounts[0]) if accounts else {"id": "default", "label": "Akun Utama Hik-Connect TCI"}
            if (body.get("username") or default_cand.get("username")):
                target_acc = default_cand
            else:
                target_acc = next(
                    (dict(a) for a in accounts if a.get("username") and a.get("password")),
                    default_cand,
                )

        if body.get("username"):
            target_acc["username"] = str(body["username"]).strip()
        if body.get("password") and body.get("password") != MASK:
            target_acc["password"] = str(body["password"])

        if not target_acc.get("username") or not target_acc.get("password"):
            return 400, {
                "ok": False,
                "error": "Masukkan Username/Email/No.HP dan Password akun Hik-Connect terlebih dahulu.",
            }

        target_acc_id = target_acc.get("id", "default")
        new_accounts = []
        replaced = False
        for a in accounts:
            if a.get("id", "default") == target_acc_id:
                new_accounts.append(target_acc)
                replaced = True
            else:
                new_accounts.append(a)
        if not replaced:
            new_accounts.insert(0, target_acc)
        update_settings({"hikconnect_accounts": new_accounts}, db_path=db_path)

        try:
            inv = hikconnect_pool.fetch_account_inventory_sync(
                target_acc, force_relogin=bool(body.get("force_relogin", False))
            )
            match_res = smart_auto_match_and_apply(
                inv,
                apply_to_db=True,
                report_date=body.get("report_date") or None,
                db_path=db_path,
                account_id=target_acc_id,
            )
            report = build_daily_report(
                report_date=body.get("report_date") or None, db_path=db_path
            )
            record_check_log(
                trigger_source=f"Auto-Sync 1 Akun Hik-Connect ({match_res['matched_count']} Cabang)",
                summary=report["summary"],
                wa_sent=False,
                wa_status="",
                report_text=report["report_text"],
                db_path=db_path,
            )
            return 200, {
                "ok": True,
                **match_res,
                "devices": list(inv.values()),
                "report": report,
            }
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/hikconnect/accounts/save":
        settings = get_settings(db_path)
        accounts = [dict(a) for a in (settings.get("hikconnect_accounts") or [])]
        raw_id = str(body.get("id") or "").strip()
        label = str(body.get("label") or "").strip()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        base_url = str(body.get("base_url") or "https://apiisgp.hik-connect.com").strip()

        if not username:
            return 400, {"ok": False, "error": "Username / Email / No. HP Hik-Connect wajib diisi."}
        if not label:
            label = f"Hik-Connect ({username})"

        existing_idx = next((i for i, a in enumerate(accounts) if a.get("id") == raw_id), None) if raw_id else None
        if existing_idx is not None:
            existing_acc = accounts[existing_idx]
            final_pass = existing_acc.get("password", "") if password in ("", MASK) else password
            if not final_pass:
                return 400, {"ok": False, "error": "Password Hik-Connect wajib diisi."}
            accounts[existing_idx] = {
                "id": existing_acc["id"],
                "label": label,
                "username": username,
                "password": final_pass,
                "base_url": base_url,
            }
            saved_id = existing_acc["id"]
            created = False
        else:
            if password in ("", MASK):
                return 400, {"ok": False, "error": "Password akun Hik-Connect baru wajib diisi."}
            existing_ids = {a.get("id", "") for a in accounts}
            slug_base = re.sub(r"[^a-z0-9]+", "_", (label or username).lower()).strip("_") or "akun"
            saved_id = f"acc_{slug_base}"
            n = 2
            while saved_id in existing_ids:
                saved_id = f"acc_{slug_base}_{n}"
                n += 1
            accounts.append(
                {
                    "id": saved_id,
                    "label": label,
                    "username": username,
                    "password": password,
                    "base_url": base_url,
                }
            )
            created = True

        updated = update_settings({"hikconnect_accounts": accounts}, db_path=db_path)
        safe_accs = [
            {
                "id": a.get("id", "default"),
                "label": a.get("label") or a.get("username") or a.get("id", "default"),
                "username": a.get("username", ""),
                "base_url": a.get("base_url") or "https://apiisgp.hik-connect.com",
                "has_password": bool(a.get("password")),
            }
            for a in (updated.get("hikconnect_accounts") or [])
        ]
        return 200, {
            "ok": True,
            "account_id": saved_id,
            "created": created,
            "hikconnect_accounts": safe_accs,
        }

    if method == "POST" and path == "/api/hikconnect/accounts/delete":
        target_id = str(body.get("account_id") or body.get("id") or "").strip()
        if not target_id:
            return 400, {"ok": False, "error": "account_id wajib diisi."}
        if target_id == "default":
            return 400, {"ok": False, "error": "Akun Utama (default) tidak dapat dihapus; Anda dapat mengedit kredensialnya."}
        settings = get_settings(db_path)
        accounts = list(settings.get("hikconnect_accounts") or [])
        new_accounts = [a for a in accounts if a.get("id") != target_id]
        if len(new_accounts) == len(accounts):
            return 404, {"ok": False, "error": "Akun Hik-Connect tidak ditemukan."}
        updated = update_settings({"hikconnect_accounts": new_accounts}, db_path=db_path)
        safe_accs = [
            {
                "id": a.get("id", "default"),
                "label": a.get("label") or a.get("username") or a.get("id", "default"),
                "username": a.get("username", ""),
                "base_url": a.get("base_url") or "https://apiisgp.hik-connect.com",
                "has_password": bool(a.get("password")),
            }
            for a in (updated.get("hikconnect_accounts") or [])
        ]
        return 200, {"ok": True, "deleted": True, "hikconnect_accounts": safe_accs}

    if method == "POST" and path == "/api/hikconnect/discover":
        settings = get_settings(db_path)
        if body.get("username") and body.get("password") and body.get("password") != MASK:
            acc_cfg = {
                "id": body.get("account_id", "temp_discover"),
                "label": body.get("label", "Tes Login Hik-Connect"),
                "username": body["username"],
                "password": body["password"],
                "base_url": body.get("base_url") or "https://apiisgp.hik-connect.com",
            }
        else:
            target_id = body.get("account_id", "default")
            accounts = settings.get("hikconnect_accounts", [])
            acc_cfg = next((a for a in accounts if a.get("id") == target_id), None)
            if not acc_cfg:
                return 400, {"ok": False, "error": f"Akun '{target_id}' tidak ditemukan."}
        try:
            inv = hikconnect_pool.fetch_account_inventory_sync(
                acc_cfg, force_relogin=bool(body.get("force_relogin", False))
            )
            devices_list = list(inv.values())
            return 200, {
                "ok": True,
                "device_count": len(devices_list),
                "devices": devices_list,
            }
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/branches/save":
        short_name = str(body.get("short_name") or "").strip()
        if not short_name:
            return 400, {"ok": False, "error": "Nama Cabang / Lokasi wajib diisi."}
        payload = dict(body)
        payload["short_name"] = short_name
        if not str(payload.get("recap_name") or "").strip():
            payload["recap_name"] = short_name
        if "active_channels_text" in payload and str(payload["active_channels_text"]).strip():
            payload["active_channels"] = parse_channels_input(payload["active_channels_text"])
        elif "active_channels" in payload:
            payload["active_channels"] = parse_channels_input(payload["active_channels"])
        if not payload.get("active_channels") and not payload.get("total_cameras"):
            return 400, {
                "ok": False,
                "error": "Daftar channel kamera aktif wajib diisi (contoh: 1-16 atau 1-32).",
            }
        try:
            saved = save_branch_config(payload, db_path=db_path)
            branch_id = saved["id"]
            check_result = None
            if body.get("run_check_now") and payload.get("check_mode", "hikconnect") in (
                "hikconnect",
                "isapi",
            ):
                try:
                    check_result = execute_scheduled_or_manual_job(
                        trigger_source=f"Cek Awal NVR Baru ({short_name})",
                        send_wa=False,
                        only_branch_id=branch_id,
                        db_path=db_path,
                    )
                except Exception as check_exc:
                    check_result = {"error": str(check_exc)}
            return 200, {
                "ok": True,
                "branch_id": branch_id,
                "created": saved["created"],
                "check_result": check_result,
            }
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/branches/delete":
        branch_id = str(body.get("branch_id") or body.get("id") or "").strip()
        if not branch_id:
            return 400, {"ok": False, "error": "ID cabang wajib diisi."}
        deleted = delete_branch(branch_id, db_path=db_path)
        if not deleted:
            return 404, {"ok": False, "error": "Cabang tidak ditemukan."}
        return 200, {"ok": True, "deleted": True, "branch_id": branch_id}

    if method == "POST" and path == "/api/regions/rename":
        try:
            res = rename_region_group(
                old_name=body.get("old_name") or "",
                new_name=body.get("new_name") or "",
                db_path=db_path,
            )
            return 200, {"ok": True, **res}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/branches/reorder":
        try:
            res = reorder_branches(
                branch_ids=body.get("branch_ids") or [],
                db_path=db_path,
            )
            return 200, {"ok": True, **res}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/cameras/update":
        try:
            manual_update_camera(
                branch_id=body["branch_id"],
                cam_num=int(body["cam_num"]),
                is_online=bool(body["is_online"]),
                offline_since=body.get("offline_since") or None,
                note=body.get("note"),
                report_date=body.get("report_date") or None,
                db_path=db_path,
            )
            return 200, {"ok": True}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "GET" and path == "/api/settings":
        return 200, {"ok": True, "settings": sanitize_settings_for_client(get_settings(db_path))}

    if method == "POST" and path == "/api/settings":
        merged = merge_masked_settings(body, db_path=db_path)
        updated = update_settings(merged, db_path=db_path)
        return 200, {"ok": True, "settings": sanitize_settings_for_client(updated)}

    if method == "GET" and path == "/api/email/preview":
        settings = dict(get_settings(db_path))
        week_mode = (query.get("week_mode") or [None])[0]
        week_start = (query.get("week_start") or [None])[0]
        if "include_recap" in query:
            settings["email_include_recap"] = str(query["include_recap"][0]).lower() not in ("0", "false", "no")
        if "include_storage" in query:
            settings["email_include_storage"] = str(query["include_storage"][0]).lower() not in ("0", "false", "no")
        try:
            pkg = build_weekly_email_package(
                settings=settings,
                week_mode=week_mode,
                custom_week_start=week_start,
                db_path=db_path,
            )
            return 200, {
                "ok": True,
                "subject": pkg["subject"],
                "period_title": pkg["period_title"],
                "week_start": pkg["week_start"],
                "week_end": pkg["week_end"],
                "week_mode": pkg["week_mode"],
                "week_label": pkg["week_label"],
                "to_list": pkg["to_list"],
                "cc_list": pkg["cc_list"],
                "bcc_list": pkg["bcc_list"],
                "include_recap": pkg["include_recap"],
                "include_storage": pkg["include_storage"],
                "attach_png_files": pkg["attach_png_files"],
                "perf_conclusion": pkg["perf_conclusion"],
                "cloud_note": pkg["cloud_note"],
                "device_note": pkg["device_note"],
                "html_preview": pkg["html_preview"],
                "recap_filename": pkg["recap_filename"],
                "storage_filename": pkg["storage_filename"],
                "recap_png_b64": pkg["recap_png_b64"],
                "storage_png_b64": pkg["storage_png_b64"],
                "builtin_attachments": pkg["builtin_attachments"],
                "custom_attachments": pkg["custom_attachments"],
                "weekly_summary": pkg["weekly_summary"],
                "storage_summary": pkg["storage_summary"],
                "last_weekly_email_date": settings.get("last_weekly_email_date", ""),
                "last_weekly_email_status": settings.get("last_weekly_email_status", ""),
            }
        except Exception as exc:
            return 500, {"ok": False, "error": f"Gagal membuat preview email: {exc}"}

    if method == "POST" and path == "/api/email/attachments/update":
        try:
            res = update_email_attachment(
                slot=(body.get("slot") or "").strip() or None,
                att_id=(body.get("id") or "").strip() or None,
                new_filename=body.get("filename"),
                action=(body.get("action") or "").strip() or None,
                db_path=db_path,
            )
            return 200, {"ok": True, "attachment": res}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/email/attachments/delete":
        try:
            res = delete_email_attachment(
                slot=(body.get("slot") or "").strip() or None,
                att_id=(body.get("id") or "").strip() or None,
                db_path=db_path,
            )
            return 200, {"ok": True, "result": res}
        except Exception as exc:
            return 400, {"ok": False, "error": str(exc)}

    if method == "POST" and path == "/api/email/test-smtp":
        email_keys = (
            "email_smtp_host",
            "email_smtp_port",
            "email_smtp_security",
            "email_smtp_user",
            "email_smtp_password",
        )
        incoming_cfg = {k: body[k] for k in email_keys if k in body}
        merged_cfg = merge_masked_settings(incoming_cfg, db_path=db_path) if incoming_cfg else {}
        eff_settings = {**get_settings(db_path), **merged_cfg}
        ok, msg = test_smtp_connection(eff_settings)
        return 200, {"ok": ok, "status": msg}

    if method == "POST" and path == "/api/email/send":
        email_setting_keys = (
            "email_weekly_enabled",
            "email_schedule_day",
            "email_schedule_time",
            "email_recap_week_mode",
            "email_auto_refresh_storage",
            "email_include_recap",
            "email_include_storage",
            "email_attach_png_files",
            "email_smtp_host",
            "email_smtp_port",
            "email_smtp_security",
            "email_smtp_user",
            "email_smtp_password",
            "email_from_name",
            "email_from_address",
            "email_to",
            "email_cc",
            "email_bcc",
            "email_subject_template",
            "email_greeting",
            "email_intro_text",
            "email_perf_note",
            "email_storage_cloud_note",
            "email_storage_device_note",
            "email_closing",
            "email_signature",
        )
        overrides = {k: body[k] for k in email_setting_keys if k in body}
        if overrides:
            merged_ov = merge_masked_settings(overrides, db_path=db_path)
            if body.get("save_config", False):
                eff_settings = update_settings(merged_ov, db_path=db_path)
            else:
                eff_settings = {**get_settings(db_path), **merged_ov}
        else:
            eff_settings = get_settings(db_path)

        is_test = bool(body.get("is_test", False))
        override_to = (body.get("override_to") or "").strip() or None
        week_mode = (body.get("week_mode") or "").strip() or None
        week_start = (body.get("week_start") or "").strip() or None
        refresh_storage = body.get("refresh_storage")
        custom_subject = (body.get("custom_subject") or "").strip() or None
        custom_html = (body.get("custom_html") or "").strip() or None
        custom_plain_text = (body.get("custom_plain_text") or "").strip() or None
        trigger = "Tes Kirim Email Mingguan" if is_test else "Kirim Email Mingguan (Manual)"

        res = execute_weekly_email_job(
            trigger_source=trigger,
            settings_override=eff_settings,
            week_mode=week_mode,
            custom_week_start=week_start,
            refresh_storage=refresh_storage if refresh_storage is not None else False,
            override_to=override_to,
            is_test=is_test,
            custom_subject=custom_subject,
            custom_html=custom_html,
            custom_plain_text=custom_plain_text,
            db_path=db_path,
        )
        return 200, res

    if method == "GET" and path == "/api/whatsapp/neonize/status":
        return 200, {"ok": True, **neonize_manager.get_status()}

    if method == "POST" and path == "/api/whatsapp/neonize/connect":
        return 200, {"ok": True, **neonize_manager.start()}

    if method == "POST" and path == "/api/whatsapp/neonize/logout":
        return 200, {"ok": True, **neonize_manager.logout()}

    if method == "POST" and path == "/api/whatsapp/send":
        settings = get_settings(db_path)
        override_keys = (
            "wa_provider",
            "neonize_target",
            "fonnte_token",
            "fonnte_target",
            "waha_url",
            "waha_session",
            "waha_chat_id",
            "waha_api_key",
            "webhook_url",
            "webhook_secret",
        )
        overrides = {
            k: body[k] for k in override_keys if k in body and body[k] not in (None, "", MASK)
        }
        if body.get("target"):
            eff_prov = (overrides.get("wa_provider") or settings.get("wa_provider") or "fonnte").lower().strip()
            if eff_prov == "neonize":
                overrides["neonize_target"] = str(body["target"]).strip()
            elif eff_prov == "fonnte":
                overrides["fonnte_target"] = str(body["target"]).strip()
            elif eff_prov == "waha":
                overrides["waha_chat_id"] = str(body["target"]).strip()

        if overrides and body.get("save_config", False):
            merged_save = merge_masked_settings(overrides, db_path=db_path)
            settings = update_settings(merged_save, db_path=db_path)
        else:
            settings = {**settings, **overrides}

        custom_msg = body.get("message")
        report = build_daily_report(
            report_date=body.get("report_date") or None, db_path=db_path
        )
        msg_to_send = custom_msg if custom_msg else report["report_text"]

        if body.get("via_wa_web"):
            target_label = str(body.get("target_label") or "WhatsApp Web / Aplikasi HP").strip()
            record_check_log(
                trigger_source="Kirim Defect List (WA Web / HP)",
                summary=report["summary"],
                wa_sent=True,
                wa_status=f"Dibuka di {target_label}",
                report_text=msg_to_send,
                db_path=db_path,
            )
            return 200, {"ok": True, "status": f"Laporan siap dikirim di {target_label}"}

        ok, status_msg = send_whatsapp_report(msg_to_send, settings)
        if not body.get("is_test"):
            record_check_log(
                trigger_source="Kirim Laporan WhatsApp",
                summary=report["summary"],
                wa_sent=ok,
                wa_status=status_msg,
                report_text=msg_to_send,
                db_path=db_path,
            )
        return 200, {"ok": ok, "status": status_msg}

    if method == "POST" and path == "/api/whatsapp/groups":
        settings = get_settings(db_path)
        clean_overrides = {
            k: v for k, v in body.items() if v not in (None, "", MASK)
        }
        merged = {**settings, **clean_overrides}
        sync_live = bool(body.get("sync_live", False))
        ok, groups, msg = list_whatsapp_groups(merged, sync_live)
        return 200, {"ok": ok, "groups": groups, "message": msg}

    if method == "POST" and path == "/api/agent/push":
        settings = get_settings(db_path)
        expected_key = (settings.get("agent_api_key") or "").strip()
        provided_key = (
            headers.get("X-Agent-Key") or headers.get("x-agent-key") or ""
        ).strip()
        if expected_key and provided_key != expected_key:
            return 401, {"ok": False, "error": "Invalid X-Agent-Key"}

        branch_id = body.get("branch_id")
        if not branch_id:
            return 400, {"ok": False, "error": "branch_id wajib ada"}

        raw_ch = body.get("channels") or {}
        ch_map = {int(k): bool(v) for k, v in raw_ch.items() if str(k).isdigit()}
        nvr_online = bool(body.get("nvr_online", True))
        err = str(body.get("error") or "")
        upd = apply_branch_scan_result(
            branch_id=branch_id,
            channel_status_map=ch_map,
            nvr_online=nvr_online,
            error_message=err,
            db_path=db_path,
        )
        return 200, {"ok": True, **upd}

    return 404, {"ok": False, "error": f"Endpoint tidak ditemukan: {method} {path}"}


class TCICCTVRequestHandler(BaseHTTPRequestHandler):
    db_path: str = DB_PATH

    def log_message(self, fmt: str, *args: Any) -> None:
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(
        self, status: int, data: Dict[str, Any], extra_headers: Optional[Dict[str, str]] = None
    ) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        self.end_headers()
        self.wfile.write(raw)

    def _send_html(self, status: int, html: str) -> None:
        raw = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _serve_static_file(self, filepath: str) -> None:
        if not os.path.isfile(filepath):
            self._send_json(404, {"ok": False, "error": "File tidak ditemukan"})
            return
        ctype, _ = mimetypes.guess_type(filepath)
        with open(filepath, "rb") as f:
            content = f.read()
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype or 'text/html'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(content)

    def do_HEAD(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in ("/health", "/api/health"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        hdrs = dict(self.headers)
        client_ip = self.client_address[0]

        if parsed.path in ("/health", "/api/health"):
            self._send_json(
                200,
                {
                    "ok": True,
                    "status": "healthy",
                    "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                },
            )
            return

        if parsed.path == "/login":
            self._send_html(200, LOGIN_PAGE_HTML)
            return

        if not is_request_authenticated(client_ip, hdrs, db_path=self.db_path):
            if parsed.path.startswith("/api/"):
                self._send_json(401, {"ok": False, "error": "Unauthorized: silakan login terlebih dahulu."})
            else:
                self._send_html(200, LOGIN_PAGE_HTML)
            return

        if parsed.path in ("/", "/index.html"):
            self._serve_static_file(os.path.join(STATIC_DIR, "index.html"))
            return
        if parsed.path.startswith("/static/"):
            rel = parsed.path[len("/static/"):]
            safe_path = os.path.normpath(os.path.join(STATIC_DIR, rel))
            if safe_path.startswith(os.path.normpath(STATIC_DIR)):
                self._serve_static_file(safe_path)
                return
        if parsed.path in ("/api/email/image/recap.png", "/api/email/image/storage.png"):
            try:
                qs = parse_qs(parsed.query)
                week_mode = (qs.get("week_mode") or [None])[0]
                week_start = (qs.get("week_start") or [None])[0]
                pkg = build_weekly_email_package(
                    week_mode=week_mode,
                    custom_week_start=week_start,
                    db_path=self.db_path,
                )
                is_recap = parsed.path.endswith("recap.png")
                payload = pkg["recap_png_bytes"] if is_recap else pkg["storage_png_bytes"]
                fname = pkg["recap_filename"] if is_recap else pkg["storage_filename"]
                ctype = pkg.get("recap_mime", "image/png") if is_recap else pkg.get("storage_mime", "image/png")
                disp_type = "inline" if (qs.get("inline") or ["0"])[0] in ("1", "true", "yes") else "attachment"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f"{disp_type}; filename=\"{fname}\"; filename*=UTF-8''{quote(fname)}")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Gagal membuat gambar PNG: {exc}"})
            return

        if parsed.path.startswith("/api/email/attachments/download/"):
            att_id = parsed.path[len("/api/email/attachments/download/"):].strip("/")
            qs = parse_qs(parsed.query)
            disp_type = "inline" if (qs.get("inline") or ["0"])[0] in ("1", "true", "yes") else "attachment"
            try:
                fname, ctype, payload = read_custom_email_attachment(att_id, db_path=self.db_path)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f"{disp_type}; filename=\"{fname}\"; filename*=UTF-8''{quote(fname)}")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
            except FileNotFoundError as exc:
                self._send_json(404, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Gagal mengunduh lampiran: {exc}"})
            return

        if parsed.path == "/api/backup/db":
            try:
                fd, tmp_path = tempfile.mkstemp(suffix=".db", prefix="tci_bkp_")
                os.close(fd)
                try:
                    src = sqlite3.connect(self.db_path, timeout=15)
                    dst = sqlite3.connect(tmp_path)
                    with dst:
                        src.backup(dst)
                    dst.close()
                    src.close()
                    with open(tmp_path, "rb") as f:
                        payload = f.read()
                finally:
                    try:
                        os.remove(tmp_path)
                    except Exception:
                        pass
                fname = f"cctv_tci_backup_{datetime.now().strftime('%Y-%m-%d')}.db"
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Gagal membuat backup database: {exc}"})
            return

        if parsed.path.startswith("/api/"):
            status, resp = dispatch_api_request(
                "GET",
                parsed.path,
                parse_qs(parsed.query),
                hdrs,
                {},
                db_path=self.db_path,
            )
            # Never expose team_access_code to external non-localhost browsers
            if parsed.path == "/api/dashboard" and not is_direct_localhost_request(client_ip, hdrs):
                if "online_info" in resp:
                    resp["online_info"].pop("team_access_code", None)
            self._send_json(status, resp)
            return
        self._send_json(404, {"ok": False, "error": "Halaman tidak ditemukan"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        hdrs = dict(self.headers)
        client_ip = self.client_address[0]

        length = int(self.headers.get("Content-Length") or 0)
        if length > 50 * 1024 * 1024:
            self._send_json(413, {"ok": False, "error": "Ukuran file terlalu besar (maks 50 MB)."})
            return
        raw_body = self.rfile.read(length) if length > 0 else b"{}"

        if parsed.path == "/api/email/attachments/upload":
            if not is_request_authenticated(client_ip, hdrs, db_path=self.db_path):
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            qs = parse_qs(parsed.query)
            fname = (qs.get("filename") or [hdrs.get("X-Filename") or ""])[0]
            slot = (qs.get("slot") or ["custom"])[0].strip().lower()
            replace_id = (qs.get("replace_id") or [""])[0].strip() or None
            try:
                if slot in ("recap", "storage"):
                    saved = upload_builtin_ss_override(slot, fname, raw_body, db_path=self.db_path)
                    self._send_json(200, {"ok": True, "slot": slot, "attachment": saved})
                else:
                    saved = upload_custom_email_attachment(
                        fname, raw_body, replace_id=replace_id, db_path=self.db_path
                    )
                    self._send_json(200, {"ok": True, "slot": "custom", "attachment": saved})
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Gagal upload lampiran: {exc}"})
            return

        if parsed.path == "/api/backup/restore":
            if not is_request_authenticated(client_ip, hdrs, db_path=self.db_path):
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return
            if len(raw_body) < 100 or raw_body[:16] != b"SQLite format 3\x00":
                self._send_json(400, {"ok": False, "error": "File tidak valid (harus file backup SQLite .db yang asli)."})
                return
            fd, tmp_path = tempfile.mkstemp(suffix=".db", prefix="tci_restore_")
            os.close(fd)
            try:
                with open(tmp_path, "wb") as f:
                    f.write(raw_body)
                chk_conn = sqlite3.connect(tmp_path)
                tables = {
                    r[0]
                    for r in chk_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if not {"branches", "cameras", "settings"}.issubset(tables):
                    chk_conn.close()
                    self._send_json(400, {"ok": False, "error": "Struktur tabel database TCI tidak lengkap."})
                    return
                br_cnt = chk_conn.execute("SELECT COUNT(*) FROM branches").fetchone()[0]
                chk_conn.close()

                # Save safety backup before overwriting
                safety_path = self.db_path + ".before_restore"
                try:
                    cur_src = sqlite3.connect(self.db_path, timeout=15)
                    cur_dst = sqlite3.connect(safety_path)
                    with cur_dst:
                        cur_src.backup(cur_dst)
                    cur_dst.close()
                    cur_src.close()
                except Exception:
                    pass

                # Restore cleanly into live DB using sqlite3 backup API (WAL-safe)
                in_src = sqlite3.connect(tmp_path, timeout=15)
                in_dst = sqlite3.connect(self.db_path, timeout=15)
                with in_dst:
                    in_src.backup(in_dst)
                in_dst.close()
                in_src.close()
                init_db(self.db_path)
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "branches": br_cnt,
                        "message": f"Database berhasil dipulihkan ({br_cnt} cabang & seluruh riwayat aktif)!",
                    },
                )
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": f"Gagal restore database: {exc}"})
            finally:
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return

        try:
            body = json.loads(raw_body.decode("utf-8") or "{}")
        except Exception:
            body = {}

        if parsed.path == "/api/auth/login":
            settings = get_settings(self.db_path)
            expected_code = str(settings.get("team_access_code") or "tci2026").strip()
            submitted = str(body.get("code") or "").strip()
            if hmac.compare_digest(submitted, expected_code):
                tok = make_auth_token(expected_code)
                req_host = (hdrs.get("Host") or hdrs.get("host") or "").split(":")[0].strip().lower()
                is_https = (
                    (hdrs.get("X-Forwarded-Proto") or hdrs.get("x-forwarded-proto") or "")
                    .strip()
                    .lower()
                    == "https"
                    or req_host.endswith(".ts.net")
                )
                secure_flag = "; Secure" if is_https else ""
                cookie = f"tci_session={tok}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax{secure_flag}"
                self._send_json(200, {"ok": True}, extra_headers={"Set-Cookie": cookie})
            else:
                self._send_json(401, {"ok": False, "error": "Kode akses salah"})
            return

        # Allow /api/agent/push via X-Agent-Key without browser cookie
        if parsed.path != "/api/agent/push" and not is_request_authenticated(
            client_ip, hdrs, db_path=self.db_path
        ):
            self._send_json(401, {"ok": False, "error": "Unauthorized"})
            return

        status, resp = dispatch_api_request(
            "POST",
            parsed.path,
            parse_qs(parsed.query),
            hdrs,
            body,
            db_path=self.db_path,
        )
        self._send_json(status, resp)


def _is_port_in_use_anywhere(port: int) -> bool:
    if port == 0:
        return False
    for fam, addr in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(fam, socket.SOCK_STREAM) as s:
                s.settimeout(0.25)
                if s.connect_ex((addr, port)) == 0:
                    return True
        except OSError:
            pass
    return False


class DualStackHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except Exception:
                pass
        if self.address_family == socket.AF_INET6:
            try:
                self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except Exception:
                pass
        super().server_bind()


def create_bound_server(
    host: str, preferred_port: int, strict_port: bool = False
) -> Tuple[ThreadingHTTPServer, int]:
    candidate_ports = [preferred_port] if strict_port else [preferred_port, 8787, 8788, 8890, 0]
    seen = set()
    for port in candidate_ports:
        if port in seen:
            continue
        seen.add(port)
        if not strict_port and _is_port_in_use_anywhere(port):
            logger.warning("Port %s sudah dipakai servis lain di PC ini, beralih ke port lain...", port)
            continue
        if host in ("0.0.0.0", "::", "localhost"):
            try:
                cls = type(
                    "DualStackV6Server",
                    (DualStackHTTPServer,),
                    {"address_family": socket.AF_INET6},
                )
                srv = cls(("::", port), TCICCTVRequestHandler)
                actual_port = srv.server_address[1]
                return srv, actual_port
            except OSError:
                pass
        try:
            bind_host = "0.0.0.0" if host in ("::", "localhost") else host
            srv = DualStackHTTPServer((bind_host, port), TCICCTVRequestHandler)
            actual_port = srv.server_address[1]
            return srv, actual_port
        except OSError as exc:
            logger.warning("Port %s tidak dapat di-bind (%s), mencoba port berikutnya...", port, exc)
            continue
    raise RuntimeError("Tidak dapat menemukan port kosong untuk server web.")


def apply_env_bootstrap(db_path: str = DB_PATH) -> None:
    """Optionally seeds sensitive config from environment variables for Cloud deployments."""
    settings = get_settings(db_path)
    updates: Dict[str, Any] = {}

    env_code = (os.environ.get("TCI_TEAM_ACCESS_CODE") or "").strip()
    if env_code and settings.get("team_access_code") in ("", "tci2026"):
        updates["team_access_code"] = env_code

    env_hik_user = (os.environ.get("TCI_HIK_USERNAME") or "").strip()
    env_hik_pass = (os.environ.get("TCI_HIK_PASSWORD") or "").strip()
    if env_hik_user and env_hik_pass:
        accounts = list(settings.get("hikconnect_accounts") or [])
        has_existing = any(a.get("username") and a.get("password") for a in accounts)
        if not has_existing:
            updates["hikconnect_accounts"] = [
                {
                    "id": "default",
                    "label": "Akun Utama Hik-Connect TCI",
                    "username": env_hik_user,
                    "password": env_hik_pass,
                    "base_url": (os.environ.get("TCI_HIK_BASE_URL") or "https://apiisgp.hik-connect.com").strip(),
                }
            ]

    env_fonnte_token = (os.environ.get("TCI_FONNTE_TOKEN") or "").strip()
    if env_fonnte_token and not settings.get("fonnte_token"):
        updates["fonnte_token"] = env_fonnte_token

    env_fonnte_target = (os.environ.get("TCI_FONNTE_TARGET") or "").strip()
    if env_fonnte_target and not settings.get("fonnte_target"):
        updates["fonnte_target"] = env_fonnte_target

    if updates:
        update_settings(updates, db_path=db_path)
        logger.info("Konfigurasi awal berhasil dimuat dari environment variables (%s).", ", ".join(updates.keys()))


def main() -> None:
    global _SERVER_BOUND_PORT
    env_port_raw = (os.environ.get("PORT") or "").strip()
    default_port = int(env_port_raw) if env_port_raw.isdigit() else 8787
    default_host = os.environ.get("HOST", "::")
    env_online = (os.environ.get("TCI_ONLINE") or "").strip().lower() in ("1", "true", "yes")

    parser = argparse.ArgumentParser(description="TCI All-Branch Automated CCTV Monitor Server")
    parser.add_argument("--host", default=default_host, help="Bind host (default :: dual-stack IPv4+IPv6)")
    parser.add_argument("--port", type=int, default=default_port, help="Port Web Dashboard (default $PORT atau 8787)")
    parser.add_argument("--online", action="store_true", default=env_online, help="Otomatis nyalakan link publik HTTPS (Cloudflare Tunnel)")
    parser.add_argument("--open-browser", action="store_true", help="Otomatis buka browser setelah server siap")
    args = parser.parse_args()

    init_db(DB_PATH)
    apply_env_bootstrap(DB_PATH)
    # Auto-connect local Python Neonize WhatsApp engine if configured or previously linked
    try:
        _boot_settings = get_settings(DB_PATH)
        if (_boot_settings.get("wa_provider") or "").lower().strip() == "neonize" or neonize_manager.has_saved_session():
            neonize_manager.start()
    except Exception as _ne_exc:
        logger.warning("Gagal auto-start Neonize WA saat boot: %s", _ne_exc)
    stop_event = threading.Event()
    sched_thread = threading.Thread(
        target=daily_scheduler_worker,
        args=(stop_event, DB_PATH),
        name="tci-daily-scheduler",
        daemon=True,
    )
    sched_thread.start()

    strict_port = bool(env_port_raw.isdigit())
    server, bound_port = create_bound_server(args.host, args.port, strict_port=strict_port)
    _SERVER_BOUND_PORT = bound_port
    lan_ip = get_lan_ip()
    logger.info("===========================================================")
    logger.info("  TCI ALL-BRANCH CCTV AUTOMATED MONITOR SERVER (24/7)")
    logger.info("  Lokal PC Server  : http://localhost:%s", bound_port)
    logger.info("  WiFi / LAN Kantor: http://%s:%s", lan_ip, bound_port)
    logger.info("===========================================================")

    if args.online:
        tunnel_manager.start(bound_port)

    if args.open_browser:
        import webbrowser
        threading.Timer(0.6, lambda: webbrowser.open(f"http://localhost:{bound_port}")).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Menghentikan server...")
    finally:
        stop_event.set()
        try:
            neonize_manager.stop()
        except Exception:
            pass
        tunnel_manager.stop(bound_port)
        server.server_close()


if __name__ == "__main__":
    main()
