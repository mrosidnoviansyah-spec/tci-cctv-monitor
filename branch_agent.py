"""
Optional Mini-Agent untuk PC Cabang (`branch_agent.py`).
Gunakan script ringan ini di PC cabang HANYA JIKA suatu cabang ingin dicek langsung
lewat jaringan LAN lokal (ISAPI NVR Hikvision) lalu mengirim hasilnya ke Server Pusat.
Jika semua cabang sudah terbaca lewat Hik-Connect Cloud di Server Pusat, script ini TIDAK wajib dipasang.

Cara pakai di PC Cabang:
  python branch_agent.py --server http://IP_SERVER_PUSAT:8090 --api-key tci-cctv-secret-2026 \
      --branch plb_gresik --nvr-ip 192.168.1.64 --nvr-user admin --nvr-pass PasswordNVR
"""

import argparse
import sys
import xml.etree.ElementTree as ET
import requests
from requests.auth import HTTPDigestAuth


def read_local_nvr(host: str, port: int, user: str, password: str) -> dict:
    scheme = "https" if port == 443 else "http"
    base = f"{scheme}://{host}:{port}"
    auth = HTTPDigestAuth(user, password)
    channels = {}

    r_ip = requests.get(
        f"{base}/ISAPI/ContentMgmt/InputProxy/channels/status",
        auth=auth,
        timeout=8,
        verify=False,
    )
    if r_ip.status_code == 200 and r_ip.text.strip():
        root = ET.fromstring(r_ip.text)
        for elem in root.iter():
            if elem.tag.split("}")[-1] == "InputProxyChannelStatus":
                cid, online = None, None
                for ch in elem:
                    t = ch.tag.split("}")[-1]
                    if t == "id" and ch.text and ch.text.strip().isdigit():
                        cid = int(ch.text.strip())
                    elif t == "online" and ch.text:
                        online = ch.text.strip().lower() == "true"
                if cid is not None and online is not None:
                    channels[str(cid)] = online

    r_an = requests.get(
        f"{base}/ISAPI/System/Video/inputs/channels",
        auth=auth,
        timeout=8,
        verify=False,
    )
    if r_an.status_code == 200 and r_an.text.strip():
        root = ET.fromstring(r_an.text)
        for elem in root.iter():
            if elem.tag.split("}")[-1] == "VideoInputChannel":
                cid, enabled, res_desc = None, True, ""
                for ch in elem:
                    t = ch.tag.split("}")[-1]
                    if t == "id" and ch.text and ch.text.strip().isdigit():
                        cid = int(ch.text.strip())
                    elif t == "videoInputEnabled" and ch.text:
                        enabled = ch.text.strip().lower() == "true"
                    elif t == "resDesc" and ch.text:
                        res_desc = ch.text.strip().upper()
                if cid is not None and str(cid) not in channels:
                    channels[str(cid)] = enabled and ("NO VIDEO" not in res_desc)

    return channels


def main() -> int:
    parser = argparse.ArgumentParser(description="TCI Branch Hikvision ISAPI Push Agent")
    parser.add_argument("--server", required=True, help="URL Server Pusat, misal http://10.0.0.10:8090")
    parser.add_argument("--api-key", required=True, help="Agent API Key sesuai Pengaturan Server Pusat")
    parser.add_argument("--branch", required=True, help="Branch ID, misal plb_gresik")
    parser.add_argument("--nvr-ip", required=True, help="IP Lokal NVR Hikvision di cabang")
    parser.add_argument("--nvr-port", type=int, default=80, help="Port HTTP ISAPI NVR (default: 80)")
    parser.add_argument("--nvr-user", default="admin", help="Username NVR")
    parser.add_argument("--nvr-pass", required=True, help="Password NVR")
    args = parser.parse_args()

    try:
        channels = read_local_nvr(args.nvr_ip, args.nvr_port, args.nvr_user, args.nvr_pass)
        payload = {
            "branch_id": args.branch,
            "nvr_online": True,
            "channels": channels,
        }
    except Exception as exc:
        payload = {
            "branch_id": args.branch,
            "nvr_online": False,
            "channels": {},
            "error": str(exc),
        }

    resp = requests.post(
        f"{args.server.rstrip('/')}/api/agent/push",
        json=payload,
        headers={"X-Agent-Key": args.api_key},
        timeout=10,
    )
    print(f"Push ke server pusat: HTTP {resp.status_code} -> {resp.text}")
    return 0 if resp.ok else 1


if __name__ == "__main__":
    sys.exit(main())
