"""
Multi-Mode Hikvision Status Checker & 1-Account Auto-Matcher Engine for TCI CCTV Monitor:
  1. Hik-Connect Cloud P2P (`hikconnect` v3.5+ with custom fixed pagination `offset += len(batch)`
     so Hik-Connect's 8-device page cap on `apiisgp.hik-connect.com` never drops devices 9..15+,
     and `signalStatus != 2` filtering so unconfigured/empty NVR slots are automatically excluded
     and `cam1..camN` matches the exact tile numbering in the Hik-Connect app!).
  2. Hikvision Local ISAPI (`HTTPDigestAuth` via `requests` in parallel threadpool).
  3. Branch Mini-Agent Push (`branch_agent.py` -> Central Server HTTP POST fallback).
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import logging
import re
import threading
import uuid
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from requests.auth import HTTPDigestAuth

from database import (
    DB_PATH,
    apply_branch_scan_result,
    compute_estimated_record_days,
    get_all_branches_with_cameras,
    get_settings,
    save_branch_config,
    save_device_storage_result,
    save_playback_archive_for_date,
)

logger = logging.getLogger("tci_cctv.checkers")


BRANCH_MATCH_KEYWORDS: Dict[str, List[List[str]]] = {
    "plb_jkt_denpasar": [
        ["plb", "denpasar"],
        ["plb", "jkt"],
        ["plb", "jakarta"],
    ],
    "tpp_jkt_denpasar": [
        ["tpp", "denpasar"],
        ["tpp", "jkt"],
        ["tpp", "jakarta"],
        ["tpp"],
    ],
    "plb_cakung": [
        ["cakung"],
        ["yard", "cakung"],
    ],
    "plb_marunda_makmur": [
        ["plb", "marunda"],
        ["plb", "mm"],
    ],
    "gu_marunda_makmur": [
        ["gu", "marunda"],
        ["gudang", "umum", "marunda"],
        ["gu", "mm"],
    ],
    "gudang_shantui": [
        ["shantui"],
    ],
    "warehouse_mm": [
        ["warehouse", "mm"],
        ["wh", "mm"],
        ["warehouse", "marunda"],
        ["warehouse"],
    ],
    "plb_medan_1": [
        ["medan", "1"],
        ["medan", "i"],
        ["medan1"],
    ],
    "plb_medan_2": [
        ["medan", "2"],
        ["medan", "ii"],
        ["medan2"],
    ],
    "plb_gresik": [
        ["plb", "gresik"],
    ],
    "gu_gresik": [
        ["gu", "gresik"],
        ["gudang", "umum", "gresik"],
    ],
    "pkr": [
        ["pkr"],
        ["pekanbaru"],
    ],
    "morowali": [
        ["morowali"],
    ],
    "balikpapan": [
        ["balikpapan"],
        ["bpp"],
    ],
}


def _normalize_tokens(text: str) -> List[str]:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    return cleaned.split() if cleaned else []


def _translate_hikconnect_exception(exc: Exception) -> str:
    msg = str(exc)
    cls_name = exc.__class__.__name__
    if "CaptchaRequired" in cls_name or "CAPTCHA" in msg.upper():
        return (
            "Hik-Connect meminta verifikasi keamanan CAPTCHA pada akun ini. "
            "Silakan login sekali lewat aplikasi/web resmi Hik-Connect untuk memulihkan sesi normal, "
            "atau gunakan akun email khusus viewer (Share Device)."
        )
    if "terminal binding" in msg.lower() or "6002" in msg:
        return (
            "Akun Hik-Connect mengaktifkan 'Terminal Binding' (Verifikasi Perangkat Baru). "
            "Buka aplikasi Hik-Connect di HP -> Saya (Me) -> Pengaturan -> Keamanan Akun -> "
            "matikan sementara 'Terminal Binding', lalu klik Deteksi lagi."
        )
    if "wrong username/password" in msg.lower():
        return (
            "Login Hik-Connect ditolak: pastikan Username/Email/No.HP "
            "dan Password sudah benar."
        )
    return msg


class HikConnectSessionManager:
    """
    Keeps persistent authenticated Hik-Connect sessions alive in memory on a dedicated
    background asyncio loop and uses `refresh_login()` before JWT expiration.
    """

    def __init__(self) -> None:
        self._clients: Dict[str, Any] = {}
        self._creds_fingerprint: Dict[str, Tuple[str, str]] = {}
        self._thread_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_thread: Optional[threading.Thread] = None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is not None and self._loop.is_running():
            return self._loop
        loop = asyncio.new_event_loop()

        def _runner() -> None:
            asyncio.set_event_loop(loop)
            loop.run_forever()

        t = threading.Thread(target=_runner, name="hikconnect-loop", daemon=True)
        t.start()
        self._loop = loop
        self._loop_thread = t
        return loop

    def fetch_account_inventory_sync(
        self, account_cfg: Dict[str, Any], force_relogin: bool = False
    ) -> Dict[str, Dict[str, Any]]:
        with self._thread_lock:
            loop = self._ensure_loop()
            fut = asyncio.run_coroutine_threadsafe(
                self._fetch_account_inventory_async(account_cfg, force_relogin),
                loop,
            )
            try:
                return fut.result(timeout=60)
            except Exception as exc:
                raise RuntimeError(_translate_hikconnect_exception(exc)) from exc

    async def _ensure_client(self, account_cfg: Dict[str, Any]) -> Any:
        try:
            from hikconnect.api import HikConnect
        except ImportError as exc:
            raise RuntimeError(
                "Library 'hikconnect' belum terpasang. Jalankan: pip install hikconnect"
            ) from exc

        acc_id = account_cfg.get("id", "default")
        username = (account_cfg.get("username") or "").strip()
        password = account_cfg.get("password") or ""

        if not username or not password:
            raise ValueError("Username/Email dan Password Hik-Connect belum diisi.")

        if username.startswith("08") and username.isdigit():
            username = "62" + username[1:]
        elif username.startswith("+62") and username[1:].isdigit():
            username = username[1:]

        fp = (username, password)
        client = self._clients.get(acc_id)

        if client is not None and self._creds_fingerprint.get(acc_id) == fp:
            if hasattr(client, "is_refresh_login_needed") and client.is_refresh_login_needed():
                try:
                    await client.refresh_login()
                    return client
                except Exception as exc:
                    logger.warning("Gagal refresh_login Hik-Connect (%s), login ulang...", exc)
                    try:
                        await client.close()
                    except Exception:
                        pass
                    self._clients.pop(acc_id, None)
            else:
                return client

        if client is not None:
            try:
                await client.close()
            except Exception:
                pass
            self._clients.pop(acc_id, None)

        new_client = HikConnect()
        await new_client.__aenter__()
        try:
            await new_client.login(username, password)
        except Exception:
            try:
                await new_client.close()
            except Exception:
                pass
            raise

        self._clients[acc_id] = new_client
        self._creds_fingerprint[acc_id] = fp
        return new_client

    async def _get_all_devices_fixed_pagination(self, client: Any) -> List[Dict[str, Any]]:
        """
        Replaces `client.get_devices()` to fix upstream pagination bug in `tomasbedrich/hikconnect`:
        Hik-Connect's `apiisgp.hik-connect.com` server caps each page at 8 devices even when `limit=50`
        is requested; incrementing `offset += 50` skipped devices 8..49!
        Here we increment `offset += len(batch)` so ALL devices (15+) are fetched reliably.
        """
        limit = 50
        offset = 0
        has_next = True
        seen_serials: Set[str] = set()
        devices: List[Dict[str, Any]] = []

        while has_next:
            url = (
                f"{client.BASE_URL}/v3/userdevices/v1/devices/pagelist"
                f"?groupId=-1&limit={limit}&offset={offset}"
                f"&filter=TIME_PLAN,CONNECTION,SWITCH,STATUS,STATUS_EXT,WIFI,NODISTURB,P2P,KMS,HIDDNS"
            )
            async with client.client.get(url) as res:
                res_json = await res.json()

            batch = res_json.get("deviceInfos") or []
            if not batch:
                break

            for raw_dev in batch:
                parsed = client._parse_device(raw_dev, res_json)
                s = parsed.get("serial")
                if s and s not in seen_serials:
                    # Authoritative Hik-Connect online status check:
                    # `statusInfos.globalStatus` is NOT a reliable online flag (it can be 0 while
                    # an NVR is 100% online, OR stay stale at 1 after an NVR goes offline!).
                    # Real online status lives in `raw_dev["status"]` (1=online, 2/0=offline)
                    # and `statusInfos[serial]["optionals"]["OnlineStatus"]` ("1"=online, "2"=offline).
                    raw_status = raw_dev.get("status")
                    st_info = (res_json.get("statusInfos") or {}).get(s) or {}
                    opt_online = str(
                        (st_info.get("optionals") or {}).get("OnlineStatus") or ""
                    ).strip()

                    raw_is_online: Optional[bool] = None
                    if raw_status is not None and str(raw_status).strip() != "":
                        try:
                            raw_is_online = int(raw_status) == 1
                        except Exception:
                            pass

                    opt_is_online: Optional[bool] = None
                    if opt_online in ("0", "1", "2"):
                        opt_is_online = opt_online == "1"

                    if raw_is_online is not None and opt_is_online is not None:
                        is_online = raw_is_online and opt_is_online
                    elif raw_is_online is not None:
                        is_online = raw_is_online
                    elif opt_is_online is not None:
                        is_online = opt_is_online
                    else:
                        is_online = True if parsed.get("is_online") is None else bool(parsed.get("is_online"))

                    parsed["is_online"] = is_online
                    parsed["raw_status"] = raw_status
                    parsed["opt_online"] = opt_online
                    parsed["offline_time"] = str(raw_dev.get("offlineTime") or "")
                    seen_serials.add(s)
                    devices.append(parsed)

            offset += len(batch)
            has_next = bool((res_json.get("page") or {}).get("hasNext"))

        logger.info("Hik-Connect: berhasil membaca total %d perangkat NVR/DVR.", len(devices))
        return devices

    async def _fetch_account_inventory_async(
        self, account_cfg: Dict[str, Any], force_relogin: bool = False
    ) -> Dict[str, Dict[str, Any]]:
        acc_id = account_cfg.get("id", "default")
        if force_relogin and acc_id in self._clients:
            old = self._clients.pop(acc_id, None)
            if old:
                try:
                    await old.close()
                except Exception:
                    pass

        client = await self._ensure_client(account_cfg)
        try:
            devices = await self._get_all_devices_fixed_pagination(client)
        except Exception as exc:
            logger.warning("Session Hik-Connect kedaluwarsa (%s), mencoba login ulang...", exc)
            old = self._clients.pop(acc_id, None)
            if old:
                try:
                    await old.close()
                except Exception:
                    pass
            client = await self._ensure_client(account_cfg)
            devices = await self._get_all_devices_fixed_pagination(client)

        sem = asyncio.Semaphore(6)

        async def fetch_one_device(dev: Dict[str, Any]) -> Optional[Tuple[str, Dict[str, Any]]]:
            serial = str(dev.get("serial") or "").strip()
            if not serial:
                return None
            async with sem:
                cams = [c async for c in client.get_cameras(serial)]

            cams_sorted = sorted(cams, key=lambda x: int(x.get("channel_number") or 0))
            ch_map: Dict[int, bool] = {}
            installed_channels: List[int] = []
            shown_channels: List[int] = []
            raw_cams: List[Dict[str, Any]] = []
            cam_names: List[str] = []

            for c in cams_sorted:
                ch_no = int(c.get("channel_number") or 0)
                if ch_no <= 0:
                    continue
                sig_status = c.get("signal_status")
                is_shown = c.get("is_shown", 1)
                cname = str(c.get("name") or f"Camera {ch_no}")

                # In Hikvision Cloud API:
                #   signal_status == 1 -> Camera ONLINE
                #   signal_status == 0 -> Camera OFFLINE (installed camera has video loss / dead)
                #   signal_status == 2 -> Empty/unconfigured NVR channel slot (hidden by Hik-Connect app!)
                is_online = sig_status == 1
                ch_map[ch_no] = is_online

                if is_shown == 1:
                    shown_channels.append(ch_no)
                if sig_status != 2 and is_shown == 1:
                    installed_channels.append(ch_no)
                    cam_names.append(cname)

                raw_cams.append(
                    {
                        "channel_number": ch_no,
                        "name": cname,
                        "signal_status": sig_status,
                        "is_online": is_online,
                        "is_installed": (sig_status != 2 and is_shown == 1),
                        "is_shown": is_shown,
                    }
                )

            dev_online_val = dev.get("is_online")
            nvr_online = True if dev_online_val is None else bool(dev_online_val)

            # Live Cloud ISAPI verification directly against the NVR hardware (two-way ground truth):
            # 1) Gets zero-lag real-time per-camera online/offline status directly from the NVR.
            # 2) Catches NVRs that just went offline before Hik-Connect Cloud's pagelist cache updates.
            # 3) Rescues NVRs that are actually LIVE right now even if Hik-Connect's pagelist cache
            #    briefly reported offline/stale status.
            if nvr_online:
                try:
                    async with sem:
                        isapi_xml = await self._raw_isapi_xml(
                            client, serial, "GET /ISAPI/ContentMgmt/InputProxy/channels/status"
                        )
                    live_map = parse_hikvision_isapi_input_proxy_xml(isapi_xml)
                    if live_map:
                        for ch_k, ch_on in live_map.items():
                            ch_map[ch_k] = bool(ch_on)
                        for rc in raw_cams:
                            cno = rc["channel_number"]
                            if cno in live_map:
                                rc["is_online"] = bool(live_map[cno])
                except Exception as exc1:
                    # Double-check with /ISAPI/System/status (distinguishes truly offline NVR
                    # from analog DVRs that simply don't expose InputProxy/channels/status,
                    # and retries once to avoid false offline on transient cloud blips).
                    err1 = str(exc1).lower()
                    if any(tok in err1 for tok in ("resultcode=-1", "20007", "20002", "timeout", "offline")):
                        sys_ok = False
                        last_sys_exc: Optional[Exception] = None
                        for attempt in range(2):
                            try:
                                if attempt > 0:
                                    await asyncio.sleep(0.5)
                                async with sem:
                                    await self._raw_isapi_xml(
                                        client, serial, "GET /ISAPI/System/status"
                                    )
                                sys_ok = True
                                break
                            except Exception as exc2:
                                last_sys_exc = exc2
                        if not sys_ok:
                            logger.warning(
                                "NVR %s (%s) tidak merespons live Cloud ISAPI (%s) -> ditandai OFFLINE.",
                                dev.get("name") or serial,
                                serial,
                                last_sys_exc,
                            )
                            nvr_online = False
            else:
                # Cloud pagelist says offline -> verify with a live hardware probe so stale cloud
                # status NEVER causes a false NVR OFFLINE when the NVR is actually reachable!
                try:
                    async with sem:
                        isapi_xml = await self._raw_isapi_xml(
                            client, serial, "GET /ISAPI/ContentMgmt/InputProxy/channels/status"
                        )
                    live_map = parse_hikvision_isapi_input_proxy_xml(isapi_xml)
                    if live_map:
                        nvr_online = True
                        for ch_k, ch_on in live_map.items():
                            ch_map[ch_k] = bool(ch_on)
                        for rc in raw_cams:
                            cno = rc["channel_number"]
                            if cno in live_map:
                                rc["is_online"] = bool(live_map[cno])
                        logger.info(
                            "NVR %s (%s) merespons live Cloud ISAPI walau cache cloud offline -> dipulihkan ONLINE.",
                            dev.get("name") or serial,
                            serial,
                        )
                except Exception:
                    try:
                        async with sem:
                            sys_xml = await self._raw_isapi_xml(
                                client, serial, "GET /ISAPI/System/status"
                            )
                        if sys_xml and "<" in sys_xml:
                            nvr_online = True
                            logger.info(
                                "NVR %s (%s) merespons /ISAPI/System/status -> dipulihkan ONLINE.",
                                dev.get("name") or serial,
                                serial,
                            )
                    except Exception:
                        pass

            if not nvr_online:
                for ch_k in list(ch_map.keys()):
                    ch_map[ch_k] = False
                for rc in raw_cams:
                    rc["is_online"] = False

            online_count = (
                sum(1 for ch in installed_channels if ch_map.get(ch))
                if nvr_online
                else 0
            )

            return serial, {
                "serial": serial,
                "name": dev.get("name") or serial,
                "type": dev.get("type") or "Hikvision NVR/DVR",
                "version": dev.get("version") or "",
                "nvr_online": nvr_online,
                "channels": ch_map,
                "installed_channels": installed_channels,
                "shown_channels": shown_channels,
                "all_channels": sorted(ch_map.keys()),
                "online_channel_count": online_count,
                "camera_names_sample": cam_names[:8],
                "raw_cameras": raw_cams,
            }

        fetched = await asyncio.gather(*(fetch_one_device(d) for d in devices))
        inventory: Dict[str, Dict[str, Any]] = {}
        for item in fetched:
            if item is not None:
                inventory[item[0]] = item[1]
        return inventory

    async def _isapi_has_playback_on_date(
        self,
        client: Any,
        device_serial: str,
        channel_number: int,
        date_iso: str,
        global_sem: asyncio.Semaphore,
        nvr_sem: asyncio.Semaphore,
    ) -> Tuple[bool, Optional[bool], str]:
        """
        Queries real NVR HDD playback recordings via Hik-Connect Cloud ISAPI
        (`POST /ISAPI/ContentMgmt/search`) for a single channel on `date_iso` (YYYY-MM-DD).
        Returns `(call_ok, has_recording, error_msg)`.
        """
        track_id = int(channel_number) * 100 + 1
        xml_body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            "<CMSearchDescription>"
            f"<searchID>{uuid.uuid4()}</searchID>"
            f"<trackList><trackID>{track_id}</trackID></trackList>"
            "<timeSpanList><timeSpan>"
            f"<startTime>{date_iso}T00:00:00Z</startTime>"
            f"<endTime>{date_iso}T23:59:59Z</endTime>"
            "</timeSpan></timeSpanList>"
            "<maxResults>1</maxResults>"
            "<searchResultPostion>0</searchResultPostion>"
            "<metadataList><metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor></metadataList>"
            "</CMSearchDescription>"
        )
        async with global_sem:
            async with nvr_sem:
                last_err = ""
                for attempt in range(2):
                    try:
                        res = await client._isapi(
                            device_serial,
                            "POST /ISAPI/ContentMgmt/search",
                            body=xml_body,
                        )
                        num = int(res.get("numOfMatches") or 0)
                        return True, num > 0, ""
                    except Exception as exc:
                        last_err = str(exc)
                        if attempt == 0:
                            await asyncio.sleep(0.35)
                return False, None, last_err[:120]

    async def _find_playback_offline_since(
        self,
        client: Any,
        device_serial: str,
        channel_number: int,
        target_iso: str,
        global_sem: asyncio.Semaphore,
        nvr_sem: asyncio.Semaphore,
    ) -> str:
        """
        Determines whether a camera with no playback on `target_iso` is a NEW defect
        (`TEMUAN` -> `target_iso`) or a PRIOR defect (`CCTV PENDING` -> earlier date)
        by checking `target_iso - 1` and, if also absent, binary-searching up to 30 days back.
        """
        target_dt = datetime.strptime(target_iso, "%Y-%m-%d").date()
        prev_iso = (target_dt - timedelta(days=1)).strftime("%Y-%m-%d")

        ok_prev, has_prev, _ = await self._isapi_has_playback_on_date(
            client, device_serial, channel_number, prev_iso, global_sem, nvr_sem
        )
        if not ok_prev or has_prev:
            return target_iso

        lo = 1
        hi = 30
        ok_hi, has_hi, _ = await self._isapi_has_playback_on_date(
            client,
            device_serial,
            channel_number,
            (target_dt - timedelta(days=hi)).strftime("%Y-%m-%d"),
            global_sem,
            nvr_sem,
        )
        if ok_hi and not has_hi:
            return (target_dt - timedelta(days=hi)).strftime("%Y-%m-%d")

        for _ in range(5):
            if hi - lo <= 1:
                break
            mid = (lo + hi) // 2
            mid_iso = (target_dt - timedelta(days=mid)).strftime("%Y-%m-%d")
            ok_m, has_m, _ = await self._isapi_has_playback_on_date(
                client, device_serial, channel_number, mid_iso, global_sem, nvr_sem
            )
            if not ok_m:
                break
            if has_m:
                hi = mid
            else:
                lo = mid
        return (target_dt - timedelta(days=lo)).strftime("%Y-%m-%d")

    async def _check_playback_for_date_async(
        self,
        account_cfg: Dict[str, Any],
        branches: List[Dict[str, Any]],
        target_date: str,
    ) -> Dict[str, Any]:
        acc_id = account_cfg.get("id", "default")
        client = await self._ensure_client(account_cfg)
        try:
            first_sn = next(
                (
                    (b.get("device_serial") or "").split(",")[0].strip()
                    for b in branches
                    if (b.get("device_serial") or "").strip()
                ),
                "",
            )
            if first_sn:
                await client._isapi(first_sn, "GET /ISAPI/System/deviceInfo")
        except Exception as exc:
            logger.warning("Session Hik-Connect ISAPI kedaluwarsa (%s), login ulang...", exc)
            old = self._clients.pop(acc_id, None)
            if old:
                try:
                    await old.close()
                except Exception:
                    pass
            client = await self._ensure_client(account_cfg)

        today_iso = datetime.now().strftime("%Y-%m-%d")
        global_sem = asyncio.Semaphore(28)

        async def check_one_branch(b: Dict[str, Any]) -> Dict[str, Any]:
            bid = b["id"]
            serials = [
                s.strip()
                for s in (b.get("device_serial") or "").split(",")
                if s.strip()
            ]
            if not serials:
                return {
                    "branch_id": bid,
                    "short_name": b["short_name"],
                    "status": "skipped_unconfigured",
                    "cameras": [],
                    "retention_warning": "",
                    "errors": 0,
                }
            primary_sn = serials[0]
            nvr_sem = asyncio.Semaphore(4)
            cams = b.get("cameras") or []

            probe_tasks = [
                self._isapi_has_playback_on_date(
                    client, primary_sn, int(c["channel_number"]), target_date, global_sem, nvr_sem
                )
                for c in cams
            ]
            probe_results = await asyncio.gather(*probe_tasks)

            err_count = sum(1 for ok_c, _, _ in probe_results if not ok_c)
            if err_count == len(cams) and len(cams) > 0:
                first_err = next((e for ok_c, _, e in probe_results if not ok_c), "ISAPI gagal")
                return {
                    "branch_id": bid,
                    "short_name": b["short_name"],
                    "status": "error",
                    "message": first_err,
                    "cameras": [],
                    "retention_warning": "",
                    "errors": err_count,
                }

            on_count = sum(1 for ok_c, has_r, _ in probe_results if ok_c and has_r)
            retention_warning = ""
            if on_count == 0 and len(cams) >= 4 and err_count == 0:
                ok_t, has_t, _ = await self._isapi_has_playback_on_date(
                    client, primary_sn, int(cams[0]["channel_number"]), today_iso, global_sem, nvr_sem
                )
                if ok_t and has_t:
                    retention_warning = (
                        f"Seluruh channel {b['short_name']} tanpa rekaman pada {target_date} "
                        f"(kemungkinan di luar masa retensi HDD NVR)."
                    )

            async def build_cam_entry(
                c: Dict[str, Any], probe: Tuple[bool, Optional[bool], str]
            ) -> Dict[str, Any]:
                ok_c, has_rec, _ = probe
                cnum = int(c["cam_num"])
                ch_no = int(c["channel_number"])
                if not ok_c:
                    db_on = 1 if c.get("is_online") == 1 else 0
                    return {
                        **dict(c),
                        "cam_num": cnum,
                        "channel_number": ch_no,
                        "is_online": db_on,
                        "offline_since": c.get("offline_since") if not db_on else None,
                    }
                if has_rec:
                    return {
                        **dict(c),
                        "cam_num": cnum,
                        "channel_number": ch_no,
                        "is_online": 1,
                        "offline_since": None,
                        "resolved_display_date": None,
                        "resolved_on_report_date": None,
                    }
                known_off = c.get("offline_since") or c.get("last_offline_since")
                if known_off and known_off <= target_date:
                    eff_off_since = known_off
                elif retention_warning:
                    eff_off_since = target_date
                else:
                    eff_off_since = await self._find_playback_offline_since(
                        client, primary_sn, ch_no, target_date, global_sem, nvr_sem
                    )
                return {
                    **dict(c),
                    "cam_num": cnum,
                    "channel_number": ch_no,
                    "is_online": 0,
                    "offline_since": eff_off_since,
                    "resolved_display_date": None,
                    "resolved_on_report_date": None,
                }

            built_cams = await asyncio.gather(
                *(build_cam_entry(c, pr) for c, pr in zip(cams, probe_results))
            )
            return {
                "branch_id": bid,
                "short_name": b["short_name"],
                "status": "ok",
                "cameras": list(built_cams),
                "retention_warning": retention_warning,
                "errors": err_count,
            }

        branch_res = await asyncio.gather(*(check_one_branch(b) for b in branches))
        return {"branches": list(branch_res)}

    def check_playback_for_date_sync(
        self,
        account_cfg: Dict[str, Any],
        branches: List[Dict[str, Any]],
        target_date: str,
    ) -> Dict[str, Any]:
        with self._thread_lock:
            loop = self._ensure_loop()
            fut = asyncio.run_coroutine_threadsafe(
                self._check_playback_for_date_async(account_cfg, branches, target_date),
                loop,
            )
            try:
                return fut.result(timeout=180)
            except Exception as exc:
                raise RuntimeError(_translate_hikconnect_exception(exc)) from exc

    async def _raw_isapi_xml(
        self,
        client: Any,
        device_serial: str,
        request_line: str,
        body: str = "",
    ) -> str:
        """Executes raw Hik-Connect Cloud ISAPI returning full XML (preserving repeating tags like <hdd>)."""
        url = f"{client.BASE_URL}/api/device/isapi"
        form = {
            "subSerial": device_serial,
            "cmdId": "19713",
            "transmissionData": f"{request_line}\r\n{body}",
        }
        async with client.client.post(url, data=form, timeout=client.ISAPI_TIMEOUT) as res:
            res_json = await res.json()
        if str(res_json.get("resultCode")) != "0":
            raise RuntimeError(f"ISAPI {request_line} gagal: resultCode={res_json.get('resultCode')}")
        return str(res_json.get("data") or "")

    @staticmethod
    def _parse_hdd_list_xml(raw_data: str) -> List[Dict[str, Any]]:
        xs = raw_data.find("<")
        if xs < 0:
            return []
        root = ET.fromstring(raw_data[xs:])
        hdds: List[Dict[str, Any]] = []
        for elem in root.iter():
            if elem.tag.split("}")[-1] != "hdd":
                continue
            hid = ""
            hname = ""
            htype = "SATA"
            status = ""
            cap_mib = 0
            free_mib = 0
            for ch in elem:
                t = ch.tag.split("}")[-1]
                val = (ch.text or "").strip()
                if t == "id":
                    hid = val
                elif t == "hddName":
                    hname = val
                elif t == "hddType":
                    htype = val or "SATA"
                elif t == "status":
                    status = val.lower()
                elif t == "capacity" and val.isdigit():
                    cap_mib = int(val)
                elif t == "freeSpace" and val.isdigit():
                    free_mib = int(val)
            # Ignore empty/non-existent slots
            if status == "notexist" or cap_mib <= 0:
                continue
            # Nominal TB (1 TB = 1,000,000,000,000 bytes = 953,674.3 MiB)
            nom_tb_raw = cap_mib / 953674.3
            if nom_tb_raw >= 0.9:
                nom_tb = float(round(nom_tb_raw))
                label_str = f"{int(nom_tb)}TB"
            else:
                nom_gb = int(round(cap_mib / 953.6743))
                nom_tb = round(nom_gb / 1000.0, 2)
                label_str = f"{nom_gb}GB"
            hdds.append(
                {
                    "id": hid,
                    "name": hname or f"hdd{hid}",
                    "type": htype,
                    "status": status or "ok",
                    "capacity_mib": cap_mib,
                    "free_mib": free_mib,
                    "nominal_tb": nom_tb,
                    "label": label_str,
                }
            )
        return hdds

    async def _find_actual_retention_days(
        self,
        client: Any,
        device_serial: str,
        channel_number: int,
        est_days: int,
        global_sem: asyncio.Semaphore,
        nvr_sem: asyncio.Semaphore,
    ) -> Tuple[Optional[int], str]:
        """
        Reads the NVR's oldest continuous recording date on HDD:
        1) Fast 1-call query from 2020-01-01 to today to get earliest <startTime>.
        2) Verifies continuity (+3 days after oldest) to filter out stray CMOS/locked clips.
        3) If a stray old clip was detected, runs a fast 8-step binary search backward from today
           to locate the exact start of continuous recording!
        """
        today_dt = datetime.now().date()
        today_iso = today_dt.strftime("%Y-%m-%d")
        track_id = int(channel_number) * 100 + 1
        xml_oldest = (
            '<?xml version="1.0" encoding="utf-8"?>'
            "<CMSearchDescription>"
            f"<searchID>{uuid.uuid4()}</searchID>"
            f"<trackList><trackID>{track_id}</trackID></trackList>"
            "<timeSpanList><timeSpan>"
            "<startTime>2020-01-01T00:00:00Z</startTime>"
            f"<endTime>{today_iso}T23:59:59Z</endTime>"
            "</timeSpan></timeSpanList>"
            "<maxResults>1</maxResults>"
            "<searchResultPostion>0</searchResultPostion>"
            "<metadataList><metadataDescriptor>//recordType.meta.std-cgi.com</metadataDescriptor></metadataList>"
            "</CMSearchDescription>"
        )

        oldest_dt = None
        async with global_sem:
            async with nvr_sem:
                try:
                    raw_xml = await self._raw_isapi_xml(
                        client, device_serial, "POST /ISAPI/ContentMgmt/search", body=xml_oldest
                    )
                    xs = raw_xml.find("<")
                    if xs >= 0:
                        root = ET.fromstring(raw_xml[xs:])
                        starts = [
                            e.text.strip()
                            for e in root.iter()
                            if e.tag.split("}")[-1] == "startTime" and e.text
                        ]
                        if starts:
                            oldest_dt = datetime.strptime(starts[0][:10], "%Y-%m-%d").date()
                except Exception:
                    oldest_dt = None

        if oldest_dt is not None:
            raw_days = (today_dt - oldest_dt).days + 1
            max_sane = max(450, int(est_days * 2.5))
            if raw_days <= max_sane:
                # Quick continuity verify (+3 days) if older than 10 days
                if raw_days <= 10:
                    return raw_days, oldest_dt.strftime("%Y-%m-%d")
                verify_iso = (oldest_dt + timedelta(days=3)).strftime("%Y-%m-%d")
                ok_v, has_v, _ = await self._isapi_has_playback_on_date(
                    client, device_serial, channel_number, verify_iso, global_sem, nvr_sem
                )
                if ok_v and has_v:
                    return raw_days, oldest_dt.strftime("%Y-%m-%d")

        # Fallback / stray-clip filter: binary search backward from today for continuous recording start
        lo = 0  # days back known to have recording
        hi = max(450, int(est_days * 3) if est_days > 0 else 450)
        ok_hi, has_hi, _ = await self._isapi_has_playback_on_date(
            client,
            device_serial,
            channel_number,
            (today_dt - timedelta(days=hi)).strftime("%Y-%m-%d"),
            global_sem,
            nvr_sem,
        )
        if ok_hi and has_hi:
            d_dt = today_dt - timedelta(days=hi)
            return hi + 1, d_dt.strftime("%Y-%m-%d")

        for _ in range(9):
            if hi - lo <= 1:
                break
            mid = (lo + hi) // 2
            mid_iso = (today_dt - timedelta(days=mid)).strftime("%Y-%m-%d")
            ok_m, has_m, _ = await self._isapi_has_playback_on_date(
                client, device_serial, channel_number, mid_iso, global_sem, nvr_sem
            )
            if not ok_m:
                break
            if has_m:
                lo = mid
            else:
                hi = mid

        if lo == 0 and oldest_dt is None:
            return None, ""
        final_dt = today_dt - timedelta(days=lo)
        return lo + 1, final_dt.strftime("%Y-%m-%d")

    async def _check_storage_all_async(
        self,
        account_cfg: Dict[str, Any],
        branches: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        acc_id = account_cfg.get("id", "default")
        client = await self._ensure_client(account_cfg)
        try:
            first_sn = next(
                (
                    (b.get("device_serial") or "").split(",")[0].strip()
                    for b in branches
                    if (b.get("device_serial") or "").strip()
                ),
                "",
            )
            if first_sn:
                await client._isapi(first_sn, "GET /ISAPI/System/deviceInfo")
        except Exception as exc:
            logger.warning("Session Hik-Connect ISAPI kedaluwarsa (%s), login ulang...", exc)
            old = self._clients.pop(acc_id, None)
            if old:
                try:
                    await old.close()
                except Exception:
                    pass
            client = await self._ensure_client(account_cfg)

        global_sem = asyncio.Semaphore(20)

        async def check_one_nvr(b: Dict[str, Any]) -> Dict[str, Any]:
            bid = b["id"]
            serials = [
                s.strip()
                for s in (b.get("device_serial") or "").split(",")
                if s.strip()
            ]
            if not serials:
                return {"branch_id": bid, "short_name": b["short_name"], "status": "skipped"}

            primary_sn = serials[0]
            nvr_sem = asyncio.Semaphore(3)
            cams = b.get("cameras") or []
            cam_count = len(cams)

            try:
                async with global_sem:
                    async with nvr_sem:
                        raw_hdd_xml = await self._raw_isapi_xml(
                            client, primary_sn, "GET /ISAPI/ContentMgmt/Storage/hdd"
                        )
                hdds = self._parse_hdd_list_xml(raw_hdd_xml)
            except Exception as exc:
                return {
                    "branch_id": bid,
                    "short_name": b["short_name"],
                    "status": "error",
                    "message": str(exc)[:120],
                }

            total_tb = round(sum(h["nominal_tb"] for h in hdds), 2)
            total_mib = sum(h["capacity_mib"] for h in hdds)
            free_mib = sum(h["free_mib"] for h in hdds)
            storage_text = " + ".join(h["label"] for h in hdds) if hdds else "0TB (Tidak terdeteksi)"
            est_days = compute_estimated_record_days(total_tb, cam_count, 90.0)

            bad_hdds = [h for h in hdds if h["status"] not in ("ok", "idle", "sleeping")]
            idle_hdds = [h for h in hdds if h["status"] in ("idle", "sleeping")]
            if not hdds:
                health = "no_hdd"
            elif bad_hdds:
                health = "error"
            elif idle_hdds:
                health = "ok"
            else:
                health = "ok"

            # Find actual retention days across up to 3 online channels so a recently-repaired ch1
            # never masks the NVR HDD's true continuous recording retention (e.g. GU Gresik ch1 vs ch2)
            online_cams = [c for c in cams if c.get("is_online") == 1]
            probe_chs = [int(c["channel_number"]) for c in online_cams[:3]]
            if not probe_chs:
                probe_chs = [int(cams[0]["channel_number"])] if cams else [1]
            act_days, oldest_date = await self._find_actual_retention_days(
                client, primary_sn, probe_chs[0], est_days, global_sem, nvr_sem
            )
            if (act_days is None or act_days <= 7) and len(probe_chs) > 1:
                for alt_ch in probe_chs[1:]:
                    alt_days, alt_oldest = await self._find_actual_retention_days(
                        client, primary_sn, alt_ch, est_days, global_sem, nvr_sem
                    )
                    if alt_days is not None and (act_days is None or alt_days > act_days):
                        act_days, oldest_date = alt_days, alt_oldest
                    if act_days is not None and act_days > 14:
                        break

            return {
                "branch_id": bid,
                "short_name": b["short_name"],
                "status": "ok",
                "data": {
                    "status_label": "AKTIF" if b.get("nvr_online", 1) else "OFFLINE",
                    "storage_text": storage_text,
                    "total_tb": total_tb,
                    "total_mib": total_mib,
                    "free_mib": free_mib,
                    "hdd_count": len(hdds),
                    "hdds": hdds,
                    "estimated_days": est_days,
                    "actual_days": act_days,
                    "oldest_record_date": oldest_date,
                    "camera_count": cam_count,
                    "days_per_tb": 90.0,
                    "health_status": health,
                    "source": "live_nvr",
                },
            }

        results = await asyncio.gather(*(check_one_nvr(b) for b in branches))
        return {"branches": list(results)}

    def check_storage_all_sync(
        self,
        account_cfg: Dict[str, Any],
        branches: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        with self._thread_lock:
            loop = self._ensure_loop()
            fut = asyncio.run_coroutine_threadsafe(
                self._check_storage_all_async(account_cfg, branches),
                loop,
            )
            try:
                return fut.result(timeout=180)
            except Exception as exc:
                raise RuntimeError(_translate_hikconnect_exception(exc)) from exc


hikconnect_pool = HikConnectSessionManager()


def compute_device_branch_score(
    dev: Dict[str, Any], branch: Dict[str, Any]
) -> Tuple[float, List[str]]:
    score = 0.0
    reasons: List[str] = []

    b_id = branch["id"]
    b_total = int(branch["total_cameras"])

    dev_name = str(dev.get("name") or "")
    dev_tokens = set(_normalize_tokens(dev_name))
    dev_text_joined = " ".join(_normalize_tokens(dev_name))

    cam_text_joined = " ".join(
        _normalize_tokens(" ".join(dev.get("camera_names_sample") or []))
    )
    cam_tokens = set(cam_text_joined.split()) if cam_text_joined else set()

    # 1. Keyword matching
    kw_groups = BRANCH_MATCH_KEYWORDS.get(b_id, [])
    best_kw_pts = 0.0
    best_kw_str = ""
    for kw_list in kw_groups:
        if all(k in dev_tokens or k in dev_text_joined for k in kw_list):
            pts = 120.0 + 25.0 * len(kw_list)
            if pts > best_kw_pts:
                best_kw_pts = pts
                best_kw_str = " ".join(kw_list).upper()
        elif all(k in (dev_tokens | cam_tokens) for k in kw_list):
            pts = 75.0 + 15.0 * len(kw_list)
            if pts > best_kw_pts:
                best_kw_pts = pts
                best_kw_str = f"{' '.join(kw_list).upper()} (nama kamera)"

    if best_kw_pts > 0:
        score += best_kw_pts
        reasons.append(f"Nama cocok '{best_kw_str}'")

    # 2. Installed cameras (`signal_status != 2`) count match
    inst_ch = dev.get("installed_channels") or dev.get("shown_channels") or []
    all_ch = dev.get("all_channels") or []
    inst_cnt = len(inst_ch)
    total_ch = len(all_ch)

    if total_ch > 0:
        if inst_cnt == b_total:
            score += 55.0
            reasons.append(f"Jml kamera terpasang persis ({b_total} cam)")
        elif total_ch == b_total:
            score += 35.0
            reasons.append(f"Kapasitas channel persis ({b_total} ch)")
        elif inst_cnt >= b_total and inst_cnt - b_total <= 4:
            score += 25.0
            reasons.append(f"Kamera terpasang {inst_cnt} cam (~{b_total} cam)")
        elif total_ch < b_total:
            score -= 45.0

    # 3. Offline camera tile index fingerprint overlap
    known_offline_nums: Set[int] = {
        int(c["cam_num"])
        for c in branch.get("cameras", [])
        if int(c.get("is_online", 1)) == 0
    }
    ch_map = dev.get("channels") or {}
    dev_offline_nums: Set[int] = {
        idx for idx, ch in enumerate(inst_ch, start=1) if not ch_map.get(ch, True)
    }

    if known_offline_nums and dev_offline_nums:
        overlap = known_offline_nums & dev_offline_nums
        union = known_offline_nums | dev_offline_nums
        jaccard = len(overlap) / max(1, len(union))
        if jaccard >= 0.45:
            pts = round(45.0 * jaccard, 1)
            score += pts
            reasons.append(f"Pola kamera mati cocok ({len(overlap)} kamera sama)")
    elif not known_offline_nums and not dev_offline_nums and inst_cnt == b_total:
        score += 15.0
        reasons.append("Semua kamera ON sesuai histori")

    return score, reasons


def choose_active_channels_for_branch(
    dev: Dict[str, Any], branch: Dict[str, Any]
) -> List[int]:
    """
    Chooses exact NVR channel numbers that correspond to `cam1..camN` in the Hik-Connect app!
    Excludes unconfigured/empty NVR slots (`signalStatus == 2`) so branches like TPP Denpasar
    (16 cameras on 32-ch NVR), GU Gresik (7 cameras on 16-ch NVR), Rajawali 107 (12 cameras on
    16-ch NVR), PLB Gresik (27 cameras), etc. NEVER count empty NVR ports as offline cameras!
    """
    inst_ch = dev.get("installed_channels") or []
    shown_ch = dev.get("shown_channels") or []
    all_ch = dev.get("all_channels") or []

    if inst_ch:
        return inst_ch
    if shown_ch:
        return shown_ch
    return all_ch or branch.get("active_channels", [])


def smart_auto_match_and_apply(
    inventory: Dict[str, Dict[str, Any]],
    apply_to_db: bool = True,
    report_date: Optional[str] = None,
    db_path: str = DB_PATH,
    account_id: str = "default",
    only_unmapped: bool = False,
) -> Dict[str, Any]:
    all_branches = get_all_branches_with_cameras(db_path)
    settings = get_settings(db_path)
    valid_acc_ids = {
        a.get("id", "default")
        for a in (settings.get("hikconnect_accounts") or [])
        if (a.get("username") or "").strip() and (a.get("password") or "").strip()
    }

    # Serials already mapped to branches we should NOT steal from
    locked_serials: Set[str] = set()
    branches: List[Dict[str, Any]] = []
    for b in all_branches:
        if (b.get("check_mode") or "hikconnect").lower() != "hikconnect":
            continue
        b_acc = b.get("account_id") or "default"
        b_serials = [s.strip() for s in (b.get("device_serial") or "").split(",") if s.strip()]
        has_valid_serial_in_inv = bool(b_serials) and any(s in inventory for s in b_serials)

        if only_unmapped:
            if b_serials and (b_acc in valid_acc_ids) and (b_acc != account_id or has_valid_serial_in_inv):
                if b_acc == account_id:
                    locked_serials.update(b_serials)
                continue
            # Eligible if unmapped OR pointing to an unconfigured account (e.g., empty "default")
            if (not b_serials) or (b_acc not in valid_acc_ids) or (b_acc == account_id and not has_valid_serial_in_inv):
                branches.append(b)
        else:
            if b_acc == account_id or (not b_serials and b_acc not in valid_acc_ids):
                branches.append(b)
            elif b_serials:
                locked_serials.update(b_serials)

    devices = [d for d in inventory.values() if d["serial"] not in locked_serials]

    candidates: List[Tuple[float, str, str, List[str]]] = []
    for dev in devices:
        for br in branches:
            sc, reasons = compute_device_branch_score(dev, br)
            if br.get("device_serial") == dev["serial"]:
                sc += 180.0
                reasons.insert(0, "Serial valid & cocok")
            candidates.append((sc, dev["serial"], br["id"], reasons))

    candidates.sort(key=lambda x: x[0], reverse=True)

    assigned_serials: Set[str] = set(locked_serials)
    assigned_branches: Set[str] = set()
    pairings: List[Dict[str, Any]] = []

    branch_by_id = {b["id"]: b for b in branches}

    for sc, serial, br_id, reasons in candidates:
        if serial in assigned_serials or br_id in assigned_branches:
            continue
        if sc < 15.0:
            continue

        assigned_serials.add(serial)
        assigned_branches.add(br_id)
        dev = inventory[serial]
        br = branch_by_id[br_id]

        chosen_channels = choose_active_channels_for_branch(dev, br)
        confidence = (
            "Tinggi"
            if sc >= 90
            else ("Sedang (Pola Channel)" if sc >= 40 else "Perlu Cek Nama")
        )

        if apply_to_db:
            save_branch_config(
                {
                    "id": br_id,
                    "short_name": br["short_name"],
                    "recap_name": br["recap_name"],
                    "region_group": br["region_group"],
                    "recap_prefix": br["recap_prefix"],
                    "check_mode": "hikconnect",
                    "device_serial": serial,
                    "active_channels": chosen_channels,
                    "nvr_total_channels": len(dev.get("all_channels") or []),
                    "account_id": account_id,
                },
                db_path=db_path,
            )
            if dev["nvr_online"]:
                apply_branch_scan_result(
                    branch_id=br_id,
                    channel_status_map=dev["channels"],
                    report_date=report_date,
                    nvr_online=True,
                    error_message="",
                    db_path=db_path,
                )
            else:
                apply_branch_scan_result(
                    branch_id=br_id,
                    channel_status_map={},
                    report_date=report_date,
                    nvr_online=False,
                    error_message="NVR Cabang OFFLINE di Hik-Connect",
                    db_path=db_path,
                )

        pairings.append(
            {
                "branch_id": br_id,
                "branch_short_name": br["short_name"],
                "branch_recap_name": br["recap_name"],
                "device_serial": serial,
                "device_name": dev["name"],
                "device_type": dev["type"],
                "nvr_online": dev["nvr_online"],
                "total_nvr_channels": len(dev.get("all_channels") or []),
                "active_channels_used": len(chosen_channels),
                "score": round(sc, 1),
                "confidence": confidence,
                "reasons": reasons,
            }
        )

    unmatched_devices = [
        {
            "serial": d["serial"],
            "name": d["name"],
            "type": d["type"],
            "nvr_online": d["nvr_online"],
            "total_channels": len(d.get("installed_channels") or d.get("all_channels") or []),
            "shown_channels_count": len(d.get("shown_channels") or []),
        }
        for d in devices
        if d["serial"] not in assigned_serials
    ]

    unmatched_branches = [
        {
            "branch_id": b["id"],
            "short_name": b["short_name"],
            "total_cameras": b["total_cameras"],
        }
        for b in branches
        if b["id"] not in assigned_branches
    ]

    return {
        "total_discovered_devices": len(devices),
        "matched_count": len(pairings),
        "pairings": pairings,
        "unmatched_devices": unmatched_devices,
        "unmatched_branches": unmatched_branches,
    }


def parse_hikvision_isapi_input_proxy_xml(xml_text: str) -> Dict[int, bool]:
    result: Dict[int, bool] = {}
    root = ET.fromstring(xml_text)
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "InputProxyChannelStatus":
            ch_id: Optional[int] = None
            online_val: Optional[bool] = None
            detect_res = ""
            for child in elem:
                ctag = child.tag.split("}")[-1]
                if ctag == "id" and child.text and child.text.strip().isdigit():
                    ch_id = int(child.text.strip())
                elif ctag == "online" and child.text:
                    online_val = child.text.strip().lower() == "true"
                elif ctag == "chanDetectResult" and child.text:
                    detect_res = child.text.strip().lower()
            if ch_id is not None and online_val is not None:
                if online_val and detect_res and detect_res not in ("connect", "online", "ok"):
                    online_val = False
                result[ch_id] = online_val
    return result


def parse_hikvision_isapi_analog_xml(xml_text: str) -> Dict[int, bool]:
    result: Dict[int, bool] = {}
    root = ET.fromstring(xml_text)
    for elem in root.iter():
        tag = elem.tag.split("}")[-1]
        if tag == "VideoInputChannel":
            ch_id: Optional[int] = None
            enabled = True
            res_desc = ""
            for child in elem:
                ctag = child.tag.split("}")[-1]
                if ctag == "id" and child.text and child.text.strip().isdigit():
                    ch_id = int(child.text.strip())
                elif ctag == "videoInputEnabled" and child.text:
                    enabled = child.text.strip().lower() == "true"
                elif ctag == "resDesc" and child.text:
                    res_desc = child.text.strip().upper()
            if ch_id is not None:
                result[ch_id] = bool(enabled and ("NO VIDEO" not in res_desc))
    return result


def check_hikvision_isapi_sync(
    host: str, port: int, username: str, password: str, timeout: int = 8
) -> Tuple[bool, Dict[int, bool], str]:
    scheme = "https" if int(port) == 443 else "http"
    base = f"{scheme}://{host}:{port}"
    auth = HTTPDigestAuth(username, password)
    combined: Dict[int, bool] = {}

    try:
        r_ip = requests.get(
            f"{base}/ISAPI/ContentMgmt/InputProxy/channels/status",
            auth=auth,
            timeout=timeout,
            verify=False,
        )
        if r_ip.status_code == 401:
            return True, {}, "Autentikasi ISAPI gagal (401): cek username/password NVR"
        if r_ip.status_code == 200 and r_ip.text.strip():
            combined.update(parse_hikvision_isapi_input_proxy_xml(r_ip.text))

        r_analog = requests.get(
            f"{base}/ISAPI/System/Video/inputs/channels",
            auth=auth,
            timeout=timeout,
            verify=False,
        )
        if r_analog.status_code == 200 and r_analog.text.strip():
            analog_map = parse_hikvision_isapi_analog_xml(r_analog.text)
            for k, v in analog_map.items():
                if k not in combined:
                    combined[k] = v

        if not combined:
            r_sys = requests.get(
                f"{base}/ISAPI/System/status", auth=auth, timeout=timeout, verify=False
            )
            if r_sys.status_code == 401:
                return True, {}, "Autentikasi ISAPI gagal (401)"
            if r_sys.status_code != 200:
                return False, {}, f"ISAPI merespons HTTP {r_sys.status_code}"
            return True, {}, "NVR terhubung tetapi tidak ada daftar channel yang terbaca"

        return True, combined, ""
    except requests.exceptions.RequestException as exc:
        return False, {}, f"NVR tidak terjangkau ({exc.__class__.__name__})"
    except ET.ParseError as exc:
        return True, {}, f"Gagal membaca XML dari NVR: {exc}"


def run_all_branches_check_sync(
    report_date: Optional[str] = None,
    only_branch_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Executes live status checks across all configured TCI branches in parallel!
    Automatically syncs `installed_channels` (`signalStatus != 2`) and repairs missing/typo serials!
    """
    settings = get_settings(db_path)
    branches = get_all_branches_with_cameras(db_path)

    accounts_map = {
        a.get("id", "default"): a for a in settings.get("hikconnect_accounts", [])
    }

    needed_account_ids = {
        b.get("account_id", "default")
        for b in branches
        if b["check_mode"] == "hikconnect"
    }
    # Include all configured Hik-Connect accounts if any branch is unmapped or points to an unconfigured account
    valid_acc_ids = {
        a.get("id", "default")
        for a in settings.get("hikconnect_accounts", [])
        if (a.get("username") or "").strip() and (a.get("password") or "").strip()
    }
    has_unmapped = any(
        b["check_mode"] == "hikconnect"
        and (
            not (b.get("device_serial") or "").strip()
            or (b.get("account_id") or "default") not in valid_acc_ids
        )
        for b in branches
    )
    if has_unmapped:
        needed_account_ids |= valid_acc_ids

    account_inventories: Dict[str, Dict[str, Dict[str, Any]]] = {}
    account_errors: Dict[str, str] = {}

    for acc_id in needed_account_ids:
        acc_cfg = accounts_map.get(acc_id)
        if not acc_cfg or not (acc_cfg.get("username") or "").strip():
            continue
        try:
            inv = hikconnect_pool.fetch_account_inventory_sync(acc_cfg)
            account_inventories[acc_id] = inv
        except Exception as exc:
            logger.error("Gagal menarik data Hik-Connect (%s): %s", acc_id, exc)
            account_errors[acc_id] = str(exc)

    # Auto-match unmapped branches or branches whose serial isn't found across all configured Hik-Connect accounts
    auto_matched_count = 0
    if account_inventories and not only_branch_id:
        for acc_id, inv in account_inventories.items():
            if not inv:
                continue
            needs_automatch = any(
                b["check_mode"] == "hikconnect"
                and (
                    not (b.get("device_serial") or "").strip()
                    or (b.get("account_id") or "default") not in valid_acc_ids
                    or (
                        (b.get("account_id") or "default") == acc_id
                        and all(
                            s.strip() not in inv
                            for s in (b.get("device_serial") or "").split(",")
                            if s.strip()
                        )
                    )
                )
                for b in branches
            )
            if needs_automatch:
                mres = smart_auto_match_and_apply(
                    inv,
                    apply_to_db=True,
                    report_date=report_date,
                    db_path=db_path,
                    account_id=acc_id,
                    only_unmapped=True,
                )
                auto_matched_count += mres["matched_count"]
                branches = get_all_branches_with_cameras(db_path)

    if only_branch_id:
        branches = [b for b in branches if b["id"] == only_branch_id]

    def process_branch(b: Dict[str, Any]) -> Dict[str, Any]:
        b_id = b["id"]
        mode = b["check_mode"]

        if mode == "hikconnect":
            serial = (b.get("device_serial") or "").strip()
            if not serial:
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "skipped_unconfigured",
                    "message": "Isi Akun Hik-Connect lalu klik Deteksi Otomatis 14 Cabang",
                }
            acc_id = b.get("account_id", "default")
            if acc_id in account_errors:
                apply_branch_scan_result(
                    b_id,
                    {},
                    report_date=report_date,
                    nvr_online=True,
                    error_message=f"Gagal akses Hik-Connect: {account_errors[acc_id]}",
                    db_path=db_path,
                )
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "error",
                    "message": account_errors[acc_id],
                }

            inv = account_inventories.get(acc_id, {})
            if not inv:
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "skipped_unconfigured",
                    "message": "Akun Hik-Connect belum diisi",
                }

            serials = [s.strip() for s in serial.split(",") if s.strip()]
            merged_channels: Dict[int, bool] = {}
            offset = 0
            any_found = False
            any_nvr_online = False
            offline_serials = []
            missing_serials = []

            total_nvr_slots = 0
            for s in serials:
                dev_info = inv.get(s)
                if not dev_info:
                    missing_serials.append(s)
                    continue
                any_found = True
                dev_slots = len(dev_info.get("all_channels") or [])
                total_nvr_slots += dev_slots
                if dev_info["nvr_online"]:
                    any_nvr_online = True
                else:
                    offline_serials.append(s)
                if len(serials) == 1:
                    # Always sync active_channels to real physically installed cameras (signalStatus != 2)
                    # and store real NVR total channel capacity so slot usage is 100% accurate!
                    need_cfg_update = False
                    new_active_ch = b.get("active_channels")
                    if dev_info.get("nvr_online"):
                        optimal_ch = choose_active_channels_for_branch(dev_info, b)
                        if optimal_ch and optimal_ch != b.get("active_channels"):
                            new_active_ch = optimal_ch
                            need_cfg_update = True
                    if dev_slots > 0 and (
                        not b.get("nvr_total_channels_detected")
                        or int(b.get("nvr_total_channels") or 0) != dev_slots
                    ):
                        need_cfg_update = True
                    if need_cfg_update:
                        save_branch_config(
                            {
                                **b,
                                "active_channels": new_active_ch,
                                "nvr_total_channels": dev_slots,
                            },
                            db_path=db_path,
                        )
                    merged_channels.update(dev_info["channels"])
                else:
                    inst_list = dev_info.get("installed_channels") or sorted(dev_info["channels"].keys())
                    for ch_no in inst_list:
                        offset += 1
                        merged_channels[offset] = (
                            bool(dev_info["channels"].get(ch_no, False))
                            if dev_info["nvr_online"]
                            else False
                        )

            if len(serials) > 1 and total_nvr_slots > 0 and (
                not b.get("nvr_total_channels_detected")
                or int(b.get("nvr_total_channels") or 0) != total_nvr_slots
            ):
                save_branch_config(
                    {**b, "nvr_total_channels": total_nvr_slots}, db_path=db_path
                )

            if not any_found:
                msg = f"Serial NVR '{serial}' tidak ditemukan di akun Hik-Connect"
                apply_branch_scan_result(
                    b_id,
                    {},
                    report_date=report_date,
                    nvr_online=True,
                    error_message=msg,
                    db_path=db_path,
                )
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "error",
                    "message": msg,
                }

            if not any_nvr_online:
                apply_branch_scan_result(
                    b_id,
                    {},
                    report_date=report_date,
                    nvr_online=False,
                    error_message="NVR Cabang OFFLINE di Hik-Connect (cek internet/listrik cabang)",
                    db_path=db_path,
                )
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "nvr_offline",
                    "message": "NVR Cabang sedang OFFLINE di Hik-Connect",
                }

            warn_parts = []
            if offline_serials:
                warn_parts.append(f"NVR sebagian OFFLINE: {','.join(offline_serials)}")
            if missing_serials:
                warn_parts.append(f"Serial tidak ditemukan: {','.join(missing_serials)}")
            warn_msg = " | ".join(warn_parts)
            upd = apply_branch_scan_result(
                b_id,
                merged_channels,
                report_date=report_date,
                nvr_online=True,
                error_message=warn_msg,
                db_path=db_path,
            )
            return {
                "branch_id": b_id,
                "short_name": b["short_name"],
                "status": "ok",
                "updated_cameras": upd["updated"],
            }

        elif mode == "isapi":
            host = (b.get("isapi_host") or "").strip()
            if not host:
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "skipped_unconfigured",
                    "message": "IP/Host ISAPI NVR belum diisi",
                }
            nvr_ok, ch_map, err = check_hikvision_isapi_sync(
                host,
                int(b.get("isapi_port") or 80),
                b.get("isapi_user") or "admin",
                b.get("isapi_password") or "",
            )
            if not nvr_ok or err:
                apply_branch_scan_result(
                    b_id,
                    {},
                    report_date=report_date,
                    nvr_online=nvr_ok,
                    error_message=err,
                    db_path=db_path,
                )
                return {
                    "branch_id": b_id,
                    "short_name": b["short_name"],
                    "status": "nvr_offline" if not nvr_ok else "error",
                    "message": err,
                }
            upd = apply_branch_scan_result(
                b_id,
                ch_map,
                report_date=report_date,
                nvr_online=True,
                error_message="",
                db_path=db_path,
            )
            return {
                "branch_id": b_id,
                "short_name": b["short_name"],
                "status": "ok",
                "updated_cameras": upd["updated"],
            }

        elif mode == "agent":
            return {
                "branch_id": b_id,
                "short_name": b["short_name"],
                "status": "passive_agent",
                "message": "Menunggu laporan otomatis dari Mini-Agent PC Cabang",
            }

        return {
            "branch_id": b_id,
            "short_name": b["short_name"],
            "status": "manual",
            "message": "Mode manual",
        }

    with ThreadPoolExecutor(max_workers=min(14, max(1, len(branches)))) as pool:
        results = list(pool.map(process_branch, branches))

    checked_ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped_unconfigured")
    errors = sum(1 for r in results if r["status"] in ("error", "nvr_offline"))

    return {
        "checked_ok": checked_ok,
        "auto_matched_count": auto_matched_count,
        "skipped_unconfigured": skipped,
        "errors": errors,
        "details": results,
    }


