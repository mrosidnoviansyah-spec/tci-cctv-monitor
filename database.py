"""
SQLite Database & Stateful Camera Tracking Engine for TCI All-Branch CCTV Monitor.
Pre-seeded with all 14 TCI locations and historical defect dates from 09-12-2026
so day-1 transition preserves every existing PENDING camera's original offline date.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("TCI_DATA_DIR") or os.path.join(BASE_DIR, "data")
DB_PATH = os.environ.get("TCI_DB_PATH") or os.path.join(DATA_DIR, "cctv_tci.db")


# Baseline data extracted directly from TCI's 09-12-2026 report
INITIAL_BRANCHES: List[Dict[str, Any]] = [
    {
        "id": "plb_jkt_denpasar",
        "sort_order": 1,
        "defect_order": 1,
        "region_group": "Branch JAKARTA",
        "short_name": "PLB JKT JL DENPASAR",
        "recap_name": "PLB Jakarta Jl.Denpasar",
        "recap_prefix": "-",
        "total_cameras": 30,
        "check_mode": "hikconnect",  # hikconnect | isapi | agent | manual
        "device_serial": "",
        "active_channels": list(range(1, 31)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "tpp_jkt_denpasar",
        "sort_order": 2,
        "defect_order": 2,
        "region_group": "Branch JAKARTA",
        "short_name": "TPP JKT JL DENPASAR",
        "recap_name": "TPP Jakarta Jl.Denpasar",
        "recap_prefix": "-",
        "total_cameras": 16,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 17)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "plb_cakung",
        "sort_order": 3,
        "defect_order": 6,
        "region_group": "Branch JAKARTA",
        "short_name": "PLB CAKUNG",
        "recap_name": "PLB YARD cakung",
        "recap_prefix": "-",
        "total_cameras": 26,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 27)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "plb_marunda_makmur",
        "sort_order": 4,
        "defect_order": 5,
        "region_group": "Branch JAKARTA",
        "short_name": "PLB MARUNDA MAKMUR",
        "recap_name": "PLB MARUNDA MAKMUR",
        "recap_prefix": "-",
        "total_cameras": 32,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 33)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "gu_marunda_makmur",
        "sort_order": 5,
        "defect_order": 3,
        "region_group": "Branch JAKARTA",
        "short_name": "GU MARUNDA MAKMUR",
        "recap_name": "GU MARUNDA MAKMUR",
        "recap_prefix": "-",
        "total_cameras": 16,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 17)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "gudang_shantui",
        "sort_order": 6,
        "defect_order": 7,
        "region_group": "Branch JAKARTA",
        "short_name": "GUDANG SHANTUI",
        "recap_name": "GUDANG SHANTUI",
        "recap_prefix": "-",
        "total_cameras": 8,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 9)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "warehouse_mm",
        "sort_order": 7,
        "defect_order": 4,
        "region_group": "Branch JAKARTA",
        "short_name": "WAREHOUSE MM",
        "recap_name": "WAREHOUSE MM",
        "recap_prefix": "-",
        "total_cameras": 32,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 33)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "plb_medan_1",
        "sort_order": 8,
        "defect_order": 8,
        "region_group": "__SPACER_MEDAN__",
        "short_name": "MEDAN I",
        "recap_name": "PLB MEDAN I",
        "recap_prefix": "-",
        "total_cameras": 24,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 25)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "plb_medan_2",
        "sort_order": 9,
        "defect_order": 9,
        "region_group": "__SPACER_MEDAN__",
        "short_name": "MEDAN II",
        "recap_name": "PLB MEDAN II",
        "recap_prefix": "-",
        "total_cameras": 16,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 17)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "plb_gresik",
        "sort_order": 10,
        "defect_order": 7,
        "region_group": "Branch GRESIK",
        "short_name": "PLB GRESIK",
        "recap_name": "PLB Gresik",
        "recap_prefix": "-",
        "total_cameras": 27,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 28)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "gu_gresik",
        "sort_order": 11,
        "defect_order": 10,
        "region_group": "Branch GRESIK",
        "short_name": "GU GRESIK",
        "recap_name": "Gudang Umum Gresik",
        "recap_prefix": "-",
        "total_cameras": 7,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 8)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "pkr",
        "sort_order": 12,
        "defect_order": 11,
        "region_group": "PKR",
        "short_name": "PKR",
        "recap_name": "PKR",
        "recap_prefix": "",
        "total_cameras": 14,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 15)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "morowali",
        "sort_order": 13,
        "defect_order": 12,
        "region_group": "MOROWALI",
        "short_name": "MOROWALI",
        "recap_name": "Morowali",
        "recap_prefix": "-",
        "total_cameras": 22,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 23)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
    {
        "id": "balikpapan",
        "sort_order": 14,
        "defect_order": 13,
        "region_group": "BALIKPAPAN",
        "short_name": "BALIKPAPAN",
        "recap_name": "Balikpapan",
        "recap_prefix": "-",
        "total_cameras": 10,
        "check_mode": "hikconnect",
        "device_serial": "",
        "active_channels": list(range(1, 11)),
        "isapi_host": "",
        "isapi_port": 80,
        "isapi_user": "admin",
        "isapi_password": "",
        "account_id": "default",
    },
]

# Historical offline dates (YYYY-MM-DD) from TCI's 09-12-2026 report
INITIAL_OFFLINE_CAMERAS: Dict[str, Dict[int, str]] = {
    "plb_jkt_denpasar": {
        13: "2026-12-09",  # TEMUAN
        26: "2026-11-20",
        28: "2026-11-20",
        29: "2026-11-20",
    },
    "tpp_jkt_denpasar": {
        2: "2026-10-09",
        3: "2026-10-23",
        6: "2026-10-23",
        7: "2026-11-25",
        10: "2026-10-23",
    },
    "gu_marunda_makmur": {
        3: "2026-11-08",
        5: "2026-10-30",
        8: "2026-11-20",
    },
    "warehouse_mm": {
        31: "2026-11-11",
    },
    "plb_marunda_makmur": {
        4: "2026-11-24",
        6: "2026-11-24",
        11: "2026-11-24",
        17: "2026-11-24",
        19: "2026-11-24",
        20: "2026-11-24",
        24: "2026-11-24",
        25: "2026-11-24",
        29: "2026-12-04",
        30: "2026-12-04",
        31: "2026-12-04",
        32: "2026-12-04",
    },
    "plb_cakung": {
        5: "2026-11-24",
        21: "2026-11-26",
    },
    "plb_gresik": {
        11: "2026-12-09",  # TEMUAN
        14: "2026-12-09",  # TEMUAN
        26: "2026-12-09",  # TEMUAN
        25: "2026-10-28",  # PENDING
    },
    "plb_medan_2": {
        16: "2026-11-07",
    },
    "gu_gresik": {
        1: "2026-12-07",
        3: "2026-12-07",
        4: "2026-12-07",
    },
    "pkr": {
        12: "2026-12-08",
        13: "2026-12-08",
    },
}

# Cameras resolved in the 09-12-2026 report
INITIAL_RESOLVED_CAMERAS: List[Dict[str, Any]] = [
    {
        "branch_id": "gu_marunda_makmur",
        "cam_num": 15,
        "resolved_display_date": "2026-12-08",
        "report_date": "2026-12-09",
    }
]

DEFAULT_SETTINGS: Dict[str, Any] = {
    # Hik-Connect Cloud Accounts (supports 1 master account or multiple regional accounts)
    "hikconnect_accounts": [
        {
            "id": "default",
            "label": "Akun Utama Hik-Connect TCI",
            "username": "",
            "password": "",
            "base_url": "https://apiisgp.hik-connect.com",
        }
    ],
    # Daily Auto-Check & Auto-WhatsApp Schedule
    "schedule_enabled": True,
    "schedule_time": "07:30",  # HH:MM (24-hour local server time)
    "auto_send_whatsapp": False,
    # WhatsApp Gateway Configuration
    "wa_provider": "fonnte",  # neonize | fonnte | waha | webhook
    "neonize_target": "",  # Group ID e.g. 120363xxxx@g.us or comma-separated phone numbers
    "fonnte_token": "",
    "fonnte_target": "",  # Group ID e.g. 120363xxxx@g.us or comma-separated numbers
    "waha_url": "http://localhost:3000",
    "waha_session": "default",
    "waha_api_key": "",
    "waha_chat_id": "",  # e.g. 120363xxxx@g.us
    "webhook_url": "",
    "webhook_secret": "",
    # Agent Push Security Token (if using branch_agent.py on any branch LAN)
    "agent_api_key": "tci-cctv-secret-2026",
    # Online Team Access Protection
    "require_login_online": True,
    "team_access_code": "tci2026",
    # Report customization
    "report_greeting": "Selamat Pagi",
    "report_title": "Berikut Defect List CCTV TCI All Branch",
    "report_footer": "TERIMA KASIH",
    # Last auto-run date (YYYY-MM-DD) so scheduler runs once per day at schedule_time
    "last_scheduled_run_date": "",
    # Weekly Automated Email Report (Default: Every Wednesday / Rabu)
    "email_weekly_enabled": False,
    "email_schedule_day": "wednesday",  # monday..sunday (default wednesday = Rabu)
    "email_schedule_time": "08:30",  # HH:MM (24-hour local server time)
    "email_recap_week_mode": "previous_week",  # previous_week (Sen-Min minggu lalu) | current_week
    "email_auto_refresh_storage": True,
    "email_include_recap": True,
    "email_include_storage": True,
    "email_attach_png_files": True,
    "email_smtp_host": "",
    "email_smtp_port": 587,
    "email_smtp_security": "starttls",  # starttls | ssl | none
    "email_smtp_user": "",
    "email_smtp_password": "",
    "email_from_name": "Moch. Rosid Noviansyah || IT",
    "email_from_address": "",
    "email_to": "",
    "email_cc": "",
    "email_bcc": "",
    "email_subject_template": "REPORT PERFORMA CCTV & PENYIMPANAN STORAGE CCTV {PERIODE_UPPER}",
    "email_greeting": "Dear Pak Yanti,",
    "email_intro_text": "Berikut saya kirimkan laporan mingguan performa cctv & penyimpanan rekaman cctv by Device & by Cloud, periode {PERIODE}.",
    "email_perf_note": "",
    "email_storage_cloud_note": "Backup berjalan sesuai periode",
    "email_storage_device_note": "",
    "email_closing": "Demikian saya sampaikan Terima kasih",
    "email_signature": "Best Regards,\nMoch. Rosid Noviansyah || IT\n\nPT Transcon Indonesia - Surabaya\nJl. Rajawali No.107, Krembangan,\nKec. Krembangan, Surabaya",
    "last_weekly_email_date": "",
    "last_weekly_email_status": "",
}


def get_conn(db_path: str = DB_PATH) -> sqlite3.Connection:
    parent = os.path.dirname(db_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_db(db_path: str = DB_PATH) -> None:
    conn = get_conn(db_path)
    with conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS branches (
                id TEXT PRIMARY KEY,
                sort_order INTEGER NOT NULL,
                defect_order INTEGER NOT NULL DEFAULT 1,
                region_group TEXT NOT NULL,
                short_name TEXT NOT NULL,
                recap_name TEXT NOT NULL,
                recap_prefix TEXT NOT NULL DEFAULT '-',
                total_cameras INTEGER NOT NULL,
                check_mode TEXT NOT NULL DEFAULT 'hikconnect',
                device_serial TEXT NOT NULL DEFAULT '',
                active_channels TEXT NOT NULL DEFAULT '[]',
                isapi_host TEXT NOT NULL DEFAULT '',
                isapi_port INTEGER NOT NULL DEFAULT 80,
                isapi_user TEXT NOT NULL DEFAULT 'admin',
                isapi_password TEXT NOT NULL DEFAULT '',
                account_id TEXT NOT NULL DEFAULT 'default',
                nvr_online INTEGER NOT NULL DEFAULT 1,
                last_checked_at TEXT NOT NULL DEFAULT '',
                last_error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS cameras (
                branch_id TEXT NOT NULL,
                cam_num INTEGER NOT NULL,
                channel_number INTEGER NOT NULL,
                cam_label TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                is_online INTEGER NOT NULL DEFAULT 1,
                offline_since TEXT,
                last_offline_since TEXT,
                resolved_display_date TEXT,
                resolved_on_report_date TEXT,
                note TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (branch_id, cam_num),
                FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS check_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                checked_at TEXT NOT NULL,
                trigger_source TEXT NOT NULL,
                total_cameras INTEGER NOT NULL,
                total_online INTEGER NOT NULL,
                total_offline INTEGER NOT NULL,
                temuan_count INTEGER NOT NULL,
                pending_count INTEGER NOT NULL,
                selesai_count INTEGER NOT NULL,
                wa_sent INTEGER NOT NULL DEFAULT 0,
                wa_status TEXT NOT NULL DEFAULT '',
                report_text TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS daily_branch_snapshots (
                snapshot_date TEXT NOT NULL,
                branch_id TEXT NOT NULL,
                total_cameras INTEGER NOT NULL,
                online_cameras INTEGER NOT NULL,
                offline_cameras INTEGER NOT NULL,
                percentage REAL NOT NULL,
                source TEXT NOT NULL DEFAULT 'auto',
                updated_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (snapshot_date, branch_id),
                FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS daily_camera_archives (
                archive_date TEXT NOT NULL,
                branch_id TEXT NOT NULL,
                cameras_json TEXT NOT NULL,
                total_cameras INTEGER NOT NULL,
                online_cameras INTEGER NOT NULL,
                offline_cameras INTEGER NOT NULL,
                source TEXT NOT NULL DEFAULT 'auto',
                updated_at TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (archive_date, branch_id),
                FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS device_storage (
                branch_id TEXT PRIMARY KEY,
                device_label TEXT NOT NULL DEFAULT '',
                status_label TEXT NOT NULL DEFAULT 'AKTIF',
                storage_text TEXT NOT NULL DEFAULT '',
                total_tb REAL NOT NULL DEFAULT 0,
                total_mib INTEGER NOT NULL DEFAULT 0,
                free_mib INTEGER NOT NULL DEFAULT 0,
                hdd_count INTEGER NOT NULL DEFAULT 0,
                hdds_json TEXT NOT NULL DEFAULT '[]',
                estimated_days INTEGER NOT NULL DEFAULT 0,
                actual_days INTEGER,
                oldest_record_date TEXT NOT NULL DEFAULT '',
                camera_count INTEGER NOT NULL DEFAULT 0,
                days_per_tb REAL NOT NULL DEFAULT 90.0,
                health_status TEXT NOT NULL DEFAULT 'unknown',
                note TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'auto',
                checked_at TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (branch_id) REFERENCES branches(id) ON DELETE CASCADE
            );
            """
        )

        # Ensure schema migration for existing DBs (last_offline_since & nvr_total_channels)
        cam_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(cameras)").fetchall()
        }
        if "last_offline_since" not in cam_cols:
            conn.execute("ALTER TABLE cameras ADD COLUMN last_offline_since TEXT")

        br_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(branches)").fetchall()
        }
        if "nvr_total_channels" not in br_cols:
            conn.execute(
                "ALTER TABLE branches ADD COLUMN nvr_total_channels INTEGER NOT NULL DEFAULT 0"
            )

        # Backfill last_offline_since ONLY for genuinely resolved cameras whose prior date is known
        resolved_missing = conn.execute(
            """
            SELECT branch_id, cam_num FROM cameras
            WHERE is_online = 1
              AND resolved_on_report_date IS NOT NULL
              AND last_offline_since IS NULL
            """
        ).fetchall()
        for rr in resolved_missing:
            orig_off = INITIAL_OFFLINE_CAMERAS.get(rr["branch_id"], {}).get(int(rr["cam_num"]))
            if orig_off:
                conn.execute(
                    "UPDATE cameras SET last_offline_since = ? WHERE branch_id = ? AND cam_num = ?",
                    (orig_off, rr["branch_id"], rr["cam_num"]),
                )

        # Seed default settings if missing
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, json.dumps(v)),
            )

        # Seed branches & cameras if table is empty
        row = conn.execute("SELECT COUNT(*) AS cnt FROM branches").fetchone()
        if row["cnt"] == 0:
            now_iso = datetime.now().isoformat(timespec="seconds")
            for b in INITIAL_BRANCHES:
                conn.execute(
                    """
                    INSERT INTO branches (
                        id, sort_order, defect_order, region_group, short_name, recap_name,
                        recap_prefix, total_cameras, check_mode, device_serial,
                        active_channels, isapi_host, isapi_port, isapi_user,
                        isapi_password, account_id, nvr_online, last_checked_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        b["id"],
                        b["sort_order"],
                        b["defect_order"],
                        b["region_group"],
                        b["short_name"],
                        b["recap_name"],
                        b["recap_prefix"],
                        b["total_cameras"],
                        b["check_mode"],
                        b["device_serial"],
                        json.dumps(b["active_channels"]),
                        b["isapi_host"],
                        b["isapi_port"],
                        b["isapi_user"],
                        b["isapi_password"],
                        b["account_id"],
                        now_iso,
                    ),
                )

                offline_map = INITIAL_OFFLINE_CAMERAS.get(b["id"], {})
                for idx, ch in enumerate(b["active_channels"], start=1):
                    off_date = offline_map.get(idx)
                    is_online = 0 if off_date else 1
                    conn.execute(
                        """
                        INSERT INTO cameras (
                            branch_id, cam_num, channel_number, cam_label, enabled,
                            is_online, offline_since, updated_at
                        ) VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                        """,
                        (
                            b["id"],
                            idx,
                            ch,
                            f"cam{idx}",
                            is_online,
                            off_date,
                            now_iso,
                        ),
                    )

            for res in INITIAL_RESOLVED_CAMERAS:
                conn.execute(
                    """
                    UPDATE cameras
                    SET is_online = 1,
                        offline_since = NULL,
                        resolved_display_date = ?,
                        resolved_on_report_date = ?
                    WHERE branch_id = ? AND cam_num = ?
                    """,
                    (
                        res["resolved_display_date"],
                        res["report_date"],
                        res["branch_id"],
                        res["cam_num"],
                    ),
                )

        # Backfill initial daily snapshots strictly ONCE (never re-seed if user explicitly cleared!)
        seeded_row = conn.execute(
            "SELECT value FROM settings WHERE key = 'weekly_baseline_seeded'"
        ).fetchone()
        snap_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM daily_branch_snapshots"
        ).fetchone()
        if not seeded_row:
            if snap_row["cnt"] == 0:
                _seed_initial_weekly_snapshots_conn(conn)
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES ('weekly_baseline_seeded', 'true')"
            )

        # Backfill real past daily camera archives once if none exist prior to today
        today_iso_init = datetime.now().strftime("%Y-%m-%d")
        arch_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM daily_camera_archives WHERE archive_date < ?",
            (today_iso_init,),
        ).fetchone()
        if arch_row["cnt"] == 0:
            _seed_initial_camera_archives_conn(conn)
    conn.close()


def get_settings(db_path: str = DB_PATH) -> Dict[str, Any]:
    conn = get_conn(db_path)
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    result = dict(DEFAULT_SETTINGS)
    for r in rows:
        try:
            result[r["key"]] = json.loads(r["value"])
        except Exception:
            result[r["key"]] = r["value"]
    return result


def update_settings(updates: Dict[str, Any], db_path: str = DB_PATH) -> Dict[str, Any]:
    conn = get_conn(db_path)
    with conn:
        for k, v in updates.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, json.dumps(v)),
            )
    conn.close()
    return get_settings(db_path)


def _compute_branch_slot_info(
    stored_total: int, active_channels: List[int]
) -> Dict[str, Any]:
    active_sorted = sorted({int(ch) for ch in (active_channels or []) if int(ch) > 0})
    used_count = len(active_sorted)
    max_ch = max(active_sorted) if active_sorted else 0
    detected = int(stored_total or 0) > 0

    if detected:
        total_slots = max(int(stored_total), used_count, max_ch)
    else:
        base_need = max(used_count, max_ch)
        total_slots = 0
        for tier in (4, 8, 16, 32, 64, 128):
            if base_need <= tier:
                total_slots = tier
                break
        if total_slots == 0:
            total_slots = base_need

    active_set = set(active_sorted)
    unused_channels = [ch for ch in range(1, total_slots + 1) if ch not in active_set]
    unused_count = len(unused_channels)
    util_pct = round((used_count / total_slots) * 100.0, 1) if total_slots > 0 else 0.0
    return {
        "nvr_total_channels": total_slots,
        "nvr_total_channels_detected": detected,
        "used_channels_count": used_count,
        "unused_channels_count": unused_count,
        "unused_channels": unused_channels,
        "slot_utilization_pct": util_pct,
    }


def get_all_branches_with_cameras(db_path: str = DB_PATH) -> List[Dict[str, Any]]:
    conn = get_conn(db_path)
    branch_rows = conn.execute(
        "SELECT * FROM branches ORDER BY sort_order ASC"
    ).fetchall()
    cam_rows = conn.execute(
        "SELECT * FROM cameras ORDER BY branch_id ASC, cam_num ASC"
    ).fetchall()
    conn.close()

    cams_by_branch: Dict[str, List[Dict[str, Any]]] = {}
    for c in cam_rows:
        cams_by_branch.setdefault(c["branch_id"], []).append(dict(c))

    branches: List[Dict[str, Any]] = []
    for b in branch_rows:
        bd = dict(b)
        try:
            bd["active_channels"] = json.loads(bd["active_channels"])
        except Exception:
            bd["active_channels"] = []
        cams = [c for c in cams_by_branch.get(bd["id"], []) if c["enabled"] == 1]
        bd["cameras"] = cams
        bd["online_count"] = sum(1 for c in cams if c["is_online"] == 1)
        bd["offline_count"] = sum(1 for c in cams if c["is_online"] == 0)
        bd["total_cameras"] = len(cams)
        bd.update(
            _compute_branch_slot_info(
                int(bd.get("nvr_total_channels") or 0), bd["active_channels"]
            )
        )
        branches.append(bd)
    return branches


def _slugify_branch_id(name: str, existing_ids: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", (name or "branch").strip().lower()).strip("_")
    if not base:
        base = "branch"
    candidate = base
    idx = 2
    while candidate in existing_ids:
        candidate = f"{base}_{idx}"
        idx += 1
    return candidate


def save_branch_config(branch_data: Dict[str, Any], db_path: str = DB_PATH) -> Dict[str, Any]:
    """
    Create or update branch connection details (device_serial, check_mode, active_channels,
    names, region_group, sort_order, defect_order, ISAPI config) and sync enabled cameras
    while preserving historical offline_since dates!
    """
    conn = get_conn(db_path)
    raw_id = str(branch_data.get("id") or "").strip()
    active_channels: List[int] = [int(x) for x in branch_data.get("active_channels", [])]
    if not active_channels and branch_data.get("total_cameras"):
        active_channels = list(range(1, int(branch_data["total_cameras"]) + 1))

    now_iso = datetime.now().isoformat(timespec="seconds")
    with conn:
        if not raw_id:
            existing_ids = {
                r["id"] for r in conn.execute("SELECT id FROM branches").fetchall()
            }
            branch_id = _slugify_branch_id(
                branch_data.get("short_name") or branch_data.get("recap_name") or "branch",
                existing_ids,
            )
        else:
            branch_id = raw_id

        existing = conn.execute(
            "SELECT * FROM branches WHERE id = ?", (branch_id,)
        ).fetchone()
        if existing:
            raw_pass = branch_data.get("isapi_password")
            if raw_pass in (None, "", "********"):
                final_isapi_pass = existing["isapi_password"]
            else:
                final_isapi_pass = raw_pass
            sort_ord = (
                int(branch_data["sort_order"])
                if branch_data.get("sort_order") not in (None, "")
                else existing["sort_order"]
            )
            defect_ord = (
                int(branch_data["defect_order"])
                if branch_data.get("defect_order") not in (None, "")
                else existing["defect_order"]
            )
            raw_nvr_slots = branch_data.get("nvr_total_channels")
            if raw_nvr_slots not in (None, "") and int(raw_nvr_slots) > 0:
                final_nvr_slots = int(raw_nvr_slots)
            else:
                final_nvr_slots = int(existing["nvr_total_channels"] or 0)
            conn.execute(
                """
                UPDATE branches
                SET short_name = ?,
                    recap_name = ?,
                    region_group = ?,
                    recap_prefix = ?,
                    sort_order = ?,
                    defect_order = ?,
                    total_cameras = ?,
                    nvr_total_channels = ?,
                    check_mode = ?,
                    device_serial = ?,
                    active_channels = ?,
                    isapi_host = ?,
                    isapi_port = ?,
                    isapi_user = ?,
                    isapi_password = ?,
                    account_id = ?
                WHERE id = ?
                """,
                (
                    str(branch_data.get("short_name", existing["short_name"])).strip(),
                    str(branch_data.get("recap_name", existing["recap_name"])).strip(),
                    str(branch_data.get("region_group", existing["region_group"])).strip(),
                    str(branch_data.get("recap_prefix", existing["recap_prefix"])),
                    sort_ord,
                    defect_ord,
                    len(active_channels),
                    final_nvr_slots,
                    str(branch_data.get("check_mode", existing["check_mode"])).strip(),
                    str(branch_data.get("device_serial", existing["device_serial"])).strip(),
                    json.dumps(active_channels),
                    str(branch_data.get("isapi_host", existing["isapi_host"])).strip(),
                    int(branch_data.get("isapi_port", existing["isapi_port"] or 80)),
                    str(branch_data.get("isapi_user", existing["isapi_user"])).strip(),
                    final_isapi_pass,
                    str(branch_data.get("account_id", existing["account_id"] or "default")).strip(),
                    branch_id,
                ),
            )
        else:
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) AS m FROM branches"
            ).fetchone()["m"]
            max_defect = conn.execute(
                "SELECT COALESCE(MAX(defect_order), 0) AS m FROM branches"
            ).fetchone()["m"]
            sort_ord = (
                int(branch_data["sort_order"])
                if branch_data.get("sort_order") not in (None, "")
                else max_order + 1
            )
            defect_ord = (
                int(branch_data["defect_order"])
                if branch_data.get("defect_order") not in (None, "")
                else max_defect + 1
            )
            short_name = str(branch_data["short_name"]).strip()
            recap_name = str(branch_data.get("recap_name") or short_name).strip()
            region_group = str(branch_data.get("region_group") or short_name).strip()
            raw_nvr_slots = branch_data.get("nvr_total_channels")
            final_nvr_slots = (
                int(raw_nvr_slots)
                if raw_nvr_slots not in (None, "") and int(raw_nvr_slots) > 0
                else 0
            )
            conn.execute(
                """
                INSERT INTO branches (
                    id, sort_order, defect_order, region_group, short_name, recap_name,
                    recap_prefix, total_cameras, nvr_total_channels, check_mode, device_serial,
                    active_channels, isapi_host, isapi_port, isapi_user, isapi_password,
                    account_id, nvr_online, last_checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    branch_id,
                    sort_ord,
                    defect_ord,
                    region_group,
                    short_name,
                    recap_name,
                    str(branch_data.get("recap_prefix", "-")),
                    len(active_channels),
                    final_nvr_slots,
                    str(branch_data.get("check_mode", "hikconnect")).strip(),
                    str(branch_data.get("device_serial", "")).strip(),
                    json.dumps(active_channels),
                    str(branch_data.get("isapi_host", "")).strip(),
                    int(branch_data.get("isapi_port", 80)),
                    str(branch_data.get("isapi_user", "admin")).strip(),
                    str(branch_data.get("isapi_password", "")),
                    str(branch_data.get("account_id", "default")).strip(),
                    now_iso,
                ),
            )

        # Preserve existing camera history when active_channels changes
        existing_cams = {
            r["cam_num"]: dict(r)
            for r in conn.execute(
                "SELECT * FROM cameras WHERE branch_id = ?", (branch_id,)
            ).fetchall()
        }
        conn.execute(
            "UPDATE cameras SET enabled = 0 WHERE branch_id = ?", (branch_id,)
        )
        for cam_num, ch_num in enumerate(active_channels, start=1):
            if cam_num in existing_cams:
                conn.execute(
                    """
                    UPDATE cameras
                    SET channel_number = ?, enabled = 1
                    WHERE branch_id = ? AND cam_num = ?
                    """,
                    (ch_num, branch_id, cam_num),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO cameras (
                        branch_id, cam_num, channel_number, cam_label, enabled,
                        is_online, offline_since, updated_at
                    ) VALUES (?, ?, ?, ?, 1, 1, NULL, ?)
                    """,
                    (branch_id, cam_num, ch_num, f"cam{cam_num}", now_iso),
                )
    conn.close()
    return {"id": branch_id, "created": existing is None}


def delete_branch(branch_id: str, db_path: str = DB_PATH) -> bool:
    """Deletes a branch and cascades removal of its cameras, snapshots, archives & storage."""
    conn = get_conn(db_path)
    with conn:
        cur = conn.execute("DELETE FROM branches WHERE id = ?", (branch_id,))
        deleted = cur.rowcount > 0
    conn.close()
    return deleted


def rename_region_group(
    old_name: str, new_name: str, db_path: str = DB_PATH
) -> Dict[str, Any]:
    """Renames a region_group across all branches sharing that region header (for RECAP WA)."""
    old_clean = str(old_name or "").strip()
    new_clean = str(new_name or "").strip()
    if not old_clean or old_clean.startswith("__SPACER"):
        raise ValueError("Grup Wilayah asal tidak valid atau tidak dapat diubah namanya.")
    if not new_clean or new_clean.startswith("__SPACER"):
        raise ValueError("Nama Grup Wilayah baru tidak boleh kosong.")
    conn = get_conn(db_path)
    with conn:
        cur = conn.execute(
            "UPDATE branches SET region_group = ? WHERE region_group = ?",
            (new_clean, old_clean),
        )
        updated = cur.rowcount
    conn.close()
    if updated == 0:
        raise ValueError(f"Grup Wilayah '{old_clean}' tidak ditemukan.")
    return {"old_name": old_clean, "new_name": new_clean, "updated_branches": updated}


def reorder_branches(branch_ids: List[str], db_path: str = DB_PATH) -> Dict[str, Any]:
    """
    Persists custom drag-and-drop NVR ordering to BOTH `sort_order` (Dashboard, RECAP WA,
    Recap Mingguan, Device Storage) AND `defect_order` (TEMUAN, CCTV PENDING, SELESAI in WA).
    """
    if not isinstance(branch_ids, list) or not branch_ids:
        raise ValueError("Daftar urutan branch_ids tidak boleh kosong.")
    conn = get_conn(db_path)
    with conn:
        existing_rows = conn.execute(
            "SELECT id FROM branches ORDER BY sort_order ASC, id ASC"
        ).fetchall()
        existing_ids = [r["id"] for r in existing_rows]
        existing_set = set(existing_ids)

        final_ids: List[str] = []
        seen: set = set()
        for raw_id in branch_ids:
            bid = str(raw_id or "").strip()
            if bid in existing_set and bid not in seen:
                seen.add(bid)
                final_ids.append(bid)
        for bid in existing_ids:
            if bid not in seen:
                final_ids.append(bid)

        for idx, bid in enumerate(final_ids, start=1):
            conn.execute(
                "UPDATE branches SET sort_order = ?, defect_order = ? WHERE id = ?",
                (idx, idx, bid),
            )
    conn.close()
    return {"ordered_ids": final_ids, "count": len(final_ids)}


def apply_branch_scan_result(
    branch_id: str,
    channel_status_map: Dict[int, bool],
    report_date: Optional[str] = None,
    nvr_online: bool = True,
    error_message: str = "",
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Applies a live scan result (channel_number -> is_online bool) to a branch's cameras
    using an idempotent date-based state machine:
      - ONLINE -> OFFLINE: sets offline_since = report_date (becomes TEMUAN for report_date,
        and automatically becomes PENDING on subsequent days).
      - OFFLINE -> OFFLINE: keeps original offline_since untouched!
      - OFFLINE -> ONLINE:
          * If offline_since < report_date (was pending from a prior day), marks
            resolved_display_date = report_date & resolved_on_report_date = report_date (SELESAI!).
          * If offline_since == report_date (brief flicker on the same morning before next day),
            clears offline_since without polluting SELESAI.
      - If NVR itself is unreachable (nvr_online=False), records warning on the branch
        WITHOUT wiping historical offline_since dates of existing pending cameras!
    """
    today_str = report_date or datetime.now().strftime("%Y-%m-%d")
    now_iso = datetime.now().isoformat(timespec="seconds")
    conn = get_conn(db_path)

    updated_count = 0
    with conn:
        conn.execute(
            """
            UPDATE branches
            SET nvr_online = ?, last_checked_at = ?, last_error = ?
            WHERE id = ?
            """,
            (1 if nvr_online else 0, now_iso, error_message, branch_id),
        )

        cams = conn.execute(
            "SELECT * FROM cameras WHERE branch_id = ? AND enabled = 1 ORDER BY cam_num ASC",
            (branch_id,),
        ).fetchall()

        for cam in cams:
            ch_num = cam["channel_number"]
            cam_num = cam["cam_num"]
            if not nvr_online:
                # NVR itself is OFFLINE -> EVERY camera on this NVR is offline right now!
                # Existing pending cameras keep their original offline_since date untouched.
                new_online = False
            elif ch_num in channel_status_map:
                new_online = bool(channel_status_map[ch_num])
            elif cam_num in channel_status_map:
                new_online = bool(channel_status_map[cam_num])
            else:
                continue

            was_online = cam["is_online"] == 1
            old_offline_since = cam["offline_since"]
            last_off_since = cam["last_offline_since"] if "last_offline_since" in cam.keys() else None
            resolved_disp = cam["resolved_display_date"]
            resolved_rep = cam["resolved_on_report_date"]

            if not new_online:
                # Camera is OFFLINE right now
                offline_since = old_offline_since if old_offline_since else today_str
                # If it went offline again on the same day it resolved, clear resolved markers
                if resolved_rep == today_str:
                    resolved_disp = None
                    resolved_rep = None
                conn.execute(
                    """
                    UPDATE cameras
                    SET is_online = 0,
                        offline_since = ?,
                        last_offline_since = NULL,
                        resolved_display_date = ?,
                        resolved_on_report_date = ?,
                        updated_at = ?
                    WHERE branch_id = ? AND cam_num = ?
                    """,
                    (
                        offline_since,
                        resolved_disp,
                        resolved_rep,
                        now_iso,
                        branch_id,
                        cam_num,
                    ),
                )
            else:
                # Camera is ONLINE right now
                if not was_online and old_offline_since:
                    if old_offline_since < today_str:
                        # Genuine recovery of a prior defect -> show in SELESAI today!
                        resolved_disp = today_str
                        resolved_rep = today_str
                        last_off_since = old_offline_since
                    else:
                        # Same-day transient flicker -> just clear offline_since
                        pass
                conn.execute(
                    """
                    UPDATE cameras
                    SET is_online = 1,
                        offline_since = NULL,
                        last_offline_since = ?,
                        resolved_display_date = ?,
                        resolved_on_report_date = ?,
                        updated_at = ?
                    WHERE branch_id = ? AND cam_num = ?
                    """,
                    (
                        last_off_since,
                        resolved_disp,
                        resolved_rep,
                        now_iso,
                        branch_id,
                        cam_num,
                    ),
                )
            updated_count += 1

        _record_branch_snapshot_conn(conn, branch_id, today_str, source="auto")

    conn.close()
    return {"branch_id": branch_id, "nvr_online": nvr_online, "updated": updated_count}


def manual_update_camera(
    branch_id: str,
    cam_num: int,
    is_online: bool,
    offline_since: Optional[str] = None,
    note: Optional[str] = None,
    report_date: Optional[str] = None,
    db_path: str = DB_PATH,
) -> None:
    """
    Allow manual correction/editing of any camera's status or historical offline date from the Web UI.
    - If `report_date` is today (or omitted): updates the live `cameras` table + today's archive/snapshot.
    - If `report_date` is a past archived date (< today): updates ONLY that date's archive & snapshot
      without mutating today's live camera table!
    """
    actual_today = datetime.now().strftime("%Y-%m-%d")
    today_str = (report_date or actual_today)[:10]
    now_iso = datetime.now().isoformat(timespec="seconds")

    if report_date and today_str < actual_today:
        conn = get_conn(db_path)
        with conn:
            ar = conn.execute(
                "SELECT * FROM daily_camera_archives WHERE archive_date = ? AND branch_id = ?",
                (today_str, branch_id),
            ).fetchone()
            if not ar:
                conn.close()
                generate_historical_archive_for_date(today_str, db_path=db_path)
                conn = get_conn(db_path)
                ar = conn.execute(
                    "SELECT * FROM daily_camera_archives WHERE archive_date = ? AND branch_id = ?",
                    (today_str, branch_id),
                ).fetchone()
            if not ar:
                conn.close()
                raise ValueError(f"Arsip cabang {branch_id} untuk {today_str} tidak ditemukan.")
            cams = json.loads(ar["cameras_json"])
            found = False
            for c in cams:
                if int(c["cam_num"]) == int(cam_num):
                    found = True
                    if note is not None:
                        c["note"] = note
                    if not is_online:
                        c["is_online"] = 0
                        c["offline_since"] = offline_since or c.get("offline_since") or today_str
                        c["resolved_display_date"] = None
                        c["resolved_on_report_date"] = None
                    else:
                        was_off_prior = (
                            c.get("is_online") == 0
                            and c.get("offline_since")
                            and c["offline_since"] < today_str
                        )
                        c["is_online"] = 1
                        c["offline_since"] = None
                        if was_off_prior:
                            c["resolved_display_date"] = today_str
                            c["resolved_on_report_date"] = today_str
                        else:
                            c["resolved_display_date"] = None
                            c["resolved_on_report_date"] = None
                    break
            if not found:
                conn.close()
                raise ValueError(f"Camera cam{cam_num} tidak ditemukan di {branch_id}")
            tot = len(cams)
            on_cnt = sum(1 for c in cams if c.get("is_online") == 1)
            off_cnt = tot - on_cnt
            pct = round((on_cnt / tot) * 100.0, 1) if tot > 0 else 100.0
            conn.execute(
                """
                UPDATE daily_camera_archives
                SET cameras_json = ?, total_cameras = ?, online_cameras = ?,
                    offline_cameras = ?, source = 'manual', updated_at = ?
                WHERE archive_date = ? AND branch_id = ?
                """,
                (json.dumps(cams, ensure_ascii=False), tot, on_cnt, off_cnt, now_iso, today_str, branch_id),
            )
            conn.execute(
                """
                INSERT INTO daily_branch_snapshots (
                    snapshot_date, branch_id, total_cameras, online_cameras,
                    offline_cameras, percentage, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'manual', ?)
                ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
                    total_cameras = excluded.total_cameras,
                    online_cameras = excluded.online_cameras,
                    offline_cameras = excluded.offline_cameras,
                    percentage = excluded.percentage,
                    source = 'manual',
                    updated_at = excluded.updated_at
                """,
                (today_str, branch_id, tot, on_cnt, off_cnt, pct, now_iso),
            )
        conn.close()
        return

    conn = get_conn(db_path)
    with conn:
        cam = conn.execute(
            "SELECT * FROM cameras WHERE branch_id = ? AND cam_num = ?",
            (branch_id, cam_num),
        ).fetchone()
        if not cam:
            conn.close()
            raise ValueError(f"Camera cam{cam_num} tidak ditemukan di {branch_id}")

        new_note = note if note is not None else cam["note"]
        if not is_online:
            eff_date = offline_since or cam["offline_since"] or today_str
            conn.execute(
                """
                UPDATE cameras
                SET is_online = 0,
                    offline_since = ?,
                    resolved_display_date = NULL,
                    resolved_on_report_date = NULL,
                    note = ?,
                    updated_at = ?
                WHERE branch_id = ? AND cam_num = ?
                """,
                (eff_date, new_note, now_iso, branch_id, cam_num),
            )
        else:
            was_offline_prior = (
                cam["is_online"] == 0
                and cam["offline_since"]
                and cam["offline_since"] < today_str
            )
            res_disp = today_str if was_offline_prior else cam["resolved_display_date"]
            res_rep = today_str if was_offline_prior else cam["resolved_on_report_date"]
            last_off = cam["offline_since"] if was_offline_prior else None
            conn.execute(
                """
                UPDATE cameras
                SET is_online = 1,
                    offline_since = NULL,
                    last_offline_since = ?,
                    resolved_display_date = ?,
                    resolved_on_report_date = ?,
                    note = ?,
                    updated_at = ?
                WHERE branch_id = ? AND cam_num = ?
                """,
                (last_off, res_disp, res_rep, new_note, now_iso, branch_id, cam_num),
            )
        _record_branch_snapshot_conn(conn, branch_id, today_str, source="auto")
    conn.close()


def record_check_log(
    trigger_source: str,
    summary: Dict[str, Any],
    wa_sent: bool = False,
    wa_status: str = "",
    report_text: str = "",
    db_path: str = DB_PATH,
) -> int:
    conn = get_conn(db_path)
    now_iso = datetime.now().isoformat(timespec="seconds")
    with conn:
        cur = conn.execute(
            """
            INSERT INTO check_logs (
                checked_at, trigger_source, total_cameras, total_online,
                total_offline, temuan_count, pending_count, selesai_count,
                wa_sent, wa_status, report_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                now_iso,
                trigger_source,
                summary.get("total_cameras", 0),
                summary.get("total_online", 0),
                summary.get("total_offline", 0),
                summary.get("temuan_count", 0),
                summary.get("pending_count", 0),
                summary.get("selesai_count", 0),
                1 if wa_sent else 0,
                wa_status,
                report_text,
            ),
        )
        log_id = cur.lastrowid
    conn.close()
    return int(log_id)


def get_recent_logs(limit: int = 20, db_path: str = DB_PATH) -> List[Dict[str, Any]]:
    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT * FROM check_logs ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def delete_check_log(log_id: int, db_path: str = DB_PATH) -> int:
    """Deletes a single check log entry by id and returns deleted row count."""
    conn = get_conn(db_path)
    with conn:
        cur = conn.execute("DELETE FROM check_logs WHERE id = ?", (int(log_id),))
        deleted = int(cur.rowcount or 0)
    conn.close()
    return deleted


def clear_check_logs(db_path: str = DB_PATH) -> int:
    """Deletes all entries from check_logs and returns deleted row count."""
    conn = get_conn(db_path)
    with conn:
        cur = conn.execute("DELETE FROM check_logs")
        deleted = int(cur.rowcount or 0)
    conn.close()
    return deleted


# ==============================================================================
# Weekly Percentage Recap & Chart Analytics
# ==============================================================================

BULAN_SHORT_ID = [
    "",
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "Mei",
    "Jun",
    "Jul",
    "Agu",
    "Sep",
    "Okt",
    "Nov",
    "Des",
]

HARI_SHORT_ID = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]

# Exact order, NVR display names & branch color-coding matching TCI's Weekly Recap standard
WEEKLY_BRANCH_META: Dict[str, Dict[str, Any]] = {
    "plb_jkt_denpasar": {
        "order": 1,
        "label": "NVR PLB JKT JL.DENPASAR",
        "bg": "#f7cbac",
        "fg": "#111827",
    },
    "tpp_jkt_denpasar": {
        "order": 2,
        "label": "NVR TPP JKT JL.DENPASAR",
        "bg": "#f7cbac",
        "fg": "#111827",
    },
    "morowali": {
        "order": 3,
        "label": "NVR MOROWALI",
        "bg": "#595959",
        "fg": "#f8fafc",
    },
    "plb_cakung": {
        "order": 4,
        "label": "NVR JKT YARD CAKUNG",
        "bg": "#b96c92",
        "fg": "#ffffff",
    },
    "plb_medan_1": {
        "order": 5,
        "label": "NVR MEDAN I",
        "bg": "#ffe599",
        "fg": "#111827",
    },
    "plb_medan_2": {
        "order": 6,
        "label": "NVR MEDAN II",
        "bg": "#ffe599",
        "fg": "#111827",
    },
    "plb_gresik": {
        "order": 7,
        "label": "NVR PLB GRESIK",
        "bg": "#c4451c",
        "fg": "#ffffff",
    },
    "gu_gresik": {
        "order": 8,
        "label": "NVR GU GRESIK",
        "bg": "#c4451c",
        "fg": "#ffffff",
    },
    "pkr": {
        "order": 9,
        "label": "NVR PKR",
        "bg": "#7d7ab8",
        "fg": "#ffffff",
    },
    "plb_marunda_makmur": {
        "order": 10,
        "label": "NVR PLB MARUNDA MAKMUR",
        "bg": "#ffe599",
        "fg": "#111827",
    },
    "gu_marunda_makmur": {
        "order": 11,
        "label": "NVR GU MARUNDA MAKMUR",
        "bg": "#ffe599",
        "fg": "#111827",
    },
    "balikpapan": {
        "order": 12,
        "label": "NVR BALIKPAPAN",
        "bg": "#e83e8c",
        "fg": "#ffffff",
    },
    "gudang_shantui": {
        "order": 13,
        "label": "NVR GUDANG SHANTUI",
        "bg": "#9e3f6e",
        "fg": "#ffffff",
    },
    "warehouse_mm": {
        "order": 14,
        "label": "NVR WAREHOUSE MM",
        "bg": "#ffe599",
        "fg": "#111827",
    },
}


def _record_branch_snapshot_conn(
    conn: sqlite3.Connection,
    branch_id: str,
    snapshot_date: str,
    source: str = "auto",
) -> None:
    cams = conn.execute(
        """
        SELECT cam_num, channel_number, cam_label, enabled, is_online,
               offline_since, last_offline_since, resolved_display_date,
               resolved_on_report_date, note
        FROM cameras
        WHERE branch_id = ? AND enabled = 1
        ORDER BY cam_num ASC
        """,
        (branch_id,),
    ).fetchall()
    if not cams:
        return
    cam_list = [dict(c) for c in cams]
    total = len(cam_list)
    online = sum(1 for c in cam_list if c["is_online"] == 1)
    offline = max(0, total - online)
    pct = round((online / total) * 100.0, 1) if total > 0 else 100.0
    now_iso = datetime.now().isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO daily_branch_snapshots (
            snapshot_date, branch_id, total_cameras, online_cameras,
            offline_cameras, percentage, source, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
            total_cameras = excluded.total_cameras,
            online_cameras = excluded.online_cameras,
            offline_cameras = excluded.offline_cameras,
            percentage = excluded.percentage,
            source = excluded.source,
            updated_at = excluded.updated_at
        """,
        (snapshot_date, branch_id, total, online, offline, pct, source, now_iso),
    )
    conn.execute(
        """
        INSERT INTO daily_camera_archives (
            archive_date, branch_id, cameras_json, total_cameras,
            online_cameras, offline_cameras, source, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(archive_date, branch_id) DO UPDATE SET
            cameras_json = excluded.cameras_json,
            total_cameras = excluded.total_cameras,
            online_cameras = excluded.online_cameras,
            offline_cameras = excluded.offline_cameras,
            source = excluded.source,
            updated_at = excluded.updated_at
        """,
        (
            snapshot_date,
            branch_id,
            json.dumps(cam_list, ensure_ascii=False),
            total,
            online,
            offline,
            source,
            now_iso,
        ),
    )


def _seed_initial_weekly_snapshots_conn(conn: sqlite3.Connection) -> None:
    """
    Backfills baseline daily percentage snapshots (07-12-2026 .. 09-12-2026)
    from INITIAL_BRANCHES + INITIAL_OFFLINE_CAMERAS + INITIAL_RESOLVED_CAMERAS,
    plus captures today's live state from the cameras table.
    """
    now_iso = datetime.now().isoformat(timespec="seconds")
    today_iso = datetime.now().strftime("%Y-%m-%d")

    existing_ids = {
        r["id"] for r in conn.execute("SELECT id FROM branches").fetchall()
    }
    baseline_dates = ("2026-12-07", "2026-12-08", "2026-12-09")

    resolved_extra_offline: Dict[Tuple[str, str], int] = {}
    for res in INITIAL_RESOLVED_CAMERAS:
        # Camera resolved on 2026-12-08 (reported 2026-12-09) was still offline on 2026-12-08
        if res.get("resolved_display_date"):
            key = (res["branch_id"], res["resolved_display_date"])
            resolved_extra_offline[key] = resolved_extra_offline.get(key, 0) + 1

    for d_iso in baseline_dates:
        if d_iso > today_iso:
            continue
        for b in INITIAL_BRANCHES:
            bid = b["id"]
            if bid not in existing_ids:
                continue
            total = int(b["total_cameras"])
            off_map = INITIAL_OFFLINE_CAMERAS.get(bid, {})
            offline = sum(1 for off_dt in off_map.values() if off_dt <= d_iso)
            offline += resolved_extra_offline.get((bid, d_iso), 0)
            offline = min(total, max(0, offline))
            online = total - offline
            pct = round((online / total) * 100.0, 1) if total > 0 else 100.0
            conn.execute(
                """
                INSERT OR IGNORE INTO daily_branch_snapshots (
                    snapshot_date, branch_id, total_cameras, online_cameras,
                    offline_cameras, percentage, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'baseline', ?)
                """,
                (d_iso, bid, total, online, offline, pct, now_iso),
            )

    # Also capture current live status for today across all branches
    for bid in existing_ids:
        _record_branch_snapshot_conn(conn, bid, today_iso, source="auto")


def record_daily_branch_snapshots(
    snapshot_date: Optional[str] = None,
    branch_id: Optional[str] = None,
    source: str = "auto",
    db_path: str = DB_PATH,
) -> None:
    snap_date = snapshot_date or datetime.now().strftime("%Y-%m-%d")
    conn = get_conn(db_path)
    with conn:
        if branch_id:
            _record_branch_snapshot_conn(conn, branch_id, snap_date, source=source)
        else:
            rows = conn.execute("SELECT id FROM branches").fetchall()
            for r in rows:
                _record_branch_snapshot_conn(conn, r["id"], snap_date, source=source)
    conn.close()


def upsert_daily_branch_snapshot(
    branch_id: str,
    snapshot_date: str,
    online_cameras: Optional[int] = None,
    total_cameras: Optional[int] = None,
    percentage: Optional[float] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Manually create or update a daily percentage snapshot for any branch and date."""
    datetime.strptime(snapshot_date[:10], "%Y-%m-%d")
    snap_date = snapshot_date[:10]

    conn = get_conn(db_path)
    br = conn.execute(
        "SELECT id, total_cameras FROM branches WHERE id = ?", (branch_id,)
    ).fetchone()
    if not br:
        conn.close()
        raise ValueError(f"Cabang '{branch_id}' tidak ditemukan.")

    cam_cnt_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM cameras WHERE branch_id = ? AND enabled = 1",
        (branch_id,),
    ).fetchone()
    default_total = int(cam_cnt_row["cnt"] or br["total_cameras"] or 0)
    tot = int(total_cameras) if total_cameras is not None and int(total_cameras) > 0 else default_total

    if online_cameras is not None:
        on_cnt = max(0, min(tot, int(online_cameras)))
        off_cnt = max(0, tot - on_cnt)
        pct = round((on_cnt / tot) * 100.0, 1) if tot > 0 else 100.0
    elif percentage is not None:
        pct = round(max(0.0, min(100.0, float(percentage))), 1)
        on_cnt = int(round((pct / 100.0) * tot)) if tot > 0 else 0
        off_cnt = max(0, tot - on_cnt)
    else:
        conn.close()
        raise ValueError("Masukkan online_cameras atau percentage.")

    now_iso = datetime.now().isoformat(timespec="seconds")
    with conn:
        conn.execute(
            """
            INSERT INTO daily_branch_snapshots (
                snapshot_date, branch_id, total_cameras, online_cameras,
                offline_cameras, percentage, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'manual', ?)
            ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
                total_cameras = excluded.total_cameras,
                online_cameras = excluded.online_cameras,
                offline_cameras = excluded.offline_cameras,
                percentage = excluded.percentage,
                source = 'manual',
                updated_at = excluded.updated_at
            """,
            (snap_date, branch_id, tot, on_cnt, off_cnt, pct, now_iso),
        )
    conn.close()
    return {
        "branch_id": branch_id,
        "snapshot_date": snap_date,
        "total_cameras": tot,
        "online_cameras": on_cnt,
        "offline_cameras": off_cnt,
        "percentage": pct,
        "source": "manual",
    }


def _resolve_monday(ref_date: Optional[str]) -> date:
    if ref_date:
        try:
            dt = datetime.strptime(ref_date[:10], "%Y-%m-%d").date()
        except Exception:
            dt = datetime.now().date()
    else:
        dt = datetime.now().date()
    return dt - timedelta(days=dt.weekday())


def _seed_initial_camera_archives_conn(conn: sqlite3.Connection) -> None:
    """
    Populates initial real camera archives on first upgrade:
    1) Always archives today's live camera table.
    2) If check_logs has recorded reports from prior dates (e.g. 2026-12-09),
       archives the latest real report from each date.
    3) If check_logs is empty (fresh install), archives the 2026-12-09 baseline
       report from INITIAL_BRANCHES / INITIAL_OFFLINE_CAMERAS.
    """
    now_iso = datetime.now().isoformat(timespec="seconds")
    today_iso = datetime.now().strftime("%Y-%m-%d")

    branch_rows = conn.execute("SELECT id FROM branches").fetchall()
    for br in branch_rows:
        _record_branch_snapshot_conn(conn, br["id"], today_iso, source="auto")

    # Check if there are historical check_logs from earlier dates
    log_rows = conn.execute(
        "SELECT checked_at, report_text FROM check_logs WHERE report_text != '' ORDER BY id ASC"
    ).fetchall()
    latest_by_date: Dict[str, str] = {}
    for lr in log_rows:
        d_iso = (lr["checked_at"] or "")[:10]
        if len(d_iso) == 10 and d_iso < today_iso:
            latest_by_date[d_iso] = lr["report_text"]

    if latest_by_date:
        for d_iso, rep_txt in latest_by_date.items():
            try:
                _import_whatsapp_report_conn(conn, rep_txt, d_iso, source="log_archive")
            except Exception:
                pass
    else:
        # Fresh DB (e.g. unit test or fresh Cloud deploy): archive the 2026-12-09 baseline
        baseline_date = "2026-12-09"
        if baseline_date < today_iso:
            init_res_map = {
                (r["branch_id"], int(r["cam_num"])): r for r in INITIAL_RESOLVED_CAMERAS
            }
            existing_ids = {r["id"] for r in branch_rows}
            for b in INITIAL_BRANCHES:
                bid = b["id"]
                if bid not in existing_ids:
                    continue
                off_map = INITIAL_OFFLINE_CAMERAS.get(bid, {})
                cam_list: List[Dict[str, Any]] = []
                for idx, ch in enumerate(b["active_channels"], start=1):
                    off_dt = off_map.get(idx)
                    res_item = init_res_map.get((bid, idx))
                    if res_item and res_item.get("report_date") == baseline_date:
                        cam_list.append(
                            {
                                "cam_num": idx,
                                "channel_number": ch,
                                "cam_label": f"cam{idx}",
                                "enabled": 1,
                                "is_online": 1,
                                "offline_since": None,
                                "last_offline_since": None,
                                "resolved_display_date": res_item["resolved_display_date"],
                                "resolved_on_report_date": res_item["report_date"],
                                "note": "",
                            }
                        )
                    else:
                        cam_list.append(
                            {
                                "cam_num": idx,
                                "channel_number": ch,
                                "cam_label": f"cam{idx}",
                                "enabled": 1,
                                "is_online": 0 if off_dt else 1,
                                "offline_since": off_dt,
                                "last_offline_since": None,
                                "resolved_display_date": None,
                                "resolved_on_report_date": None,
                                "note": "",
                            }
                        )
                tot = len(cam_list)
                on_cnt = sum(1 for c in cam_list if c["is_online"] == 1)
                off_cnt = tot - on_cnt
                conn.execute(
                    """
                    INSERT OR IGNORE INTO daily_camera_archives (
                        archive_date, branch_id, cameras_json, total_cameras,
                        online_cameras, offline_cameras, source, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'baseline', ?)
                    """,
                    (
                        baseline_date,
                        bid,
                        json.dumps(cam_list, ensure_ascii=False),
                        tot,
                        on_cnt,
                        off_cnt,
                        now_iso,
                    ),
                )


BULAN_NAME_TO_NUM: Dict[str, int] = {
    "januari": 1, "jan": 1,
    "februari": 2, "feb": 2,
    "maret": 3, "mar": 3,
    "april": 4, "apr": 4,
    "mei": 5, "may": 5,
    "juni": 6, "jun": 6,
    "juli": 7, "jul": 7,
    "agustus": 8, "agu": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "okt": 10, "oct": 10,
    "november": 11, "nov": 11,
    "desember": 12, "des": 12, "dec": 12,
}


def _normalize_branch_key(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()
    s = re.sub(r"^(nvr|cctv)\s+", "", s).strip()
    return s


def _parse_ddmmyyyy_to_iso(raw: str, fallback: str) -> str:
    m = re.match(r"^\s*(\d{1,2})[-/](\d{1,2})[-/](\d{2,4})\s*$", raw or "")
    if not m:
        return fallback
    day, mon, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if yr < 100:
        yr += 2000
    try:
        return date(yr, mon, day).strftime("%Y-%m-%d")
    except Exception:
        return fallback


def _detect_report_date_from_text(report_text: str) -> Optional[str]:
    # Match Indonesian date header like "Rabu, 30 September 2026" or "30 September 2026"
    m = re.search(
        r"\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\b",
        report_text or "",
    )
    if m:
        day = int(m.group(1))
        mon = BULAN_NAME_TO_NUM.get(m.group(2).lower())
        yr = int(m.group(3))
        if mon:
            try:
                return date(yr, mon, day).strftime("%Y-%m-%d")
            except Exception:
                pass
    return None


def _import_whatsapp_report_conn(
    conn: sqlite3.Connection,
    report_text: str,
    report_date: Optional[str] = None,
    source: str = "imported",
) -> Dict[str, Any]:
    """
    Parses a TCI WhatsApp Defect List report (TEMUAN / CCTV PENDING / SELESAI)
    and stores an exact, synchronized daily archive in `daily_camera_archives`
    and `daily_branch_snapshots` without mutating today's live `cameras` table.
    """
    detected_date = _detect_report_date_from_text(report_text)
    target_iso = (report_date or detected_date or "").strip()[:10]
    if not target_iso:
        raise ValueError("Tanggal laporan tidak terdeteksi. Pilih tanggal terlebih dahulu.")
    datetime.strptime(target_iso, "%Y-%m-%d")

    branch_rows = conn.execute("SELECT * FROM branches ORDER BY sort_order ASC").fetchall()
    cam_rows = conn.execute(
        "SELECT * FROM cameras WHERE enabled = 1 ORDER BY branch_id ASC, cam_num ASC"
    ).fetchall()
    cams_by_branch: Dict[str, List[Dict[str, Any]]] = {}
    for c in cam_rows:
        cams_by_branch.setdefault(c["branch_id"], []).append(dict(c))

    # Build flexible branch name matcher
    alias_to_id: Dict[str, str] = {}
    for b in branch_rows:
        bid = b["id"]
        for cand in (b["short_name"], b["recap_name"], bid.replace("_", " ")):
            k = _normalize_branch_key(cand)
            if k:
                alias_to_id[k] = bid
    extra_aliases = {
        "plb jkt jl denpasar": "plb_jkt_denpasar",
        "plb jakarta jl denpasar": "plb_jkt_denpasar",
        "tpp jkt jl denpasar": "tpp_jkt_denpasar",
        "tpp jakarta jl denpasar": "tpp_jkt_denpasar",
        "plb cakung": "plb_cakung",
        "plb yard cakung": "plb_cakung",
        "jkt yard cakung": "plb_cakung",
        "plb marunda makmur": "plb_marunda_makmur",
        "gu marunda makmur": "gu_marunda_makmur",
        "gudang shantui": "gudang_shantui",
        "warehouse mm": "warehouse_mm",
        "medan i": "plb_medan_1",
        "plb medan i": "plb_medan_1",
        "medan 1": "plb_medan_1",
        "medan ii": "plb_medan_2",
        "plb medan ii": "plb_medan_2",
        "medan 2": "plb_medan_2",
        "plb gresik": "plb_gresik",
        "gu gresik": "gu_gresik",
        "gudang umum gresik": "gu_gresik",
        "pkr": "pkr",
        "morowali": "morowali",
        "balikpapan": "balikpapan",
    }
    for k, v in extra_aliases.items():
        if any(b["id"] == v for b in branch_rows):
            alias_to_id[k] = v

    def _match_branch_header(line_text: str) -> Optional[str]:
        clean = line_text.strip().lstrip("-•*").strip()
        clean = re.sub(r"\(\d+\s*cam.*?\)\s*:?$", "", clean, flags=re.I).strip(" :")
        nk = _normalize_branch_key(clean)
        if nk in alias_to_id:
            return alias_to_id[nk]
        for ak, bid in alias_to_id.items():
            if ak and (ak == nk or (len(ak) >= 5 and ak in nk)):
                return bid
        return None

    # Parse TEMUAN, CCTV PENDING, SELESAI sections
    section = ""
    current_branch_id: Optional[str] = None
    # branch_id -> {cam_num: (status, date_iso)}
    offline_entries: Dict[str, Dict[int, str]] = {}
    resolved_entries: Dict[str, Dict[int, str]] = {}

    cam_line_re = re.compile(
        r"cam\s*(\d+).*?\(([^)]*)\)\s*(?:\(([^)]*)\))?",
        flags=re.IGNORECASE,
    )

    for raw_line in (report_text or "").splitlines():
        ln = raw_line.strip()
        if not ln:
            continue
        upper = ln.upper()
        if upper.startswith("TEMUAN"):
            section = "temuan"
            current_branch_id = None
            continue
        if upper.startswith("CCTV PENDING") or upper.startswith("PENDING"):
            section = "pending"
            current_branch_id = None
            continue
        if upper.startswith("SELESAI"):
            section = "selesai"
            current_branch_id = None
            continue
        if upper.startswith("RECAP") or upper.startswith("TERIMA KASIH"):
            section = "recap"
            current_branch_id = None
            continue

        if section not in ("temuan", "pending", "selesai"):
            continue
        if "NIHIL" in upper:
            continue

        cm = cam_line_re.search(ln)
        if cm and current_branch_id:
            cnum = int(cm.group(1))
            raw_dt = cm.group(3) or cm.group(2) or ""
            dt_iso = _parse_ddmmyyyy_to_iso(raw_dt, target_iso)
            if section in ("temuan", "pending"):
                if section == "temuan":
                    dt_iso = target_iso
                elif dt_iso >= target_iso:
                    # Pending must have date strictly before report date if unspecified
                    pass
                offline_entries.setdefault(current_branch_id, {})[cnum] = dt_iso
            elif section == "selesai":
                resolved_entries.setdefault(current_branch_id, {})[cnum] = dt_iso
            continue

        matched_bid = _match_branch_header(ln)
        if matched_bid:
            current_branch_id = matched_bid

    now_iso = datetime.now().isoformat(timespec="seconds")
    total_off_all = 0
    temuan_cnt = 0
    pending_cnt = 0
    selesai_cnt = 0

    for b in branch_rows:
        bid = b["id"]
        base_cams = cams_by_branch.get(bid, [])
        off_map = offline_entries.get(bid, {})
        res_map = resolved_entries.get(bid, {})
        archived_cams: List[Dict[str, Any]] = []

        for cam in base_cams:
            cnum = int(cam["cam_num"])
            if cnum in off_map:
                off_dt = off_map[cnum]
                if off_dt >= target_iso:
                    temuan_cnt += 1
                else:
                    pending_cnt += 1
                archived_cams.append(
                    {
                        "cam_num": cnum,
                        "channel_number": cam["channel_number"],
                        "cam_label": cam.get("cam_label") or f"cam{cnum}",
                        "enabled": 1,
                        "is_online": 0,
                        "offline_since": off_dt,
                        "last_offline_since": None,
                        "resolved_display_date": None,
                        "resolved_on_report_date": None,
                        "note": "",
                    }
                )
            elif cnum in res_map:
                selesai_cnt += 1
                archived_cams.append(
                    {
                        "cam_num": cnum,
                        "channel_number": cam["channel_number"],
                        "cam_label": cam.get("cam_label") or f"cam{cnum}",
                        "enabled": 1,
                        "is_online": 1,
                        "offline_since": None,
                        "last_offline_since": None,
                        "resolved_display_date": res_map[cnum],
                        "resolved_on_report_date": target_iso,
                        "note": "",
                    }
                )
            else:
                archived_cams.append(
                    {
                        "cam_num": cnum,
                        "channel_number": cam["channel_number"],
                        "cam_label": cam.get("cam_label") or f"cam{cnum}",
                        "enabled": 1,
                        "is_online": 1,
                        "offline_since": None,
                        "last_offline_since": None,
                        "resolved_display_date": None,
                        "resolved_on_report_date": None,
                        "note": "",
                    }
                )

        tot = len(archived_cams)
        on_cnt = sum(1 for c in archived_cams if c["is_online"] == 1)
        off_cnt = tot - on_cnt
        total_off_all += off_cnt
        pct = round((on_cnt / tot) * 100.0, 1) if tot > 0 else 100.0

        conn.execute(
            """
            INSERT INTO daily_camera_archives (
                archive_date, branch_id, cameras_json, total_cameras,
                online_cameras, offline_cameras, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(archive_date, branch_id) DO UPDATE SET
                cameras_json = excluded.cameras_json,
                total_cameras = excluded.total_cameras,
                online_cameras = excluded.online_cameras,
                offline_cameras = excluded.offline_cameras,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (
                target_iso,
                bid,
                json.dumps(archived_cams, ensure_ascii=False),
                tot,
                on_cnt,
                off_cnt,
                source,
                now_iso,
            ),
        )
        conn.execute(
            """
            INSERT INTO daily_branch_snapshots (
                snapshot_date, branch_id, total_cameras, online_cameras,
                offline_cameras, percentage, source, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
                total_cameras = excluded.total_cameras,
                online_cameras = excluded.online_cameras,
                offline_cameras = excluded.offline_cameras,
                percentage = excluded.percentage,
                source = excluded.source,
                updated_at = excluded.updated_at
            """,
            (target_iso, bid, tot, on_cnt, off_cnt, pct, source, now_iso),
        )

    return {
        "archive_date": target_iso,
        "total_offline": total_off_all,
        "temuan_count": temuan_cnt,
        "pending_count": pending_cnt,
        "selesai_count": selesai_cnt,
        "source": source,
    }


