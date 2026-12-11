"""
Exact TCI Daily Defect List CCTV Formatter.
Generates 100% accurate WhatsApp report matching TCI's standard daily format:
  - Header (Selamat Pagi + Hari, DD Bulan YYYY)
  - TEMUAN : (cameras newly offline on report_date)
  - CCTV PENDING : (cameras offline prior to report_date, preserving original date)
  - SELESAI : (cameras that recovered for report_date)
  - RECAP : (grouped by branch region with 100% accurate ON / OFF counts)
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from database import DB_PATH, get_branches_for_date, get_settings

HARI_ID = [
    "Senin",
    "Selasa",
    "Rabu",
    "Kamis",
    "Jumat",
    "Sabtu",
    "Minggu",
]

BULAN_ID = [
    "",
    "Januari",
    "Februari",
    "Maret",
    "April",
    "Mei",
    "Juni",
    "Juli",
    "Agustus",
    "September",
    "Oktober",
    "November",
    "Desember",
]


def format_indo_long_date(dt: date) -> str:
    hari = HARI_ID[dt.weekday()]
    bulan = BULAN_ID[dt.month]
    return f"{hari}, {dt.day:02d} {bulan} {dt.year}"


def format_ddmmyyyy(iso_date: Optional[str]) -> str:
    if not iso_date:
        return ""
    try:
        dt = datetime.strptime(iso_date[:10], "%Y-%m-%d").date()
        return dt.strftime("%d-%m-%Y")
    except Exception:
        return iso_date


def build_daily_report(
    report_date: Optional[str] = None, db_path: str = DB_PATH
) -> Dict[str, Any]:
    """
    Computes categorized lists (TEMUAN, PENDING, SELESAI, RECAP) and generates
    the exact WhatsApp report text for `report_date` (YYYY-MM-DD, defaults to today).
    """
    today_dt = (
        datetime.strptime(report_date, "%Y-%m-%d").date()
        if report_date
        else datetime.now().date()
    )
    today_iso = today_dt.strftime("%Y-%m-%d")

    settings = get_settings(db_path)
    branches, has_archive, archive_source = get_branches_for_date(today_iso, db_path)

    if not has_archive:
        total_cfg_cams = sum(b.get("total_cameras", 0) for b in branches)
        disp_date = format_ddmmyyyy(today_iso)
        notice_text = (
            f"[BELUM DIGENERATE UNTUK TANGGAL {disp_date}]\n"
            f"{format_indo_long_date(today_dt)}\n\n"
            f"Klik tombol biru 'Cek Semua Cabang ({disp_date})' di kanan atas untuk langsung\n"
            f"men-generate Preview Defect List (Format WA TCI), status 14 cabang, serta\n"
            f"Recap & Grafik Mingguan secara otomatis tanpa perlu impor WA lama.\n\n"
            f"(Opsional: Anda juga tetap bisa mengklik 'Impor WA' jika ingin menempel teks WA lama.)"
        )
        return {
            "report_date": today_iso,
            "formatted_date": format_indo_long_date(today_dt),
            "has_archive": False,
            "archive_source": archive_source,
            "report_text": notice_text,
            "summary": {
                "has_archive": False,
                "total_branches": len(branches),
                "total_cameras": total_cfg_cams,
                "total_online": 0,
                "total_offline": 0,
                "temuan_count": 0,
                "pending_count": 0,
                "selesai_count": 0,
                "nvr_offline_branches": [],
            },
            "temuan": [],
            "pending": [],
            "selesai": [],
        }

    # Sort branches for Defect sections (TEMUAN / PENDING / SELESAI) by defect_order, then sort_order
    defect_sorted_branches = sorted(
        branches, key=lambda b: (b.get("defect_order", 99), b.get("sort_order", 99))
    )

    temuan_sections: List[str] = []
    pending_sections: List[str] = []
    selesai_sections: List[str] = []

    temuan_items: List[Dict[str, Any]] = []
    pending_items: List[Dict[str, Any]] = []
    selesai_items: List[Dict[str, Any]] = []

    for b in defect_sorted_branches:
        b_short = b["short_name"]
        b_temuan_lines: List[str] = []
        b_pending_lines: List[str] = []
        b_selesai_lines: List[str] = []

        for cam in b["cameras"]:
            label = cam.get("cam_label") or f"cam{cam['cam_num']}"
            if cam["is_online"] == 0:
                off_since = cam.get("offline_since") or today_iso
                disp_date = format_ddmmyyyy(off_since)
                if off_since >= today_iso:
                    b_temuan_lines.append(f"{label} (camera offline)({disp_date})")
                    temuan_items.append(
                        {
                            "branch_id": b["id"],
                            "branch_name": b_short,
                            "cam_num": cam["cam_num"],
                            "cam_label": label,
                            "date": disp_date,
                        }
                    )
                else:
                    b_pending_lines.append(f"{label} (camera offline)({disp_date})")
                    pending_items.append(
                        {
                            "branch_id": b["id"],
                            "branch_name": b_short,
                            "cam_num": cam["cam_num"],
                            "cam_label": label,
                            "date": disp_date,
                        }
                    )
            else:
                if cam.get("resolved_on_report_date") == today_iso:
                    res_disp = format_ddmmyyyy(
                        cam.get("resolved_display_date") or today_iso
                    )
                    b_selesai_lines.append(f"{label} (camera online)({res_disp})")
                    selesai_items.append(
                        {
                            "branch_id": b["id"],
                            "branch_name": b_short,
                            "cam_num": cam["cam_num"],
                            "cam_label": label,
                            "date": res_disp,
                        }
                    )

        nvr_hdr_tag = " [NVR OFFLINE]" if b.get("nvr_online", 1) == 0 else ""
        if b_temuan_lines:
            temuan_sections.append(f"-{b_short}{nvr_hdr_tag}\n" + "\n".join(b_temuan_lines))
        if b_pending_lines:
            pending_sections.append(f"-{b_short}{nvr_hdr_tag}\n" + "\n".join(b_pending_lines))
        if b_selesai_lines:
            selesai_sections.append(f"-{b_short}\n" + "\n".join(b_selesai_lines))

    # Build RECAP sorted by sort_order
    recap_lines: List[str] = []
    last_region: Optional[str] = None
    total_all_cameras = 0
    total_all_online = 0
    total_all_offline = 0
    nvr_offline_branches: List[str] = []

    for b in branches:
        region = b.get("region_group") or ""
        if region != last_region:
            if last_region is not None:
                recap_lines.append("")
            if region and not region.startswith("__SPACER"):
                recap_lines.append(region)
            last_region = region

        prefix = b.get("recap_prefix", "-")
        total_cam = b["total_cameras"]
        on_cnt = b["online_count"]
        off_cnt = b["offline_count"]

        total_all_cameras += total_cam
        total_all_online += on_cnt
        total_all_offline += off_cnt

        nvr_flag = ""
        if b.get("nvr_online", 1) == 0:
            nvr_flag = " [NVR OFFLINE]"
            nvr_offline_branches.append(b["short_name"])

        recap_lines.append(f"{prefix}{b['recap_name']} ({total_cam} Camera) :{nvr_flag}")
        recap_lines.append(f"ON: {on_cnt}")
        recap_lines.append(f"OFF: {off_cnt}")

    greeting = settings.get("report_greeting") or "Selamat Pagi"
    title = settings.get("report_title") or "Berikut Defect List CCTV TCI All Branch"
    footer = settings.get("report_footer") or "TERIMA KASIH"

    lines: List[str] = [
        greeting,
        title,
        format_indo_long_date(today_dt),
        "",
        "TEMUAN :",
        "\n\n".join(temuan_sections) if temuan_sections else "-NIHIL-",
        "",
        "CCTV PENDING :",
        "\n\n".join(pending_sections) if pending_sections else "-NIHIL-",
        "",
        "SELESAI :",
        "\n\n".join(selesai_sections) if selesai_sections else "-NIHIL-",
        "",
        "RECAP :",
        "\n".join(recap_lines),
        "",
        "",
        footer,
    ]

    report_text = "\n".join(lines)

    return {
        "report_date": today_iso,
        "formatted_date": format_indo_long_date(today_dt),
        "has_archive": True,
        "archive_source": archive_source,
        "report_text": report_text,
        "summary": {
            "has_archive": True,
            "total_branches": len(branches),
            "total_cameras": total_all_cameras,
            "total_online": total_all_online,
            "total_offline": total_all_offline,
            "temuan_count": len(temuan_items),
            "pending_count": len(pending_items),
            "selesai_count": len(selesai_items),
            "nvr_offline_branches": nvr_offline_branches,
        },
        "temuan": temuan_items,
        "pending": pending_items,
        "selesai": selesai_items,
    }