def _ensure_unmapped_branches_matched_sync(
    acc_by_id: Dict[str, Dict[str, Any]],
    branches: List[Dict[str, Any]],
    db_path: str = DB_PATH,
) -> int:
    """
    If any target Hik-Connect branch lacks a mapped `device_serial` (or points to
    an unconfigured account like empty 'default'), automatically discovers devices
    from configured Hik-Connect accounts and maps them in SQLite before running
    storage / playback checks.
    """
    if not acc_by_id:
        return 0
    needs_match = any(
        (b.get("check_mode") or "hikconnect").lower() == "hikconnect"
        and (
            not (b.get("device_serial") or "").strip()
            or (b.get("account_id") or "default") not in acc_by_id
        )
        for b in branches
    )
    if not needs_match:
        return 0

    matched_total = 0
    for aid, acc_cfg in acc_by_id.items():
        try:
            inv = hikconnect_pool.fetch_account_inventory_sync(acc_cfg)
            if not inv:
                continue
            mres = smart_auto_match_and_apply(
                inv,
                apply_to_db=True,
                report_date=None,
                db_path=db_path,
                account_id=aid,
                only_unmapped=True,
            )
            matched_total += int(mres.get("matched_count") or 0)
        except Exception as exc:
            logger.warning("Auto-match Hik-Connect (%s) sebelum cek NVR gagal: %s", aid, exc)
    return matched_total