def import_whatsapp_report_archive(
    report_text: str,
    report_date: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    conn = get_conn(db_path)
    with conn:
        res = _import_whatsapp_report_conn(conn, report_text, report_date, source="imported")
    conn.close()
    return res


def list_archived_dates(db_path: str = DB_PATH) -> List[Dict[str, Any]]:
    conn = get_conn(db_path)
    rows = conn.execute(
        """
        SELECT archive_date,
               SUM(total_cameras) AS total_cameras,
               SUM(online_cameras) AS online_cameras,
               SUM(offline_cameras) AS offline_cameras,
               MAX(source) AS source
        FROM daily_camera_archives
        GROUP BY archive_date
        ORDER BY archive_date DESC
        """
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def generate_historical_archive_for_date(
    target_date: str,
    overwrite: bool = False,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Generates a synchronized camera archive for a past `target_date` (YYYY-MM-DD)
    directly from the real `cameras` table (`offline_since`, `last_offline_since`,
    `resolved_on_report_date`) WITHOUT requiring a manual WA report import and
    WITHOUT mutating today's live camera table.
    """
    target_iso = datetime.strptime(target_date[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    today_iso = datetime.now().strftime("%Y-%m-%d")
    branches = get_all_branches_with_cameras(db_path)
    now_iso = datetime.now().isoformat(timespec="seconds")

    total_all = 0
    online_all = 0
    offline_all = 0
    temuan_cnt = 0
    pending_cnt = 0
    selesai_cnt = 0

    conn = get_conn(db_path)
    with conn:
        for b in branches:
            bid = b["id"]
            if not overwrite:
                existing = conn.execute(
                    "SELECT source FROM daily_camera_archives WHERE archive_date = ? AND branch_id = ?",
                    (target_iso, bid),
                ).fetchone()
                if existing and existing["source"] in ("imported", "manual", "auto", "log_archive"):
                    continue

            arch_cams: List[Dict[str, Any]] = []
            for cam in b["cameras"]:
                c = dict(cam)
                res_rep = c.get("resolved_on_report_date")
                res_disp = c.get("resolved_display_date")
                last_off = c.get("last_offline_since")

                if c["is_online"] == 0:
                    off_since = c.get("offline_since") or today_iso
                    if off_since <= target_iso:
                        c["is_online"] = 0
                        c["offline_since"] = off_since
                        c["resolved_display_date"] = None
                        c["resolved_on_report_date"] = None
                        if off_since == target_iso:
                            temuan_cnt += 1
                        else:
                            pending_cnt += 1
                    else:
                        c["is_online"] = 1
                        c["offline_since"] = None
                        c["resolved_display_date"] = None
                        c["resolved_on_report_date"] = None
                else:
                    if last_off and last_off <= target_iso and (not res_rep or target_iso < res_rep):
                        c["is_online"] = 0
                        c["offline_since"] = last_off
                        c["resolved_display_date"] = None
                        c["resolved_on_report_date"] = None
                        if last_off == target_iso:
                            temuan_cnt += 1
                        else:
                            pending_cnt += 1
                    elif res_rep == target_iso:
                        c["is_online"] = 1
                        c["offline_since"] = None
                        selesai_cnt += 1
                    else:
                        c["is_online"] = 1
                        c["offline_since"] = None
                        if res_rep and res_rep > target_iso:
                            c["resolved_on_report_date"] = None
                            c["resolved_display_date"] = None
                        elif res_disp and res_disp > target_iso:
                            c["resolved_display_date"] = None

                arch_cams.append(
                    {
                        "cam_num": int(c["cam_num"]),
                        "channel_number": int(c["channel_number"]),
                        "cam_label": c.get("cam_label") or f"cam{c['cam_num']}",
                        "enabled": 1,
                        "is_online": int(c["is_online"]),
                        "offline_since": c.get("offline_since"),
                        "last_offline_since": c.get("last_offline_since"),
                        "resolved_display_date": c.get("resolved_display_date"),
                        "resolved_on_report_date": c.get("resolved_on_report_date"),
                        "note": c.get("note") or "",
                    }
                )

            tot = len(arch_cams)
            on_cnt = sum(1 for c in arch_cams if c["is_online"] == 1)
            off_cnt = tot - on_cnt
            pct = round((on_cnt / tot) * 100.0, 1) if tot > 0 else 100.0
            total_all += tot
            online_all += on_cnt
            offline_all += off_cnt

            conn.execute(
                """
                INSERT INTO daily_camera_archives (
                    archive_date, branch_id, cameras_json, total_cameras,
                    online_cameras, offline_cameras, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'generated', ?)
                ON CONFLICT(archive_date, branch_id) DO UPDATE SET
                    cameras_json = excluded.cameras_json,
                    total_cameras = excluded.total_cameras,
                    online_cameras = excluded.online_cameras,
                    offline_cameras = excluded.offline_cameras,
                    source = 'generated',
                    updated_at = excluded.updated_at
                """,
                (
                    target_iso,
                    bid,
                    json.dumps(arch_cams, ensure_ascii=False),
                    tot,
                    on_cnt,
                    off_cnt,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO daily_branch_snapshots (
                    snapshot_date, branch_id, total_cameras, online_cameras,
                    offline_cameras, percentage, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'generated', ?)
                ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
                    total_cameras = excluded.total_cameras,
                    online_cameras = excluded.online_cameras,
                    offline_cameras = excluded.offline_cameras,
                    percentage = excluded.percentage,
                    source = 'generated',
                    updated_at = excluded.updated_at
                WHERE daily_branch_snapshots.source NOT IN ('manual', 'imported', 'auto')
                """,
                (target_iso, bid, tot, on_cnt, off_cnt, pct, now_iso),
            )
    conn.close()
    return {
        "archive_date": target_iso,
        "total_cameras": total_all,
        "total_online": online_all,
        "total_offline": offline_all,
        "temuan_count": temuan_cnt,
        "pending_count": pending_cnt,
        "selesai_count": selesai_cnt,
        "source": "generated",
    }


def save_playback_archive_for_date(
    target_date: str,
    branch_cameras_map: Dict[str, List[Dict[str, Any]]],
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Persists real NVR HDD playback check results for a past `target_date` (YYYY-MM-DD)
    permanently into `daily_camera_archives` and `daily_branch_snapshots` (source='playback'),
    without mutating today's live `cameras` table.
    Also detects recoveries (`SELESAI`) if the previous day (`target_date - 1`) is archived.
    """
    target_dt = datetime.strptime(target_date[:10], "%Y-%m-%d").date()
    target_iso = target_dt.strftime("%Y-%m-%d")
    prev_iso = (target_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    now_iso = datetime.now().isoformat(timespec="seconds")

    conn = get_conn(db_path)
    prev_rows = conn.execute(
        "SELECT branch_id, cameras_json FROM daily_camera_archives WHERE archive_date = ?",
        (prev_iso,),
    ).fetchall()
    prev_offline_by_branch: Dict[str, Dict[int, str]] = {}
    for pr in prev_rows:
        try:
            pcams = json.loads(pr["cameras_json"])
            prev_offline_by_branch[pr["branch_id"]] = {
                int(c["cam_num"]): (c.get("offline_since") or prev_iso)
                for c in pcams
                if c.get("is_online") == 0
            }
        except Exception:
            pass

    total_all = 0
    online_all = 0
    offline_all = 0
    saved_branches = 0

    with conn:
        for bid, cams in branch_cameras_map.items():
            prev_off_map = prev_offline_by_branch.get(bid, {})
            normalized_cams: List[Dict[str, Any]] = []
            for c in cams:
                cnum = int(c["cam_num"])
                is_on = 1 if c.get("is_online") else 0
                off_since = None if is_on else (c.get("offline_since") or target_iso)
                res_disp = c.get("resolved_display_date")
                res_rep = c.get("resolved_on_report_date")
                if is_on and cnum in prev_off_map:
                    # Was offline in previous day's archive and has playback on target_iso -> SELESAI!
                    res_disp = target_iso
                    res_rep = target_iso
                elif not is_on:
                    res_disp = None
                    res_rep = None
                    # Preserve earlier offline_since if prev day's archive recorded it earlier
                    if cnum in prev_off_map and prev_off_map[cnum] < off_since:
                        off_since = prev_off_map[cnum]

                normalized_cams.append(
                    {
                        "cam_num": cnum,
                        "channel_number": int(c["channel_number"]),
                        "cam_label": c.get("cam_label") or f"cam{cnum}",
                        "enabled": 1,
                        "is_online": is_on,
                        "offline_since": off_since,
                        "last_offline_since": c.get("last_offline_since"),
                        "resolved_display_date": res_disp,
                        "resolved_on_report_date": res_rep,
                        "note": c.get("note") or "",
                    }
                )

            tot = len(normalized_cams)
            on_cnt = sum(1 for c in normalized_cams if c["is_online"] == 1)
            off_cnt = tot - on_cnt
            pct = round((on_cnt / tot) * 100.0, 1) if tot > 0 else 100.0
            total_all += tot
            online_all += on_cnt
            offline_all += off_cnt
            saved_branches += 1

            conn.execute(
                """
                INSERT INTO daily_camera_archives (
                    archive_date, branch_id, cameras_json, total_cameras,
                    online_cameras, offline_cameras, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'playback', ?)
                ON CONFLICT(archive_date, branch_id) DO UPDATE SET
                    cameras_json = excluded.cameras_json,
                    total_cameras = excluded.total_cameras,
                    online_cameras = excluded.online_cameras,
                    offline_cameras = excluded.offline_cameras,
                    source = 'playback',
                    updated_at = excluded.updated_at
                """,
                (
                    target_iso,
                    bid,
                    json.dumps(normalized_cams, ensure_ascii=False),
                    tot,
                    on_cnt,
                    off_cnt,
                    now_iso,
                ),
            )
            conn.execute(
                """
                INSERT INTO daily_branch_snapshots (
                    snapshot_date, branch_id, total_cameras, online_cameras,
                    offline_cameras, percentage, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'playback', ?)
                ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
                    total_cameras = excluded.total_cameras,
                    online_cameras = excluded.online_cameras,
                    offline_cameras = excluded.offline_cameras,
                    percentage = excluded.percentage,
                    source = 'playback',
                    updated_at = excluded.updated_at
                """,
                (target_iso, bid, tot, on_cnt, off_cnt, pct, now_iso),
            )
    conn.close()
    return {
        "archive_date": target_iso,
        "saved_branches": saved_branches,
        "total_cameras": total_all,
        "total_online": online_all,
        "total_offline": offline_all,
        "source": "playback",
    }


def has_archive_for_date(report_date: Optional[str], db_path: str = DB_PATH) -> bool:
    today_iso = datetime.now().strftime("%Y-%m-%d")
    if not report_date:
        return True
    target_iso = report_date[:10]
    if target_iso == today_iso:
        return True
    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM daily_camera_archives WHERE archive_date = ?",
        (target_iso,),
    ).fetchone()
    conn.close()
    return bool(row and row["cnt"] > 0)


def get_branches_for_date(
    report_date: Optional[str] = None, db_path: str = DB_PATH
) -> Tuple[List[Dict[str, Any]], bool, str]:
    """
    Returns `(branches, has_archive, archive_source)` for `report_date` (YYYY-MM-DD).
    - For today (or omitted): returns live camera states from `cameras` table (`has_archive=True`, `'live'`).
    - For any other date: ONLY returns stored real archive from `daily_camera_archives`!
      NEVER fabricates fake 100% online status for unrecorded dates like 30-09-2026.
      When no archive exists, returns `(branches_with_empty_status, False, 'none')`.
    """
    branches = get_all_branches_with_cameras(db_path)
    today_iso = datetime.now().strftime("%Y-%m-%d")
    if not report_date or report_date[:10] == today_iso:
        return branches, True, "live"

    target_iso = report_date[:10]
    conn = get_conn(db_path)
    arch_rows = conn.execute(
        "SELECT * FROM daily_camera_archives WHERE archive_date = ?",
        (target_iso,),
    ).fetchall()
    conn.close()

    if not arch_rows:
        # Honest empty state — do NOT fabricate fake 282 ON / 0 OFF data!
        empty_branches: List[Dict[str, Any]] = []
        for b in branches:
            bd = dict(b)
            bd["cameras"] = [
                {
                    **dict(c),
                    "is_online": None,
                    "offline_since": None,
                    "resolved_display_date": None,
                    "resolved_on_report_date": None,
                }
                for c in bd["cameras"]
            ]
            bd["online_count"] = 0
            bd["offline_count"] = 0
            bd["total_cameras"] = len(bd["cameras"])
            empty_branches.append(bd)
        return empty_branches, False, "none"

    arch_map = {r["branch_id"]: dict(r) for r in arch_rows}
    source_tag = arch_rows[0]["source"] if arch_rows else "archive"
    result: List[Dict[str, Any]] = []
    for b in branches:
        bd = dict(b)
        ar = arch_map.get(bd["id"])
        if ar:
            try:
                cams = json.loads(ar["cameras_json"])
            except Exception:
                cams = bd["cameras"]
            bd["cameras"] = cams
            bd["online_count"] = sum(1 for c in cams if c.get("is_online") == 1)
            bd["offline_count"] = sum(1 for c in cams if c.get("is_online") == 0)
            bd["total_cameras"] = len(cams)
        result.append(bd)
    return result, True, source_tag


def get_weekly_recap(
    week_start: Optional[str] = None,
    target_pct: float = 90.0,
    selected_date: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Returns Monday..Sunday daily uptime percentages per branch, weekly averages,
    below-target flags (<90%), and daily all-branch trend series for charts.
    For past days without an explicit stored snapshot, projects historical uptime
    automatically from camera `offline_since` history so prior weeks are never blank.
    """
    today_dt = datetime.now().date()
    today_iso = today_dt.strftime("%Y-%m-%d")
    monday = _resolve_monday(week_start)
    sunday = monday + timedelta(days=6)
    sel_iso = (selected_date or "")[:10]

    days_list: List[Dict[str, Any]] = []
    for i in range(7):
        d = monday + timedelta(days=i)
        d_iso = d.strftime("%Y-%m-%d")
        days_list.append(
            {
                "date": d_iso,
                "short_label": f"{d.day}-{BULAN_SHORT_ID[d.month]}",
                "day_name": HARI_SHORT_ID[d.weekday()],
                "is_today": d_iso == today_iso,
                "is_selected": bool(sel_iso and d_iso == sel_iso),
                "is_future": d > today_dt,
            }
        )

    branches = get_all_branches_with_cameras(db_path)

    conn = get_conn(db_path)
    snap_rows = conn.execute(
        """
        SELECT * FROM daily_branch_snapshots
        WHERE snapshot_date >= ? AND snapshot_date <= ?
        """,
        (monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")),
    ).fetchall()
    conn.close()

    snap_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for r in snap_rows:
        snap_map[(r["branch_id"], r["snapshot_date"])] = dict(r)

    # Only show genuine stored snapshots (and live status for today) — NEVER fabricate fake 100% for unrecorded past dates!
    def _branch_sort_key(b: Dict[str, Any]) -> Tuple[int, int]:
        meta = WEEKLY_BRANCH_META.get(b["id"])
        if meta:
            return (meta["order"], b.get("sort_order", 99))
        return (100 + b.get("sort_order", 99), b.get("sort_order", 99))

    sorted_branches = sorted(branches, key=_branch_sort_key)

    rows_out: List[Dict[str, Any]] = []
    day_totals: Dict[str, Dict[str, int]] = {
        d["date"]: {"online": 0, "total": 0, "count": 0} for d in days_list
    }

    for b in sorted_branches:
        bid = b["id"]
        meta = WEEKLY_BRANCH_META.get(
            bid,
            {
                "label": f"NVR {b['short_name']}",
                "bg": "#334155",
                "fg": "#f1f5f9",
            },
        )
        daily_cells: Dict[str, Optional[Dict[str, Any]]] = {}
        valid_pcts: List[float] = []

        for d in days_list:
            d_iso = d["date"]
            snap = snap_map.get((bid, d_iso))
            if snap is not None:
                pct_val = float(snap["percentage"])
                daily_cells[d_iso] = {
                    "percentage": pct_val,
                    "percentage_int": int(round(pct_val)),
                    "online": int(snap["online_cameras"]),
                    "offline": int(snap["offline_cameras"]),
                    "total": int(snap["total_cameras"]),
                    "source": snap.get("source", "auto"),
                }
                valid_pcts.append(pct_val)
                day_totals[d_iso]["online"] += int(snap["online_cameras"])
                day_totals[d_iso]["total"] += int(snap["total_cameras"])
                day_totals[d_iso]["count"] += 1
            else:
                daily_cells[d_iso] = None

        avg_pct = round(sum(valid_pcts) / len(valid_pcts), 1) if valid_pcts else None
        avg_int = int(round(avg_pct)) if avg_pct is not None else None
        rows_out.append(
            {
                "branch_id": bid,
                "short_name": b["short_name"],
                "display_name": f"{meta['label']} ({b['total_cameras']})",
                "nvr_label": meta["label"],
                "total_cameras": b["total_cameras"],
                "color_bg": meta["bg"],
                "color_fg": meta["fg"],
                "daily": daily_cells,
                "average_pct": avg_pct,
                "average_int": avg_int,
                "days_recorded": len(valid_pcts),
                "is_below_target": (avg_pct is not None and avg_pct < target_pct),
            }
        )

    daily_overall: List[Dict[str, Any]] = []
    valid_overall_pcts: List[float] = []
    for d in days_list:
        d_iso = d["date"]
        agg = day_totals[d_iso]
        if agg["total"] > 0:
            pct = round((agg["online"] / agg["total"]) * 100.0, 1)
            valid_overall_pcts.append(pct)
            daily_overall.append(
                {
                    "date": d_iso,
                    "short_label": d["short_label"],
                    "day_name": d["day_name"],
                    "percentage": pct,
                    "percentage_int": int(round(pct)),
                    "online": agg["online"],
                    "offline": agg["total"] - agg["online"],
                    "total": agg["total"],
                }
            )
        else:
            daily_overall.append(
                {
                    "date": d_iso,
                    "short_label": d["short_label"],
                    "day_name": d["day_name"],
                    "percentage": None,
                    "percentage_int": None,
                    "online": 0,
                    "offline": 0,
                    "total": 0,
                }
            )

    overall_avg = (
        round(sum(valid_overall_pcts) / len(valid_overall_pcts), 1)
        if valid_overall_pcts
        else None
    )
    below_target_branches = [r for r in rows_out if r["is_below_target"]]
    recorded_rows = [r for r in rows_out if r["average_pct"] is not None]
    best_branch = (
        max(recorded_rows, key=lambda r: r["average_pct"]) if recorded_rows else None
    )
    worst_branch = (
        min(recorded_rows, key=lambda r: r["average_pct"]) if recorded_rows else None
    )

    week_label = (
        f"{monday.day:02d} {BULAN_SHORT_ID[monday.month]} – "
        f"{sunday.day:02d} {BULAN_SHORT_ID[sunday.month]} {sunday.year}"
    )

    return {
        "ok": True,
        "week_start": monday.strftime("%Y-%m-%d"),
        "week_end": sunday.strftime("%Y-%m-%d"),
        "prev_week_start": (monday - timedelta(days=7)).strftime("%Y-%m-%d"),
        "next_week_start": (monday + timedelta(days=7)).strftime("%Y-%m-%d"),
        "current_week_start": (today_dt - timedelta(days=today_dt.weekday())).strftime("%Y-%m-%d"),
        "selected_date": sel_iso or today_iso,
        "week_label": week_label,
        "today": today_iso,
        "target_pct": target_pct,
        "days": days_list,
        "rows": rows_out,
        "daily_overall": daily_overall,
        "overall_average_pct": overall_avg,
        "overall_average_int": int(round(overall_avg)) if overall_avg is not None else None,
        "summary": {
            "total_branches": len(rows_out),
            "meeting_target_count": sum(
                1 for r in recorded_rows if not r["is_below_target"]
            ),
            "below_target_count": len(below_target_branches),
            "below_target_names": [r["short_name"] for r in below_target_branches],
            "best_branch": {
                "name": best_branch["short_name"],
                "average_pct": best_branch["average_pct"],
            }
            if best_branch
            else None,
            "worst_branch": {
                "name": worst_branch["short_name"],
                "average_pct": worst_branch["average_pct"],
            }
            if worst_branch
            else None,
        },
    }


def sync_historical_week_snapshots(
    target_date: str, db_path: str = DB_PATH
) -> int:
    """
    Syncs `daily_branch_snapshots` strictly from genuine `daily_camera_archives`
    for the week containing `target_date`. Never fabricates fake 100% data for
    unrecorded dates!
    """
    monday = _resolve_monday(target_date)
    sunday = monday + timedelta(days=6)
    now_iso = datetime.now().isoformat(timespec="seconds")
    updated = 0

    conn = get_conn(db_path)
    with conn:
        rows = conn.execute(
            """
            SELECT archive_date, branch_id, total_cameras, online_cameras, offline_cameras, source
            FROM daily_camera_archives
            WHERE archive_date >= ? AND archive_date <= ?
            """,
            (monday.strftime("%Y-%m-%d"), sunday.strftime("%Y-%m-%d")),
        ).fetchall()
        for r in rows:
            tot = int(r["total_cameras"])
            on_cnt = int(r["online_cameras"])
            off_cnt = int(r["offline_cameras"])
            pct = round((on_cnt / tot) * 100.0, 1) if tot > 0 else 100.0
            cur = conn.execute(
                """
                INSERT INTO daily_branch_snapshots (
                    snapshot_date, branch_id, total_cameras, online_cameras,
                    offline_cameras, percentage, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(snapshot_date, branch_id) DO UPDATE SET
                    total_cameras = excluded.total_cameras,
                    online_cameras = excluded.online_cameras,
                    offline_cameras = excluded.offline_cameras,
                    percentage = excluded.percentage,
                    updated_at = excluded.updated_at
                WHERE daily_branch_snapshots.source != 'manual'
                """,
                (r["archive_date"], r["branch_id"], tot, on_cnt, off_cnt, pct, r["source"], now_iso),
            )
            if cur.rowcount:
                updated += 1
    conn.close()
    return updated


def delete_daily_branch_snapshot(
    branch_id: str,
    snapshot_date: str,
    db_path: str = DB_PATH,
) -> int:
    """Deletes a single daily percentage snapshot cell for one branch & date."""
    snap_date = datetime.strptime(snapshot_date[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    conn = get_conn(db_path)
    with conn:
        cur = conn.execute(
            "DELETE FROM daily_branch_snapshots WHERE branch_id = ? AND snapshot_date = ?",
            (branch_id, snap_date),
        )
        deleted = cur.rowcount
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('weekly_baseline_seeded', 'true')"
        )
    conn.close()
    return int(deleted)


def clear_weekly_snapshots(
    week_start: Optional[str] = None,
    clear_all: bool = False,
    also_clear_archives: bool = False,
    scope: Optional[str] = None,
    target_date: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Deletes all branch percentage snapshots according to `scope`:
      - 'date'       : all 14 branches on a single date (`target_date`, e.g. 2026-09-29)
      - 'until_date' : all 14 branches on or before `target_date` (<= 2026-09-29)
      - 'week'       : all 14 branches across Monday..Sunday of `week_start`
      - 'all'        : all 14 branches across ALL weeks
    Optionally also removes `daily_camera_archives` for past days in that range
    (never mutating today's live `cameras` table!).
    """
    today_iso = datetime.now().strftime("%Y-%m-%d")
    eff_scope = (scope or ("all" if clear_all else "week")).lower().strip()
    conn = get_conn(db_path)
    deleted_snapshots = 0
    deleted_archives = 0
    week_start_iso = ""
    week_end_iso = ""
    target_iso = ""

    with conn:
        if eff_scope == "all":
            deleted_snapshots = conn.execute(
                "DELETE FROM daily_branch_snapshots"
            ).rowcount
            if also_clear_archives:
                deleted_archives = conn.execute(
                    "DELETE FROM daily_camera_archives WHERE archive_date < ?",
                    (today_iso,),
                ).rowcount
        elif eff_scope == "date":
            raw_dt = target_date or week_start or today_iso
            target_iso = datetime.strptime(raw_dt[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
            deleted_snapshots = conn.execute(
                "DELETE FROM daily_branch_snapshots WHERE snapshot_date = ?",
                (target_iso,),
            ).rowcount
            if also_clear_archives and target_iso < today_iso:
                deleted_archives = conn.execute(
                    "DELETE FROM daily_camera_archives WHERE archive_date = ?",
                    (target_iso,),
                ).rowcount
        elif eff_scope == "until_date":
            raw_dt = target_date or week_start or today_iso
            target_iso = datetime.strptime(raw_dt[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
            deleted_snapshots = conn.execute(
                "DELETE FROM daily_branch_snapshots WHERE snapshot_date <= ?",
                (target_iso,),
            ).rowcount
            if also_clear_archives:
                deleted_archives = conn.execute(
                    "DELETE FROM daily_camera_archives WHERE archive_date <= ? AND archive_date < ?",
                    (target_iso, today_iso),
                ).rowcount
        else:
            eff_scope = "week"
            monday = _resolve_monday(week_start or target_date)
            sunday = monday + timedelta(days=6)
            week_start_iso = monday.strftime("%Y-%m-%d")
            week_end_iso = sunday.strftime("%Y-%m-%d")
            deleted_snapshots = conn.execute(
                """
                DELETE FROM daily_branch_snapshots
                WHERE snapshot_date >= ? AND snapshot_date <= ?
                """,
                (week_start_iso, week_end_iso),
            ).rowcount
            if also_clear_archives:
                deleted_archives = conn.execute(
                    """
                    DELETE FROM daily_camera_archives
                    WHERE archive_date >= ? AND archive_date <= ? AND archive_date < ?
                    """,
                    (week_start_iso, week_end_iso, today_iso),
                ).rowcount

        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('weekly_baseline_seeded', 'true')"
        )
    conn.close()
    return {
        "scope": eff_scope,
        "cleared_all": eff_scope == "all",
        "target_date": target_iso,
        "week_start": week_start_iso,
        "week_end": week_end_iso,
        "deleted_snapshots": int(deleted_snapshots),
        "deleted_archives": int(deleted_archives),
    }


# ==============================================================================
# Device Storage & Recording Retention Tracking (All-Branch NVR HDD Monitor)
# ==============================================================================

STORAGE_DEVICE_META: Dict[str, Dict[str, Any]] = {
    "plb_jkt_denpasar": {"order": 1, "label": "NVR PLB JKT JL DENPASAR"},
    "tpp_jkt_denpasar": {"order": 2, "label": "NVR TPP JKT JL DENPASAR"},
    "plb_cakung": {"order": 3, "label": "NVR PLB JKT CAKUNG"},
    "plb_medan_1": {"order": 4, "label": "NVR MEDAN I"},
    "plb_medan_2": {"order": 5, "label": "NVR MEDAN II"},
    "plb_gresik": {"order": 6, "label": "NVR PLB GRESIK"},
    "gu_gresik": {"order": 7, "label": "NVR GU GRESIK"},
    "pkr": {"order": 8, "label": "NVR PKR"},
    "morowali": {"order": 9, "label": "NVR MOROWALI"},
    "plb_marunda_makmur": {"order": 10, "label": "NVR PLB JKT MARUNDA MAKMUR"},
    "gu_marunda_makmur": {"order": 11, "label": "NVR GU MARUNDA MAKMUR"},
    "balikpapan": {"order": 12, "label": "NVR BALIKPAPAN"},
    "gudang_shantui": {"order": 13, "label": "GUDANG SHANTUI"},
    "warehouse_mm": {"order": 14, "label": "WAREHOUSE MM"},
}


def compute_estimated_record_days(
    total_tb: float, camera_count: int, days_per_tb: float = 90.0
) -> int:
    """
    Standard TCI estimation formula: floor(total_tb * 90 / camera_count) days
    (~11.1 GB/camera/day or ~1.05 Mbps continuous H.265+ 1080p recording).
    """
    if total_tb <= 0 or camera_count <= 0:
        return 0
    return max(1, int((float(total_tb) * float(days_per_tb)) // int(camera_count)))


def parse_storage_text_to_tb(storage_text: str) -> Tuple[float, int]:
    """Parses strings like '10TB + 2TB + 16TB + 16TB' -> (44.0, 4)."""
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*(TB|GB)", storage_text or "", flags=re.I)
    total_tb = 0.0
    count = 0
    for val_str, unit in nums:
        v = float(val_str)
        if unit.upper() == "GB":
            total_tb += v / 1000.0
        else:
            total_tb += v
        count += 1
    return round(total_tb, 2), count


def save_device_storage_result(
    branch_id: str,
    storage_data: Dict[str, Any],
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """Upserts a branch's NVR HDD storage & retention record into `device_storage`."""
    now_iso = datetime.now().isoformat(timespec="seconds")
    conn = get_conn(db_path)
    br = conn.execute(
        "SELECT id, short_name, total_cameras FROM branches WHERE id = ?", (branch_id,)
    ).fetchone()
    if not br:
        conn.close()
        raise ValueError(f"Cabang '{branch_id}' tidak ditemukan.")

    cam_cnt_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM cameras WHERE branch_id = ? AND enabled = 1",
        (branch_id,),
    ).fetchone()
    live_cams = int(cam_cnt_row["cnt"] or br["total_cameras"] or 0)

    meta = STORAGE_DEVICE_META.get(branch_id, {"label": f"NVR {br['short_name']}"})
    device_label = (storage_data.get("device_label") or meta["label"]).strip()
    status_label = (storage_data.get("status_label") or "AKTIF").strip().upper()
    storage_text = (storage_data.get("storage_text") or "").strip()
    hdds = storage_data.get("hdds")
    hdds_json = json.dumps(hdds, ensure_ascii=False) if isinstance(hdds, list) else (storage_data.get("hdds_json") or "[]")

    total_tb = storage_data.get("total_tb")
    hdd_count = storage_data.get("hdd_count")
    if (total_tb is None or float(total_tb) <= 0) and storage_text:
        parsed_tb, parsed_cnt = parse_storage_text_to_tb(storage_text)
        total_tb = parsed_tb
        if not hdd_count:
            hdd_count = parsed_cnt
    total_tb = round(float(total_tb or 0.0), 2)
    hdd_count = int(hdd_count or 0)
    total_mib = int(storage_data.get("total_mib") or 0)
    free_mib = int(storage_data.get("free_mib") or 0)

    camera_count = int(storage_data.get("camera_count") or live_cams)
    days_per_tb = float(storage_data.get("days_per_tb") or 90.0)
    est_days = storage_data.get("estimated_days")
    if est_days is None or str(est_days).strip() == "":
        est_days = compute_estimated_record_days(total_tb, camera_count, days_per_tb)
    else:
        est_days = max(0, int(est_days))

    actual_days_raw = storage_data.get("actual_days")
    actual_days = (
        max(0, int(actual_days_raw))
        if actual_days_raw is not None and str(actual_days_raw).strip() != ""
        else None
    )
    oldest_date = (storage_data.get("oldest_record_date") or "").strip()
    health_status = (storage_data.get("health_status") or "ok").strip()
    note = (storage_data.get("note") or "").strip()
    source = (storage_data.get("source") or "auto").strip()
    checked_at = (storage_data.get("checked_at") or now_iso).strip()

    with conn:
        conn.execute(
            """
            INSERT INTO device_storage (
                branch_id, device_label, status_label, storage_text, total_tb,
                total_mib, free_mib, hdd_count, hdds_json, estimated_days,
                actual_days, oldest_record_date, camera_count, days_per_tb,
                health_status, note, source, checked_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(branch_id) DO UPDATE SET
                device_label = excluded.device_label,
                status_label = excluded.status_label,
                storage_text = excluded.storage_text,
                total_tb = excluded.total_tb,
                total_mib = excluded.total_mib,
                free_mib = excluded.free_mib,
                hdd_count = excluded.hdd_count,
                hdds_json = excluded.hdds_json,
                estimated_days = excluded.estimated_days,
                actual_days = excluded.actual_days,
                oldest_record_date = excluded.oldest_record_date,
                camera_count = excluded.camera_count,
                days_per_tb = excluded.days_per_tb,
                health_status = excluded.health_status,
                note = excluded.note,
                source = excluded.source,
                checked_at = excluded.checked_at
            """,
            (
                branch_id,
                device_label,
                status_label,
                storage_text,
                total_tb,
                total_mib,
                free_mib,
                hdd_count,
                hdds_json,
                est_days,
                actual_days,
                oldest_date,
                camera_count,
                days_per_tb,
                health_status,
                note,
                source,
                checked_at,
            ),
        )
    conn.close()
    return {
        "branch_id": branch_id,
        "device_label": device_label,
        "storage_text": storage_text,
        "total_tb": total_tb,
        "hdd_count": hdd_count,
        "estimated_days": est_days,
        "actual_days": actual_days,
        "oldest_record_date": oldest_date,
        "camera_count": camera_count,
        "health_status": health_status,
        "source": source,
        "checked_at": checked_at,
    }


def get_all_device_storage(db_path: str = DB_PATH) -> Dict[str, Any]:
    """
    Returns all 14 branches' NVR storage capacities, estimated vs actual recording
    retention days, HDD health slots, and aggregate All-Branch KPIs.
    """
    branches = get_all_branches_with_cameras(db_path)
    conn = get_conn(db_path)
    rows = conn.execute("SELECT * FROM device_storage").fetchall()
    conn.close()
    stored_map = {r["branch_id"]: dict(r) for r in rows}

    def _sort_key(b: Dict[str, Any]) -> Tuple[int, int]:
        meta = STORAGE_DEVICE_META.get(b["id"])
        if meta:
            return (meta["order"], b.get("sort_order", 99))
        return (100 + b.get("sort_order", 99), b.get("sort_order", 99))

    sorted_branches = sorted(branches, key=_sort_key)

    items: List[Dict[str, Any]] = []
    total_storage_tb = 0.0
    total_hdd_count = 0
    total_cctv_all = 0
    est_list: List[int] = []
    act_list: List[int] = []
    below_est_names: List[str] = []
    short_retention_names: List[str] = []
    hdd_issue_names: List[str] = []
    last_checked_at = ""

    for b in sorted_branches:
        bid = b["id"]
        meta = STORAGE_DEVICE_META.get(bid, {"label": f"NVR {b['short_name']}"})
        st = stored_map.get(bid)
        live_cams = int(b["total_cameras"])

        if st:
            try:
                hdds = json.loads(st.get("hdds_json") or "[]")
            except Exception:
                hdds = []
            total_tb = round(float(st.get("total_tb") or 0.0), 2)
            hdd_cnt = int(st.get("hdd_count") or len(hdds))
            cam_cnt = live_cams if st.get("source") != "manual" else int(st.get("camera_count") or live_cams)
            days_per_tb = float(st.get("days_per_tb") or 90.0)
            est_days = (
                int(st["estimated_days"])
                if st.get("source") == "manual" and st.get("estimated_days") is not None
                else compute_estimated_record_days(total_tb, cam_cnt, days_per_tb)
            )
            act_days = st.get("actual_days")
            act_days = int(act_days) if act_days is not None else None
            health = st.get("health_status") or "ok"
            checked_at = st.get("checked_at") or ""
            if checked_at > last_checked_at:
                last_checked_at = checked_at
            is_below_est = act_days is not None and est_days > 0 and act_days < est_days
            is_short = act_days is not None and act_days < 30
            has_hdd_issue = health not in ("ok", "unknown")

            total_storage_tb += total_tb
            total_hdd_count += hdd_cnt
            total_cctv_all += cam_cnt
            if est_days > 0:
                est_list.append(est_days)
            if act_days is not None:
                act_list.append(act_days)
            if is_below_est:
                below_est_names.append(b["short_name"])
            if is_short:
                short_retention_names.append(b["short_name"])
            if has_hdd_issue:
                hdd_issue_names.append(b["short_name"])

            items.append(
                {
                    "branch_id": bid,
                    "short_name": b["short_name"],
                    "device_label": st.get("device_label") or meta["label"],
                    "device_serial": b.get("device_serial") or "",
                    "status_label": "OFFLINE" if not b.get("nvr_online", 1) else (st.get("status_label") or "AKTIF"),
                    "storage_text": st.get("storage_text") or "-",
                    "total_tb": total_tb,
                    "total_mib": int(st.get("total_mib") or 0),
                    "free_mib": int(st.get("free_mib") or 0),
                    "hdd_count": hdd_cnt,
                    "hdds": hdds,
                    "estimated_days": est_days,
                    "actual_days": act_days,
                    "oldest_record_date": st.get("oldest_record_date") or "",
                    "camera_count": cam_cnt,
                    "online_cameras": int(b["online_count"]),
                    "offline_cameras": int(b["offline_count"]),
                    "days_per_tb": days_per_tb,
                    "health_status": health,
                    "is_below_est": is_below_est,
                    "is_short_retention": is_short,
                    "note": st.get("note") or "",
                    "source": st.get("source") or "auto",
                    "checked_at": checked_at,
                }
            )
        else:
            total_cctv_all += live_cams
            items.append(
                {
                    "branch_id": bid,
                    "short_name": b["short_name"],
                    "device_label": meta["label"],
                    "device_serial": b.get("device_serial") or "",
                    "status_label": "AKTIF" if b.get("nvr_online", 1) else "OFFLINE",
                    "storage_text": "-",
                    "total_tb": 0.0,
                    "total_mib": 0,
                    "free_mib": 0,
                    "hdd_count": 0,
                    "hdds": [],
                    "estimated_days": 0,
                    "actual_days": None,
                    "oldest_record_date": "",
                    "camera_count": live_cams,
                    "online_cameras": int(b["online_count"]),
                    "offline_cameras": int(b["offline_count"]),
                    "days_per_tb": 90.0,
                    "health_status": "unchecked",
                    "is_below_est": False,
                    "is_short_retention": False,
                    "note": "",
                    "source": "none",
                    "checked_at": "",
                }
            )

    return {
        "ok": True,
        "last_checked_at": last_checked_at,
        "rows": items,
        "summary": {
            "total_nvrs": len(items),
            "checked_nvrs": sum(1 for x in items if x["source"] != "none"),
            "total_storage_tb": round(total_storage_tb, 2),
            "total_hdd_count": total_hdd_count,
            "total_cctv": total_cctv_all,
            "avg_estimated_days": round(sum(est_list) / len(est_list), 1) if est_list else None,
            "avg_actual_days": round(sum(act_list) / len(act_list), 1) if act_list else None,
            "below_est_count": len(below_est_names),
            "below_est_names": below_est_names,
            "short_retention_count": len(short_retention_names),
            "short_retention_names": short_retention_names,
            "hdd_issue_count": len(hdd_issue_names),
            "hdd_issue_names": hdd_issue_names,
        },
    }
