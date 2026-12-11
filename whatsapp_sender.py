"""
Automated WhatsApp Group / Chat Sender for TCI Daily CCTV Report.
Supports 4 methods:
  1. Python Neonize (100% Free Local WhatsApp Multi-Device / whatsmeow — zero quota!)
  2. Fonnte (`https://api.fonnte.com/send`) + Group Picker (`fetch-group` / `get-whatsapp-group`)
  3. WAHA - WhatsApp HTTP API Self-Hosted Gratis (`http://localhost:3000/api/sendText`)
  4. Custom HTTP Webhook (Wablas, Starsender, n8n, Green-API, etc.)
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Tuple
import requests

from neonize_wa import neonize_manager


def send_whatsapp_report(message: str, settings: Dict[str, Any]) -> Tuple[bool, str]:
    provider = (settings.get("wa_provider") or "fonnte").lower().strip()

    if provider == "neonize":
        target = (settings.get("neonize_target") or "").strip()
        return neonize_manager.send_text(target, message)

    if provider == "fonnte":
        token = (settings.get("fonnte_token") or "").strip()
        target = (settings.get("fonnte_target") or "").strip()
        if not token or not target:
            return False, "Token Fonnte atau Target ID Grup/Nomor WA belum diisi di Pengaturan."
        try:
            resp = requests.post(
                "https://api.fonnte.com/send",
                headers={"Authorization": token},
                data={
                    "target": target,
                    "message": message,
                    "countryCode": "62",
                },
                timeout=20,
            )
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.ok and data.get("status") is True:
                return True, f"Terkirim via Fonnte ke {target}"
            return False, f"Fonnte menolak pengiriman: {data.get('reason') or resp.text}"
        except Exception as exc:
            return False, f"Gagal menghubungi API Fonnte: {exc}"

    elif provider == "waha":
        waha_url = (settings.get("waha_url") or "http://localhost:3000").strip().rstrip("/")
        session = (settings.get("waha_session") or "default").strip()
        chat_id = (settings.get("waha_chat_id") or "").strip()
        api_key = (settings.get("waha_api_key") or "").strip()
        if not chat_id:
            return False, "Chat ID / Group ID WAHA (misal 120363xxx@g.us) belum diisi."
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["X-Api-Key"] = api_key
        try:
            resp = requests.post(
                f"{waha_url}/api/sendText",
                headers=headers,
                json={
                    "session": session,
                    "chatId": chat_id,
                    "text": message,
                },
                timeout=20,
            )
            if resp.ok:
                return True, f"Terkirim via WAHA ({session}) ke {chat_id}"
            return False, f"WAHA HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            return False, f"Gagal menghubungi server WAHA ({waha_url}): {exc}"

    elif provider == "webhook":
        webhook_url = (settings.get("webhook_url") or "").strip()
        secret = (settings.get("webhook_secret") or "").strip()
        if not webhook_url:
            return False, "Webhook URL belum diisi di Pengaturan."
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["Authorization"] = secret
        try:
            resp = requests.post(
                webhook_url,
                headers=headers,
                json={"message": message, "text": message},
                timeout=20,
            )
            if resp.ok:
                return True, f"Terkirim ke Webhook (HTTP {resp.status_code})"
            return False, f"Webhook HTTP {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            return False, f"Gagal mengirim ke Webhook: {exc}"

    return False, f"Provider WhatsApp tidak dikenal: {provider}"


def list_whatsapp_groups(
    settings: Dict[str, Any], sync_live: bool = False
) -> Tuple[bool, List[Dict[str, str]], str]:
    """
    Helper to retrieve WhatsApp Group IDs (`120363xxx@g.us`) directly from Fonnte or WAHA
    so the user can select their company group with 1 click in the dashboard!
    """
    provider = (settings.get("wa_provider") or "fonnte").lower().strip()

    if provider == "neonize":
        return neonize_manager.list_groups()

    if provider == "fonnte":
        token = (settings.get("fonnte_token") or "").strip()
        if not token:
            return False, [], "Isi Token Fonnte terlebih dahulu."
        try:
            if sync_live:
                f_resp = requests.post(
                    "https://api.fonnte.com/fetch-group",
                    headers={"Authorization": token},
                    timeout=20,
                )
                try:
                    f_json = f_resp.json()
                    if f_json.get("status") is False and f_json.get("reason"):
                        return False, [], f"Fonnte: {f_json['reason']}"
                except Exception:
                    pass
                time.sleep(2.0)
            resp = requests.post(
                "https://api.fonnte.com/get-whatsapp-group",
                headers={"Authorization": token},
                timeout=20,
            )
            payload = resp.json()
            if payload.get("status") is False and payload.get("reason"):
                return False, [], f"Fonnte: {payload['reason']}"
            groups_raw = payload.get("data") or []
            groups = [
                {"id": str(g.get("id")), "name": str(g.get("name") or g.get("id"))}
                for g in groups_raw
                if g.get("id")
            ]
            return True, groups, f"Ditemukan {len(groups)} grup WhatsApp."
        except Exception as exc:
            return False, [], f"Gagal mengambil daftar grup Fonnte: {exc}"

    elif provider == "waha":
        waha_url = (settings.get("waha_url") or "http://localhost:3000").strip().rstrip("/")
        session = (settings.get("waha_session") or "default").strip()
        api_key = (settings.get("waha_api_key") or "").strip()
        headers = {"X-Api-Key": api_key} if api_key else {}
        try:
            resp = requests.get(
                f"{waha_url}/api/{session}/groups",
                headers=headers,
                timeout=20,
            )
            if not resp.ok:
                return False, [], f"WAHA HTTP {resp.status_code}: {resp.text[:200]}"
            raw = resp.json()
            items = raw if isinstance(raw, list) else raw.get("data", [])
            groups = []
            for g in items:
                gid = g.get("id")
                if isinstance(gid, dict):
                    gid = gid.get("_serialized")
                gname = g.get("name") or g.get("subject") or gid
                if gid:
                    groups.append({"id": str(gid), "name": str(gname)})
            return True, groups, f"Ditemukan {len(groups)} grup WhatsApp dari WAHA."
        except Exception as exc:
            return False, [], f"Gagal mengambil grup WAHA: {exc}"

    return False, [], "Fitur ambil daftar grup otomatis tersedia untuk mode Fonnte dan WAHA."