def run_historical_playback_check_sync(
    target_date: str,
    only_branch_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Checks real NVR HDD playback recordings on a past `target_date` (YYYY-MM-DD)
    across all Hik-Connect branches via Cloud ISAPI (`POST /ISAPI/ContentMgmt/search`),
    persists results permanently in `daily_camera_archives` & `daily_branch_snapshots`,
    and returns scan metrics without touching today's live camera table.
    """
    settings = get_settings(db_path)
    branches = get_all_branches_with_cameras(db_path)
    if only_branch_id:
        branches = [b for b in branches if b["id"] == only_branch_id]

    accounts = settings.get("hikconnect_accounts") or []
    acc_by_id = {a.get("id", "default"): a for a in accounts if a.get("username") and a.get("password")}

    if _ensure_unmapped_branches_matched_sync(acc_by_id, branches, db_path=db_path) > 0:
        branches = get_all_branches_with_cameras(db_path)
        if only_branch_id:
            branches = [b for b in branches if b["id"] == only_branch_id]

    by_acc: Dict[str, List[Dict[str, Any]]] = {}
    for b in branches:
        if (b.get("check_mode") or "hikconnect").lower() == "hikconnect" and (b.get("device_serial") or "").strip():
            aid = b.get("account_id") or "default"
            if aid not in acc_by_id and acc_by_id:
                aid = next(iter(acc_by_id.keys()))
            if aid in acc_by_id:
                by_acc.setdefault(aid, []).append(b)

    if not by_acc:
        return {
            "has_hikconnect": False,
            "checked_ok": 0,
            "errors": 0,
            "retention_warnings": [],
            "details": [],
        }

    branch_cameras_map: Dict[str, List[Dict[str, Any]]] = {}
    details: List[Dict[str, Any]] = []
    retention_warnings: List[str] = []
    checked_ok = 0
    errors = 0

    for aid, acc_branches in by_acc.items():
        acc_cfg = acc_by_id[aid]
        res = hikconnect_pool.check_playback_for_date_sync(acc_cfg, acc_branches, target_date)
        for item in res.get("branches", []):
            details.append(
                {
                    "branch_id": item["branch_id"],
                    "short_name": item["short_name"],
                    "status": item["status"],
                    "errors": item.get("errors", 0),
                    "retention_warning": item.get("retention_warning", ""),
                }
            )
            if item["status"] == "ok":
                checked_ok += 1
                branch_cameras_map[item["branch_id"]] = item["cameras"]
                if item.get("retention_warning"):
                    retention_warnings.append(item["retention_warning"])
            elif item["status"] == "error":
                errors += 1

    saved_info = {}
    if branch_cameras_map:
        saved_info = save_playback_archive_for_date(
            target_date, branch_cameras_map, db_path=db_path
        )

    return {
        "has_hikconnect": True,
        "checked_ok": checked_ok,
        "errors": errors,
        "retention_warnings": retention_warnings,
        "saved": saved_info,
        "details": details,
    }


def run_all_nvr_storage_check_sync(
    only_branch_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Reads live physical HDD slots, storage capacity, HDD health, and actual continuous
    recording retention days from every configured Hik-Connect NVR via Cloud ISAPI,
    and saves results into `device_storage`.
    """
    settings = get_settings(db_path)
    branches = get_all_branches_with_cameras(db_path)
    if only_branch_id:
        branches = [b for b in branches if b["id"] == only_branch_id]

    accounts = settings.get("hikconnect_accounts") or []
    acc_by_id = {
        a.get("id", "default"): a
        for a in accounts
        if a.get("username") and a.get("password")
    }

    auto_matched = _ensure_unmapped_branches_matched_sync(
        acc_by_id, branches, db_path=db_path
    )
    if auto_matched > 0:
        branches = get_all_branches_with_cameras(db_path)
        if only_branch_id:
            branches = [b for b in branches if b["id"] == only_branch_id]

    by_acc: Dict[str, List[Dict[str, Any]]] = {}
    skipped_details: List[Dict[str, Any]] = []
    for b in branches:
        mode = (b.get("check_mode") or "hikconnect").lower()
        serial = (b.get("device_serial") or "").strip()
        if mode == "hikconnect" and serial:
            aid = b.get("account_id") or "default"
            if aid not in acc_by_id and acc_by_id:
                aid = next(iter(acc_by_id.keys()))
            if aid in acc_by_id:
                by_acc.setdefault(aid, []).append(b)
            else:
                skipped_details.append(
                    {
                        "branch_id": b["id"],
                        "short_name": b["short_name"],
                        "status": "skipped",
                        "message": "Akun Hik-Connect belum diisi (buka tab Pengaturan / Pemetaan NVR).",
                    }
                )
        else:
            skipped_details.append(
                {
                    "branch_id": b["id"],
                    "short_name": b["short_name"],
                    "status": "skipped",
                    "message": (
                        "Serial Number (SN) NVR belum terpetakan di Hik-Connect."
                        if not serial
                        else f"Mode cek cabang ini bukan Hik-Connect ({mode})."
                    ),
                }
            )

    if not by_acc:
        return {
            "has_hikconnect": bool(acc_by_id),
            "auto_matched": auto_matched,
            "checked_ok": 0,
            "errors": 0,
            "skipped": len(skipped_details),
            "details": skipped_details,
        }

    checked_ok = 0
    errors = 0
    details: List[Dict[str, Any]] = list(skipped_details)

    for aid, acc_branches in by_acc.items():
        res = hikconnect_pool.check_storage_all_sync(acc_by_id[aid], acc_branches)
        for item in res.get("branches", []):
            if item["status"] == "ok":
                saved = save_device_storage_result(
                    item["branch_id"], item["data"], db_path=db_path
                )
                checked_ok += 1
                details.append(
                    {
                        "branch_id": item["branch_id"],
                        "short_name": item["short_name"],
                        "status": "ok",
                        "storage_text": saved["storage_text"],
                        "estimated_days": saved["estimated_days"],
                        "actual_days": saved["actual_days"],
                        "camera_count": saved["camera_count"],
                    }
                )
            elif item["status"] == "error":
                errors += 1
                details.append(
                    {
                        "branch_id": item["branch_id"],
                        "short_name": item["short_name"],
                        "status": "error",
                        "message": item.get("message", ""),
                    }
                )

    return {
        "has_hikconnect": True,
        "auto_matched": auto_matched,
        "checked_ok": checked_ok,
        "errors": errors,
        "skipped": len(skipped_details),
        "details": details,
    }
