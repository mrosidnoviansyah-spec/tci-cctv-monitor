"""
Automated Weekly Email Reporter & PNG Table Screenshot Renderer
for TCI All-Branch CCTV Monitor.

Generates crisp corporate-ready PNG table screenshots directly from live
`get_weekly_recap()` and `get_all_device_storage()` data using Pillow (PIL),
builds an HTML + inline-image + PNG-attachment email matching TCI's standard
Wednesday weekly report format, and sends via standard SMTP (STARTTLS / SSL).
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta
from email import encoders
from email.header import Header
from email.mime.base import MIMEBase
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
import html
import io
import json
import logging
import os
import re
import smtplib
import ssl
import uuid
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("tci_cctv.email")

from PIL import Image, ImageDraw, ImageFont

from database import (
    DB_PATH,
    get_all_branches_with_cameras,
    get_all_device_storage,
    get_settings,
    get_weekly_recap,
    has_archive_for_date,
)
from report_formatter import build_daily_report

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

DAY_NAME_MAP: Dict[str, Tuple[int, str]] = {
    "monday": (0, "Senin"),
    "tuesday": (1, "Selasa"),
    "wednesday": (2, "Rabu"),
    "thursday": (3, "Kamis"),
    "friday": (4, "Jumat"),
    "saturday": (5, "Sabtu"),
    "sunday": (6, "Minggu"),
}

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024  # 25 MB per file

ALLOWED_CUSTOM_ATTACHMENT_MIMES: Dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
}

ALLOWED_BUILTIN_IMAGE_MIMES: Dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def _default_attachments_manifest() -> Dict[str, Any]:
    return {
        "builtin": {
            "recap": {
                "deleted": False,
                "custom_filename": "",
                "custom_stored_name": "",
                "custom_mime": "",
                "custom_size": 0,
                "updated_at": "",
            },
            "storage": {
                "deleted": False,
                "custom_filename": "",
                "custom_stored_name": "",
                "custom_mime": "",
                "custom_size": 0,
                "updated_at": "",
            },
        },
        "custom": [],
    }


def get_email_attachments_dir(db_path: str = DB_PATH) -> str:
    base = os.path.dirname(os.path.abspath(db_path))
    att_dir = os.path.join(base, "email_attachments")
    os.makedirs(att_dir, exist_ok=True)
    return att_dir


def _sanitize_attachment_filename(raw_name: str, fallback_ext: str = "") -> str:
    base = os.path.basename(str(raw_name or "").replace("\\", "/")).strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base)
    base = re.sub(r"\s+", " ", base).strip(" .")
    if not base:
        base = f"lampiran{fallback_ext}"
    if fallback_ext and not os.path.splitext(base)[1]:
        base = f"{base}{fallback_ext}"
    if len(base) > 140:
        stem, ext = os.path.splitext(base)
        base = stem[: max(1, 140 - len(ext))] + ext
    return base


def load_email_attachments_manifest(db_path: str = DB_PATH) -> Dict[str, Any]:
    att_dir = get_email_attachments_dir(db_path)
    manifest_path = os.path.join(att_dir, "manifest.json")
    manifest = _default_attachments_manifest()
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                loaded_builtin = loaded.get("builtin") or {}
                for slot in ("recap", "storage"):
                    if isinstance(loaded_builtin.get(slot), dict):
                        manifest["builtin"][slot].update(loaded_builtin[slot])
                if isinstance(loaded.get("custom"), list):
                    valid_custom = []
                    for item in loaded["custom"]:
                        if not isinstance(item, dict):
                            continue
                        st_name = os.path.basename(str(item.get("stored_name") or ""))
                        if st_name and os.path.isfile(os.path.join(att_dir, st_name)):
                            valid_custom.append(item)
                    manifest["custom"] = valid_custom
        except Exception as exc:
            logger.warning("Gagal membaca manifest lampiran email: %s", exc)

    # Validate builtin override files still exist on disk
    for slot in ("recap", "storage"):
        b = manifest["builtin"][slot]
        st_name = os.path.basename(str(b.get("custom_stored_name") or ""))
        if st_name and not os.path.isfile(os.path.join(att_dir, st_name)):
            b["custom_stored_name"] = ""
            b["custom_mime"] = ""
            b["custom_size"] = 0
    return manifest


def save_email_attachments_manifest(manifest: Dict[str, Any], db_path: str = DB_PATH) -> None:
    att_dir = get_email_attachments_dir(db_path)
    manifest_path = os.path.join(att_dir, "manifest.json")
    tmp_path = manifest_path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, manifest_path)


def _remove_stored_file(att_dir: str, stored_name: str) -> None:
    clean = os.path.basename(str(stored_name or ""))
    if not clean:
        return
    fpath = os.path.join(att_dir, clean)
    try:
        if os.path.isfile(fpath):
            os.remove(fpath)
    except Exception:
        pass


def upload_custom_email_attachment(
    filename: str,
    content: bytes,
    replace_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    if not content:
        raise ValueError("File lampiran kosong.")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise ValueError("Ukuran file lampiran maksimal 25 MB.")
    clean_name = _sanitize_attachment_filename(filename)
    ext = os.path.splitext(clean_name)[1].lower()
    if ext not in ALLOWED_CUSTOM_ATTACHMENT_MIMES:
        raise ValueError(
            "Format file tidak didukung. Gunakan file: JPG, PNG, PDF, DOCX/DOC, Excel (XLSX/XLS/CSV), atau PPTX/PPT."
        )
    mime = ALLOWED_CUSTOM_ATTACHMENT_MIMES[ext]
    att_dir = get_email_attachments_dir(db_path)
    manifest = load_email_attachments_manifest(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if replace_id:
        for item in manifest["custom"]:
            if item.get("id") == replace_id:
                old_stored = item.get("stored_name") or ""
                new_stored = f"custom_{uuid.uuid4().hex[:12]}{ext}"
                with open(os.path.join(att_dir, new_stored), "wb") as f:
                    f.write(content)
                _remove_stored_file(att_dir, old_stored)
                item["filename"] = clean_name
                item["stored_name"] = new_stored
                item["ext"] = ext
                item["mime"] = mime
                item["size"] = len(content)
                item["uploaded_at"] = now_str
                save_email_attachments_manifest(manifest, db_path)
                return dict(item)
        raise ValueError("Lampiran yang ingin diganti tidak ditemukan.")

    att_id = f"att_{uuid.uuid4().hex[:10]}"
    stored_name = f"{att_id}{ext}"
    with open(os.path.join(att_dir, stored_name), "wb") as f:
        f.write(content)

    entry = {
        "id": att_id,
        "filename": clean_name,
        "stored_name": stored_name,
        "ext": ext,
        "mime": mime,
        "size": len(content),
        "uploaded_at": now_str,
    }
    manifest["custom"].append(entry)
    save_email_attachments_manifest(manifest, db_path)
    return entry


def upload_builtin_ss_override(
    slot: str,
    filename: str,
    content: bytes,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    if slot not in ("recap", "storage"):
        raise ValueError("Slot SS tidak valid (harus recap atau storage).")
    if not content:
        raise ValueError("File gambar kosong.")
    if len(content) > MAX_ATTACHMENT_BYTES:
        raise ValueError("Ukuran gambar maksimal 25 MB.")
    clean_name = _sanitize_attachment_filename(filename)
    ext = os.path.splitext(clean_name)[1].lower()
    if ext not in ALLOWED_BUILTIN_IMAGE_MIMES:
        raise ValueError("Gambar pengganti SS harus berformat PNG atau JPG/JPEG.")
    mime = ALLOWED_BUILTIN_IMAGE_MIMES[ext]

    att_dir = get_email_attachments_dir(db_path)
    manifest = load_email_attachments_manifest(db_path)
    slot_cfg = manifest["builtin"][slot]
    old_stored = slot_cfg.get("custom_stored_name") or ""
    new_stored = f"builtin_{slot}_{uuid.uuid4().hex[:10]}{ext}"
    with open(os.path.join(att_dir, new_stored), "wb") as f:
        f.write(content)
    _remove_stored_file(att_dir, old_stored)

    slot_cfg["deleted"] = False
    slot_cfg["custom_filename"] = clean_name
    slot_cfg["custom_stored_name"] = new_stored
    slot_cfg["custom_mime"] = mime
    slot_cfg["custom_size"] = len(content)
    slot_cfg["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_email_attachments_manifest(manifest, db_path)
    return dict(slot_cfg)


def update_email_attachment(
    slot: Optional[str] = None,
    att_id: Optional[str] = None,
    new_filename: Optional[str] = None,
    action: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    att_dir = get_email_attachments_dir(db_path)
    manifest = load_email_attachments_manifest(db_path)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if slot in ("recap", "storage"):
        slot_cfg = manifest["builtin"][slot]
        if action == "delete":
            slot_cfg["deleted"] = True
            slot_cfg["updated_at"] = now_str
        elif action == "restore":
            slot_cfg["deleted"] = False
            slot_cfg["updated_at"] = now_str
        elif action == "reset_auto":
            _remove_stored_file(att_dir, slot_cfg.get("custom_stored_name") or "")
            slot_cfg["deleted"] = False
            slot_cfg["custom_filename"] = ""
            slot_cfg["custom_stored_name"] = ""
            slot_cfg["custom_mime"] = ""
            slot_cfg["custom_size"] = 0
            slot_cfg["updated_at"] = now_str
        if new_filename is not None and str(new_filename).strip():
            cur_ext = ".png"
            if slot_cfg.get("custom_stored_name"):
                cur_ext = os.path.splitext(slot_cfg["custom_stored_name"])[1].lower() or ".png"
            clean = _sanitize_attachment_filename(new_filename, fallback_ext=cur_ext)
            if os.path.splitext(clean)[1].lower() not in ALLOWED_BUILTIN_IMAGE_MIMES:
                clean = os.path.splitext(clean)[0] + cur_ext
            slot_cfg["custom_filename"] = clean
            slot_cfg["updated_at"] = now_str
        save_email_attachments_manifest(manifest, db_path)
        return dict(slot_cfg)

    if att_id:
        for item in manifest["custom"]:
            if item.get("id") == att_id:
                if new_filename is not None and str(new_filename).strip():
                    orig_ext = item.get("ext") or os.path.splitext(item.get("filename") or "")[1].lower()
                    clean = _sanitize_attachment_filename(new_filename, fallback_ext=orig_ext)
                    new_ext = os.path.splitext(clean)[1].lower()
                    if new_ext not in ALLOWED_CUSTOM_ATTACHMENT_MIMES:
                        clean = os.path.splitext(clean)[0] + orig_ext
                    item["filename"] = clean
                save_email_attachments_manifest(manifest, db_path)
                return dict(item)
        raise ValueError("Lampiran tidak ditemukan.")

    raise ValueError("Parameter slot atau id lampiran wajib diisi.")


def delete_email_attachment(
    slot: Optional[str] = None,
    att_id: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    att_dir = get_email_attachments_dir(db_path)
    manifest = load_email_attachments_manifest(db_path)

    if slot in ("recap", "storage"):
        slot_cfg = manifest["builtin"][slot]
        slot_cfg["deleted"] = True
        slot_cfg["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        save_email_attachments_manifest(manifest, db_path)
        return {"slot": slot, "deleted": True}

    if att_id:
        remaining = []
        removed = None
        for item in manifest["custom"]:
            if item.get("id") == att_id:
                removed = item
                _remove_stored_file(att_dir, item.get("stored_name") or "")
            else:
                remaining.append(item)
        if not removed:
            raise ValueError("Lampiran tidak ditemukan.")
        manifest["custom"] = remaining
        save_email_attachments_manifest(manifest, db_path)
        return {"id": att_id, "deleted": True}

    raise ValueError("Parameter slot atau id lampiran wajib diisi.")


def read_custom_email_attachment(att_id: str, db_path: str = DB_PATH) -> Tuple[str, str, bytes]:
    att_dir = get_email_attachments_dir(db_path)
    manifest = load_email_attachments_manifest(db_path)
    for item in manifest["custom"]:
        if item.get("id") == att_id:
            fpath = os.path.join(att_dir, os.path.basename(str(item.get("stored_name") or "")))
            if not os.path.isfile(fpath):
                raise FileNotFoundError("File lampiran sudah tidak ada di disk.")
            with open(fpath, "rb") as f:
                return str(item.get("filename") or "lampiran"), str(item.get("mime") or "application/octet-stream"), f.read()
    raise FileNotFoundError("Lampiran tidak ditemukan.")


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    """Loads a clean sans-serif TrueType font on Windows or Linux with safe fallback."""
    if bold:
        candidates = [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\calibrib.ttf",
            r"C:\Windows\Fonts\tahomabd.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
    else:
        candidates = [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibri.ttf",
            r"C:\Windows\Fonts\tahoma.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont) -> Tuple[int, int]:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0]), int(bbox[3] - bbox[1])


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    text: str,
    font: ImageFont.ImageFont,
    fill: str,
) -> None:
    x0, y0, x1, y1 = box
    tw, th = _text_size(draw, text, font)
    tx = x0 + max(2, (x1 - x0 - tw) // 2)
    ty = y0 + max(1, (y1 - y0 - th) // 2) - 1
    draw.text((tx, ty), text, font=font, fill=fill)


def _draw_left_text(
    draw: ImageDraw.ImageDraw,
    box: Tuple[int, int, int, int],
    text: str,
    font: ImageFont.ImageFont,
    fill: str,
    pad_x: int = 10,
) -> None:
    x0, y0, x1, y1 = box
    _, th = _text_size(draw, text, font)
    ty = y0 + max(1, (y1 - y0 - th) // 2) - 1
    draw.text((x0 + pad_x, ty), text, font=font, fill=fill)


def _parse_hex_rgb(color: str, fallback: Tuple[int, int, int] = (51, 65, 85)) -> Tuple[int, int, int]:
    c = (color or "").strip().lstrip("#")
    if len(c) == 6:
        try:
            return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
        except Exception:
            pass
    return fallback


def _format_period_full_id(week_start_iso: str, week_end_iso: str) -> str:
    """Formats e.g. '30 November 2026 - 6 Desember 2026' or '14 - 20 Desember 2026'."""
    try:
        d1 = datetime.strptime(week_start_iso[:10], "%Y-%m-%d").date()
        d2 = datetime.strptime(week_end_iso[:10], "%Y-%m-%d").date()
        m1 = BULAN_ID[d1.month]
        m2 = BULAN_ID[d2.month]
        if d1.year == d2.year:
            return f"{d1.day} {m1} {d1.year} - {d2.day} {m2} {d2.year}"
        return f"{d1.day} {m1} {d1.year} - {d2.day} {m2} {d2.year}"
    except Exception:
        return f"{week_start_iso} - {week_end_iso}"


def resolve_target_week_start(
    week_mode: str = "previous_week",
    custom_week_start: Optional[str] = None,
    reference_date: Optional[str] = None,
) -> str:
    """
    Resolves Monday ISO date (YYYY-MM-DD) for the weekly email report:
      - custom_week_start: explicit date inside the desired week
      - previous_week (default): last completed Monday..Sunday week (matches TCI Wednesday reports)
      - current_week: Monday..Sunday of the current week
    """
    if custom_week_start and str(custom_week_start).strip():
        try:
            dt = datetime.strptime(str(custom_week_start).strip()[:10], "%Y-%m-%d").date()
            monday = dt - timedelta(days=dt.weekday())
            return monday.strftime("%Y-%m-%d")
        except Exception:
            pass

    if reference_date:
        try:
            ref = datetime.strptime(reference_date[:10], "%Y-%m-%d").date()
        except Exception:
            ref = datetime.now().date()
    else:
        ref = datetime.now().date()

    current_monday = ref - timedelta(days=ref.weekday())
    mode = (week_mode or "previous_week").strip().lower()
    if mode == "current_week":
        return current_monday.strftime("%Y-%m-%d")
    if mode == "next_week":
        return (current_monday + timedelta(days=7)).strftime("%Y-%m-%d")
    return (current_monday - timedelta(days=7)).strftime("%Y-%m-%d")


def render_weekly_recap_png(weekly_data: Dict[str, Any]) -> bytes:
    """
    Renders the 'Recap Persentase per minggu' table as a crisp PNG image
    matching the corporate TCI email layout (branch colors, daily %, red <90% Average,
    and RATA-RATA ALL BRANCH footer).
    """
    days = weekly_data.get("days") or []
    rows = weekly_data.get("rows") or []
    daily_overall = weekly_data.get("daily_overall") or []
    overall_avg = weekly_data.get("overall_average_pct")
    target_pct = float(weekly_data.get("target_pct") or 90.0)
    week_label = weekly_data.get("week_label") or ""

    # Column geometry
    pad = 16
    col_branch = 310
    col_day = 78
    col_avg = 92
    num_days = len(days) if days else 7
    table_w = col_branch + (num_days * col_day) + col_avg

    title_h = 40
    header_h = 42
    row_h = 31
    footer_h = 34
    note_h = 26

    total_w = table_w + pad * 2
    total_h = pad * 2 + title_h + header_h + (len(rows) * row_h) + footer_h + note_h

    img = Image.new("RGB", (total_w, total_h), "#ffffff")
    draw = ImageDraw.Draw(img)

    f_title = _load_font(17, bold=True)
    f_hdr = _load_font(13, bold=True)
    f_hdr_sub = _load_font(11, bold=False)
    f_branch = _load_font(13, bold=True)
    f_cell = _load_font(13, bold=False)
    f_cell_b = _load_font(13, bold=True)
    f_note = _load_font(11, bold=False)

    border_col = "#94a3b8"
    x_left = pad
    y = pad

    # Title banner
    title_box = (x_left, y, x_left + table_w, y + title_h)
    draw.rectangle(title_box, fill="#f8fafc", outline=border_col, width=1)
    title_txt = f"Recap Persentase per minggu ({week_label})" if week_label else "Recap Persentase per minggu"
    _draw_centered_text(draw, title_box, title_txt, f_title, "#0f172a")
    y += title_h

    # Header row
    b_hdr_box = (x_left, y, x_left + col_branch, y + header_h)
    draw.rectangle(b_hdr_box, fill="#e2e8f0", outline=border_col, width=1)
    _draw_left_text(draw, b_hdr_box, "Branch", f_hdr, "#0f172a", pad_x=12)

    cx = x_left + col_branch
    for d in days:
        box = (cx, y, cx + col_day, y + header_h)
        bg = "#dbeafe" if d.get("is_today") else "#e2e8f0"
        draw.rectangle(box, fill=bg, outline=border_col, width=1)
        _draw_centered_text(draw, (cx, y + 3, cx + col_day, y + 22), str(d.get("short_label", "")), f_hdr, "#0f172a")
        _draw_centered_text(draw, (cx, y + 22, cx + col_day, y + header_h - 2), str(d.get("day_name", "")), f_hdr_sub, "#475569")
        cx += col_day

    avg_hdr_box = (cx, y, cx + col_avg, y + header_h)
    draw.rectangle(avg_hdr_box, fill="#e2e8f0", outline=border_col, width=1)
    _draw_centered_text(draw, avg_hdr_box, "Average", f_hdr, "#0f172a")
    y += header_h

    # Branch rows
    for idx, r in enumerate(rows):
        branch_bg = r.get("color_bg") or "#334155"
        branch_fg = r.get("color_fg") or "#ffffff"
        # Ensure readable contrast on branch badge
        rgb = _parse_hex_rgb(branch_bg)
        luminance = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        eff_fg = branch_fg if branch_fg else ("#111827" if luminance > 155 else "#ffffff")

        b_box = (x_left, y, x_left + col_branch, y + row_h)
        draw.rectangle(b_box, fill=branch_bg, outline=border_col, width=1)
        _draw_left_text(draw, b_box, str(r.get("display_name") or r.get("short_name") or ""), f_branch, eff_fg, pad_x=10)

        cx = x_left + col_branch
        daily_map = r.get("daily") or {}
        row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        for d in days:
            d_iso = d.get("date", "")
            cell = daily_map.get(d_iso)
            c_box = (cx, y, cx + col_day, y + row_h)
            draw.rectangle(c_box, fill=row_bg, outline=border_col, width=1)
            if cell is None:
                _draw_centered_text(draw, c_box, "-", f_cell, "#94a3b8")
            else:
                pct_i = int(cell.get("percentage_int", round(float(cell.get("percentage", 0)))))
                txt_col = "#b91c1c" if float(cell.get("percentage", 0)) < target_pct else "#0f172a"
                f_use = f_cell_b if float(cell.get("percentage", 0)) < target_pct else f_cell
                _draw_centered_text(draw, c_box, f"{pct_i}%", f_use, txt_col)
            cx += col_day

        avg_box = (cx, y, cx + col_avg, y + row_h)
        avg_int = r.get("average_int")
        is_low = bool(r.get("is_below_target"))
        if avg_int is None:
            draw.rectangle(avg_box, fill=row_bg, outline=border_col, width=1)
            _draw_centered_text(draw, avg_box, "-", f_cell, "#94a3b8")
        elif is_low:
            draw.rectangle(avg_box, fill="#dc2626", outline=border_col, width=1)
            _draw_centered_text(draw, avg_box, f"{avg_int}%", f_cell_b, "#ffffff")
        else:
            draw.rectangle(avg_box, fill="#f0fdf4", outline=border_col, width=1)
            _draw_centered_text(draw, avg_box, f"{avg_int}%", f_cell_b, "#15803d")
        y += row_h

    # Footer: RATA-RATA ALL BRANCH
    f_b_box = (x_left, y, x_left + col_branch, y + footer_h)
    draw.rectangle(f_b_box, fill="#1e293b", outline=border_col, width=1)
    _draw_left_text(draw, f_b_box, "RATA-RATA ALL BRANCH", f_hdr, "#ffffff", pad_x=10)

    cx = x_left + col_branch
    for d_ov in daily_overall:
        c_box = (cx, y, cx + col_day, y + footer_h)
        draw.rectangle(c_box, fill="#1e293b", outline=border_col, width=1)
        p_int = d_ov.get("percentage_int")
        if p_int is None:
            _draw_centered_text(draw, c_box, "-", f_hdr, "#94a3b8")
        else:
            _draw_centered_text(draw, c_box, f"{p_int}%", f_hdr, "#ffffff")
        cx += col_day

    ov_box = (cx, y, cx + col_avg, y + footer_h)
    if overall_avg is None:
        draw.rectangle(ov_box, fill="#1e293b", outline=border_col, width=1)
        _draw_centered_text(draw, ov_box, "-", f_hdr, "#94a3b8")
    elif float(overall_avg) < target_pct:
        draw.rectangle(ov_box, fill="#dc2626", outline=border_col, width=1)
        _draw_centered_text(draw, ov_box, f"{overall_avg:.1f}%", f_hdr, "#ffffff")
    else:
        draw.rectangle(ov_box, fill="#16a34a", outline=border_col, width=1)
        _draw_centered_text(draw, ov_box, f"{overall_avg:.1f}%", f_hdr, "#ffffff")
    y += footer_h

    # Subtle footnote
    draw.text(
        (x_left, y + 6),
        f"* Kolom Average disorot merah otomatis jika rata-rata mingguan < {int(target_pct)}%.",
        font=f_note,
        fill="#64748b",
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def render_device_storage_png(storage_data: Dict[str, Any]) -> bytes:
    """
    Renders the 'PENGECEKAN PENYIMPANAN DEVICE STORAGE' table as a crisp PNG image
    matching the corporate TCI email layout (blue title bar, orange AKTIF subheader,
    Device, Estimasi Masa Record, Aktual Masa Record, Storage, Jumlah CCTV, and TOTAL row).
    """
    rows = storage_data.get("rows") or []
    summary = storage_data.get("summary") or {}

    pad = 16
    col_device = 290
    col_est = 155
    col_act = 160
    col_storage = 245
    col_cctv = 105
    table_w = col_device + col_est + col_act + col_storage + col_cctv

    banner1_h = 38
    banner2_h = 28
    header_h = 34
    row_h = 36
    footer_h = 36
    note_h = 26

    total_w = table_w + pad * 2
    total_h = pad * 2 + banner1_h + banner2_h + header_h + (len(rows) * row_h) + footer_h + note_h

    img = Image.new("RGB", (total_w, total_h), "#ffffff")
    draw = ImageDraw.Draw(img)

    f_title = _load_font(16, bold=True)
    f_subbar = _load_font(13, bold=True)
    f_hdr = _load_font(13, bold=True)
    f_cell = _load_font(13, bold=False)
    f_cell_b = _load_font(13, bold=True)
    f_small = _load_font(10, bold=False)
    f_note = _load_font(11, bold=False)

    border_col = "#94a3b8"
    x_left = pad
    y = pad

    # Blue Title Banner
    b1_box = (x_left, y, x_left + table_w, y + banner1_h)
    draw.rectangle(b1_box, fill="#2563eb", outline=border_col, width=1)
    _draw_centered_text(draw, b1_box, "PENGECEKAN PENYIMPANAN DEVICE STORAGE", f_title, "#ffffff")
    y += banner1_h

    # Orange AKTIF Sub-banner
    b2_box = (x_left, y, x_left + table_w, y + banner2_h)
    draw.rectangle(b2_box, fill="#f97316", outline=border_col, width=1)
    _draw_centered_text(draw, b2_box, "AKTIF", f_subbar, "#ffffff")
    y += banner2_h

    # Table Header
    cols = [
        ("Device", col_device, "left"),
        ("Estimasi Masa Record", col_est, "center"),
        ("Aktual Masa Record", col_act, "center"),
        ("Storage", col_storage, "center"),
        ("Jumlah CCTV", col_cctv, "center"),
    ]
    cx = x_left
    for label, w, align in cols:
        box = (cx, y, cx + w, y + header_h)
        draw.rectangle(box, fill="#e2e8f0", outline=border_col, width=1)
        if align == "left":
            _draw_left_text(draw, box, label, f_hdr, "#0f172a", pad_x=10)
        else:
            _draw_centered_text(draw, box, label, f_hdr, "#0f172a")
        cx += w
    y += header_h

    # Rows
    for idx, r in enumerate(rows):
        row_bg = "#ffffff" if idx % 2 == 0 else "#f8fafc"
        cx = x_left

        # Device cell
        d_box = (cx, y, cx + col_device, y + row_h)
        draw.rectangle(d_box, fill=row_bg, outline=border_col, width=1)
        dev_label = str(r.get("device_label") or r.get("short_name") or "")
        sn = str(r.get("device_serial") or "").strip()
        if sn:
            draw.text((cx + 10, y + 4), dev_label, font=f_cell_b, fill="#0f172a")
            draw.text((cx + 10, y + 20), f"SN: {sn}", font=f_small, fill="#64748b")
        else:
            _draw_left_text(draw, d_box, dev_label, f_cell_b, "#0f172a", pad_x=10)
        cx += col_device

        # Estimasi
        est_box = (cx, y, cx + col_est, y + row_h)
        draw.rectangle(est_box, fill=row_bg, outline=border_col, width=1)
        est_days = r.get("estimated_days")
        est_txt = f"{est_days} hari" if est_days else "-"
        _draw_centered_text(draw, est_box, est_txt, f_cell, "#0f172a")
        cx += col_est

        # Aktual
        act_box = (cx, y, cx + col_act, y + row_h)
        act_days = r.get("actual_days")
        oldest = str(r.get("oldest_record_date") or "").strip()
        is_short = bool(r.get("is_short_retention"))
        is_below = bool(r.get("is_below_est"))

        if act_days is None:
            act_bg = row_bg
            act_col = "#94a3b8"
            act_txt = "-"
        elif is_short:
            act_bg = "#fee2e2"
            act_col = "#b91c1c"
            act_txt = f"{act_days} hari"
        elif is_below:
            act_bg = "#fef3c7"
            act_col = "#b45309"
            act_txt = f"{act_days} hari"
        else:
            act_bg = "#f0fdf4"
            act_col = "#15803d"
            act_txt = f"{act_days} hari"

        draw.rectangle(act_box, fill=act_bg, outline=border_col, width=1)
        if oldest and act_days is not None:
            _draw_centered_text(draw, (cx, y + 3, cx + col_act, y + 20), act_txt, f_cell_b, act_col)
            _draw_centered_text(draw, (cx, y + 19, cx + col_act, y + row_h - 2), f"sejak {oldest}", f_small, "#64748b")
        else:
            _draw_centered_text(draw, act_box, act_txt, f_cell_b, act_col)
        cx += col_act

        # Storage
        st_box = (cx, y, cx + col_storage, y + row_h)
        draw.rectangle(st_box, fill=row_bg, outline=border_col, width=1)
        st_txt = str(r.get("storage_text") or "-")
        tot_tb = r.get("total_tb") or 0
        hdd_cnt = r.get("hdd_count") or 0
        if hdd_cnt > 0 and tot_tb:
            tb_fmt = f"{int(tot_tb)} TB" if float(tot_tb).is_integer() else f"{tot_tb} TB"
            _draw_centered_text(draw, (cx, y + 3, cx + col_storage, y + 20), st_txt, f_cell_b, "#0f172a")
            _draw_centered_text(draw, (cx, y + 19, cx + col_storage, y + row_h - 2), f"Total {tb_fmt} • {hdd_cnt} HDD", f_small, "#64748b")
        else:
            _draw_centered_text(draw, st_box, st_txt, f_cell_b, "#0f172a")
        cx += col_storage

        # Jumlah CCTV
        cam_box = (cx, y, cx + col_cctv, y + row_h)
        draw.rectangle(cam_box, fill=row_bg, outline=border_col, width=1)
        _draw_centered_text(draw, cam_box, str(r.get("camera_count") or 0), f_cell_b, "#0f172a")

        y += row_h

    # Footer summary row
    n_nvrs = int(summary.get("total_nvrs") or len(rows))
    avg_est = summary.get("avg_estimated_days")
    avg_act = summary.get("avg_actual_days")
    total_tb = summary.get("total_storage_tb") or 0
    total_hdd = int(summary.get("total_hdd_count") or 0)
    total_cctv = int(summary.get("total_cctv") or 0)
    tb_label = f"{int(total_tb)} TB" if float(total_tb).is_integer() else f"{total_tb} TB"

    cx = x_left
    f1 = (cx, y, cx + col_device, y + footer_h)
    draw.rectangle(f1, fill="#1e293b", outline=border_col, width=1)
    _draw_left_text(draw, f1, f"TOTAL / RATA-RATA ALL BRANCH ({n_nvrs} NVR)", f_hdr, "#ffffff", pad_x=10)
    cx += col_device

    f2 = (cx, y, cx + col_est, y + footer_h)
    draw.rectangle(f2, fill="#1e293b", outline=border_col, width=1)
    _draw_centered_text(draw, f2, f"{int(round(avg_est))} hari" if avg_est is not None else "-", f_hdr, "#ffffff")
    cx += col_est

    f3 = (cx, y, cx + col_act, y + footer_h)
    draw.rectangle(f3, fill="#1e293b", outline=border_col, width=1)
    _draw_centered_text(draw, f3, f"{avg_act:.1f} hari" if avg_act is not None else "-", f_hdr, "#4ade80")
    cx += col_act

    f4 = (cx, y, cx + col_storage, y + footer_h)
    draw.rectangle(f4, fill="#1e293b", outline=border_col, width=1)
    _draw_centered_text(draw, f4, f"{tb_label} ({total_hdd} HDD)", f_hdr, "#38bdf8")
    cx += col_storage

    f5 = (cx, y, cx + col_cctv, y + footer_h)
    draw.rectangle(f5, fill="#1e293b", outline=border_col, width=1)
    _draw_centered_text(draw, f5, str(total_cctv), f_hdr, "#ffffff")
    y += footer_h

    checked_at = str(storage_data.get("last_checked_at") or "").strip()
    foot_txt = (
        f"* Hijau: Aktual >= Estimasi | Kuning: Aktual < Estimasi | Merah: Aktual < 30 Hari"
        + (f"  •  Update: {checked_at}" if checked_at else "")
    )
    draw.text((x_left, y + 6), foot_txt, font=f_note, fill="#64748b")

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def parse_email_list(raw: str) -> List[str]:
    """Splits comma/semicolon/whitespace-separated email addresses and removes blanks."""
    if not raw:
        return []
    parts = re.split(r"[,;\s]+", str(raw))
    out: List[str] = []
    seen = set()
    for p in parts:
        addr = p.strip().strip("<>")
        if addr and "@" in addr and addr.lower() not in seen:
            seen.add(addr.lower())
            out.append(addr)
    return out


def build_weekly_email_package(
    settings: Optional[Dict[str, Any]] = None,
    week_mode: Optional[str] = None,
    custom_week_start: Optional[str] = None,
    reference_date: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Collects Weekly Recap + Device Storage directly from the system database,
    renders both PNG screenshots, and constructs the complete email subject,
    plain-text body, HTML body (with CID + preview data URI variants), and attachments.
    """
    cfg = settings if settings is not None else get_settings(db_path)
    eff_mode = week_mode or str(cfg.get("email_recap_week_mode") or "previous_week")
    target_monday = resolve_target_week_start(
        week_mode=eff_mode,
        custom_week_start=custom_week_start,
        reference_date=reference_date,
    )

    weekly = get_weekly_recap(week_start=target_monday, db_path=db_path)
    storage = get_all_device_storage(db_path=db_path)
    branches_live = get_all_branches_with_cameras(db_path=db_path)

    week_start = weekly["week_start"]
    week_end = weekly["week_end"]
    period_title = _format_period_full_id(week_start, week_end)
    period_upper = period_title.upper()
    _now_dt = datetime.now()
    today_iso = _now_dt.strftime("%Y-%m-%d")
    generated_at_str = f"{_now_dt.day:02d} {BULAN_ID[_now_dt.month]} {_now_dt.year} {_now_dt.strftime('%H:%M')} WIB"

    # Weekly summary metrics
    wk_sum = weekly.get("summary") or {}
    wk_overall_pct = weekly.get("overall_average_pct")
    wk_overall_str = f"{wk_overall_pct:.1f}%" if wk_overall_pct is not None else "-"
    rec_days_list = [d for d in (weekly.get("daily_overall") or []) if d.get("percentage") is not None]
    wk_recorded_days = len(rec_days_list)
    last_rec_day = rec_days_list[-1] if rec_days_list else None
    last_rec_date = last_rec_day["date"] if last_rec_day else None
    wk_best = wk_sum.get("best_branch")
    wk_worst = wk_sum.get("worst_branch")
    wk_target = int(weekly.get("target_pct") or 90)
    wk_meeting_cnt = int(wk_sum.get("meeting_target_count") or 0)

    is_future_week = week_start > today_iso
    is_current_week = week_start <= today_iso <= week_end

    # Synchronize camera ON/OFF & defect counts to the selected week period!
    total_nvrs_live = len(branches_live)
    online_nvrs_live = sum(1 for b in branches_live if b.get("nvr_online", 1))
    offline_nvrs_live = max(0, total_nvrs_live - online_nvrs_live)
    total_slots = sum(int(b.get("nvr_total_channels") or b.get("total_cameras") or 0) for b in branches_live)
    live_cams_count = sum(int(b.get("total_cameras") or 0) for b in branches_live)

    defect_has_data = False
    defect_period_label = ""
    asset_card_title = "Aset &amp; Kamera"
    total_cams_period = live_cams_count
    online_cams_period: Optional[int] = None
    offline_cams_period: Optional[int] = None
    period_uptime_pct: Optional[float] = None
    temuan_cnt = 0
    pending_cnt = 0
    selesai_cnt = 0

    if is_current_week:
        daily_rep = build_daily_report(report_date=None, db_path=db_path)
        daily_sum = daily_rep.get("summary") or {}
        total_cams_period = int(daily_sum.get("total_cameras") or live_cams_count)
        online_cams_period = int(daily_sum.get("total_online") or 0)
        offline_cams_period = int(daily_sum.get("total_offline") or 0)
        period_uptime_pct = round((online_cams_period / total_cams_period) * 100, 1) if total_cams_period > 0 else 0.0
        temuan_cnt = int(daily_sum.get("temuan_count") or 0)
        pending_cnt = int(daily_sum.get("pending_count") or 0)
        selesai_cnt = int(daily_sum.get("selesai_count") or 0)
        defect_has_data = True
        defect_period_label = "Live Hari Ini"
        asset_card_title = "Aset &amp; Kamera (Live)"
    elif last_rec_date and has_archive_for_date(last_rec_date, db_path=db_path):
        daily_rep = build_daily_report(report_date=last_rec_date, db_path=db_path)
        daily_sum = daily_rep.get("summary") or {}
        total_cams_period = int(daily_sum.get("total_cameras") or live_cams_count)
        online_cams_period = int(daily_sum.get("total_online") or 0)
        offline_cams_period = int(daily_sum.get("total_offline") or 0)
        period_uptime_pct = round((online_cams_period / total_cams_period) * 100, 1) if total_cams_period > 0 else 0.0
        temuan_cnt = int(daily_sum.get("temuan_count") or 0)
        pending_cnt = int(daily_sum.get("pending_count") or 0)
        selesai_cnt = int(daily_sum.get("selesai_count") or 0)
        defect_has_data = True
        defect_period_label = f"per {last_rec_day['short_label']}"
        asset_card_title = f"Aset &amp; Kamera ({html.escape(last_rec_day['short_label'])})"
    elif last_rec_day:
        total_cams_period = int(last_rec_day.get("total") or live_cams_count)
        online_cams_period = int(last_rec_day.get("online") or 0)
        offline_cams_period = max(0, total_cams_period - online_cams_period)
        period_uptime_pct = float(last_rec_day.get("percentage") or 0.0)
        defect_has_data = False
        defect_period_label = f"per {last_rec_day['short_label']}"
        asset_card_title = f"Aset &amp; Kamera ({html.escape(last_rec_day['short_label'])})"
    else:
        defect_has_data = False
        defect_period_label = "Periode belum berjalan" if is_future_week else "Belum ada arsip"
        asset_card_title = "Aset Terdaftar (Live)"

    used_slots = live_cams_count
    unused_slots = max(0, total_slots - used_slots)
    slot_util_pct = round((used_slots / total_slots) * 100, 1) if total_slots > 0 else 0.0

    subject_tpl = str(
        cfg.get("email_subject_template")
        or "REPORT PERFORMA CCTV & PENYIMPANAN STORAGE CCTV {PERIODE_UPPER}"
    ).strip()
    subject = (
        subject_tpl.replace("{PERIODE_UPPER}", period_upper)
        .replace("{PERIODE}", period_title)
        .replace("{WEEK_LABEL}", weekly.get("week_label") or period_title)
    )

    greeting = str(cfg.get("email_greeting") or "Dear Pak Yanti,").strip()
    intro_tpl = str(
        cfg.get("email_intro_text")
        or "Berikut saya kirimkan laporan mingguan performa CCTV & penyimpanan rekaman CCTV by Device & by Cloud, periode {PERIODE}."
    ).strip()
    intro_text = intro_tpl.replace("{PERIODE}", period_title).replace("{PERIODE_UPPER}", period_upper)

    # Dynamic performance conclusion synchronized with selected week period
    below_rows = sorted(
        [r for r in (weekly.get("rows") or []) if r.get("is_below_target")],
        key=lambda r: (r.get("average_pct") if r.get("average_pct") is not None else 999.0),
    )
    total_nvrs_recap = len(weekly.get("rows") or [])
    low_count = len(below_rows)
    low_names_with_pct = ", ".join(
        f"{r.get('nvr_label') or r.get('short_name') or ''} ({r.get('average_int')}%)"
        if r.get("average_int") is not None
        else (r.get("nvr_label") or r.get("short_name") or "")
        for r in below_rows
    )
    custom_perf_note = str(cfg.get("email_perf_note") or "").strip()

    if custom_perf_note:
        perf_conclusion = (
            custom_perf_note.replace("{JUMLAH_LOW}", str(low_count))
            .replace("{DAFTAR_LOW}", low_names_with_pct or "-")
            .replace("{TOTAL_NVR}", str(total_nvrs_recap))
            .replace("{RATA_RATA}", wk_overall_str)
            .replace("{HARI_TERCATAT}", f"{wk_recorded_days}/7")
        )
    elif wk_recorded_days == 0:
        if is_future_week:
            perf_conclusion = (
                f"Kesimpulan Performa CCTV: Periode {period_title} belum berjalan (0 dari 7 hari tercatat). "
                f"Ringkasan performa dan persentase kamera online akan terisi otomatis setelah pengecekan harian berjalan."
            )
        else:
            perf_conclusion = (
                f"Kesimpulan Performa CCTV: Belum ada data recap performa kamera yang tercatat untuk "
                f"periode {period_title} (0 dari 7 hari tercatat)."
            )
    elif low_count > 0:
        defect_clause = (
            f" (status {defect_period_label}: {temuan_cnt} temuan baru, {pending_cnt} pending, {selesai_cnt} selesai diperbaiki)"
            if defect_has_data
            else ""
        )
        perf_conclusion = (
            f"Kesimpulan Performa CCTV: Rata-rata uptime mingguan All Branch mencapai {wk_overall_str} "
            f"({wk_meeting_cnt}/{total_nvrs_recap} NVR memenuhi target ≥{wk_target}%, {wk_recorded_days} dari 7 hari tercatat). "
            f"Terdapat {low_count} NVR dengan persentase kamera online di bawah {wk_target}%, yaitu "
            f"{low_names_with_pct}, yang disebabkan kamera offline berhari-hari atau 1 hari penuh "
            f"seperti pada tabel di atas{defect_clause}. Seluruh temuan sedang dalam proses tindak lanjut dan "
            f"jadwal perbaikan telah diatur oleh tim IT Support."
        )
    else:
        perf_conclusion = (
            f"Kesimpulan Performa CCTV: Seluruh {total_nvrs_recap} NVR mencapai persentase kamera online "
            f"di atas atau sama dengan {wk_target}% (rata-rata All Branch {wk_overall_str} dari {wk_recorded_days}/7 hari tercatat) "
            f"pada periode {period_title}."
        )

    # Dynamic storage conclusion (now includes HDD hardware issues + exact actual/estimated days!)
    st_sum = storage.get("summary") or {}
    st_rows = storage.get("rows") or []
    st_row_by_short = {r.get("short_name"): r for r in st_rows}
    st_last_checked = str(storage.get("last_checked_at") or "").replace("T", " ")

    cloud_note = str(cfg.get("email_storage_cloud_note") or "Backup berjalan sesuai periode").strip()
    custom_device_note = str(cfg.get("email_storage_device_note") or "").strip()
    if custom_device_note:
        device_note = custom_device_note
    else:
        hdd_issue_names = st_sum.get("hdd_issue_names") or []
        short_names = st_sum.get("short_retention_names") or []
        below_est_names = st_sum.get("below_est_names") or []
        parts: List[str] = []
        if hdd_issue_names:
            issue_items = []
            for n in hdd_issue_names:
                rr = st_row_by_short.get(n) or {}
                issue_items.append(f"{n} ({rr.get('storage_text') or 'HDD bermasalah'})")
            parts.append(f"Perlu pengecekan fisik HDD pada {', '.join(issue_items)}")
        if short_names:
            short_items = []
            for n in short_names:
                rr = st_row_by_short.get(n) or {}
                ad = rr.get("actual_days")
                short_items.append(f"{n} ({ad} hari)" if ad is not None else n)
            parts.append(f"Retensi aktual < 30 hari pada {', '.join(short_items)}")
        if below_est_names:
            only_below = [n for n in below_est_names if n not in short_names and n not in hdd_issue_names]
            if only_below:
                below_items = []
                for n in only_below:
                    rr = st_row_by_short.get(n) or {}
                    ad = rr.get("actual_days")
                    ed = rr.get("estimated_days")
                    below_items.append(f"{n} ({ad}/{ed} hari)" if ad is not None and ed else n)
                parts.append(f"Aktual < estimasi pada {', '.join(below_items)}")
        if parts:
            device_note = "; ".join(parts)
        else:
            device_note = f"Seluruh {st_sum.get('total_nvrs', 0)} NVR berjalan normal sesuai estimasi penyimpanan"

    closing = str(cfg.get("email_closing") or "Demikian saya sampaikan. Terima kasih.").strip()
    signature = str(
        cfg.get("email_signature")
        or "Best Regards,\nMoch. Rosid Noviansyah || IT\n\nPT Transcon Indonesia - Surabaya\nJl. Rajawali No.107, Krembangan,\nKec. Krembangan, Surabaya"
    ).strip()
    portal_url = (
        os.environ.get("TAILSCALE_PUBLIC_URL")
        or os.environ.get("PUBLIC_BASE_URL")
        or os.environ.get("CLOUDFLARE_PUBLIC_URL")
        or ""
    ).strip()

    # Render both PNG screenshots & apply any user overrides (edit/replace/delete) + custom uploads
    att_dir = get_email_attachments_dir(db_path)
    att_manifest = load_email_attachments_manifest(db_path)
    recap_ov = att_manifest["builtin"]["recap"]
    storage_ov = att_manifest["builtin"]["storage"]

    default_recap_filename = f"Recap_Persentase_CCTV_{week_start}_sd_{week_end}.png"
    default_storage_filename = f"Pengecekan_Device_Storage_{datetime.now().strftime('%Y-%m-%d')}.png"

    recap_is_custom = False
    recap_mime = "image/png"
    if recap_ov.get("custom_stored_name"):
        ov_path = os.path.join(att_dir, os.path.basename(recap_ov["custom_stored_name"]))
        if os.path.isfile(ov_path):
            with open(ov_path, "rb") as f:
                recap_png = f.read()
            recap_mime = recap_ov.get("custom_mime") or "image/png"
            recap_is_custom = True
        else:
            recap_png = render_weekly_recap_png(weekly)
    else:
        recap_png = render_weekly_recap_png(weekly)
    recap_filename = (recap_ov.get("custom_filename") or "").strip() or default_recap_filename

    storage_is_custom = False
    storage_mime = "image/png"
    if storage_ov.get("custom_stored_name"):
        ov_path = os.path.join(att_dir, os.path.basename(storage_ov["custom_stored_name"]))
        if os.path.isfile(ov_path):
            with open(ov_path, "rb") as f:
                storage_png = f.read()
            storage_mime = storage_ov.get("custom_mime") or "image/png"
            storage_is_custom = True
        else:
            storage_png = render_device_storage_png(storage)
    else:
        storage_png = render_device_storage_png(storage)
    storage_filename = (storage_ov.get("custom_filename") or "").strip() or default_storage_filename

    recap_b64 = base64.b64encode(recap_png).decode("ascii")
    storage_b64 = base64.b64encode(storage_png).decode("ascii")

    recap_deleted = bool(recap_ov.get("deleted", False))
    storage_deleted = bool(storage_ov.get("deleted", False))
    include_recap = bool(cfg.get("email_include_recap", True)) and (not recap_deleted)
    include_storage = bool(cfg.get("email_include_storage", True)) and (not storage_deleted)

    builtin_attachments = [
        {
            "slot": "recap",
            "label": "SS Recap Persentase Mingguan",
            "filename": recap_filename,
            "default_filename": default_recap_filename,
            "deleted": recap_deleted,
            "enabled": include_recap,
            "is_custom_file": recap_is_custom,
            "mime": recap_mime,
            "size": len(recap_png),
            "updated_at": recap_ov.get("updated_at") or "",
        },
        {
            "slot": "storage",
            "label": "SS Pengecekan Device Storage",
            "filename": storage_filename,
            "default_filename": default_storage_filename,
            "deleted": storage_deleted,
            "enabled": include_storage,
            "is_custom_file": storage_is_custom,
            "mime": storage_mime,
            "size": len(storage_png),
            "updated_at": storage_ov.get("updated_at") or "",
        },
    ]

    custom_attachments: List[Dict[str, Any]] = []
    for item in att_manifest.get("custom") or []:
        ext = str(item.get("ext") or os.path.splitext(item.get("filename") or "")[1]).lower()
        custom_attachments.append(
            {
                "id": item.get("id"),
                "filename": item.get("filename"),
                "ext": ext,
                "mime": item.get("mime") or "application/octet-stream",
                "size": int(item.get("size") or 0),
                "uploaded_at": item.get("uploaded_at") or "",
                "is_image": ext in (".jpg", ".jpeg", ".png"),
            }
        )

    def _build_html(recap_src: str, storage_src: str, editable_markers: bool = False) -> str:
        sig_html = "<br/>".join(html.escape(line) for line in signature.splitlines())
        def _df(name: str) -> str:
            return f' data-email-field="{name}"' if editable_markers else ""

        img_wrap_attr = ' contenteditable="false"' if editable_markers else ""
        recap_cid_attr = ' data-tci-cid="recap_mingguan_img"' if editable_markers else ""
        storage_cid_attr = ' data-tci-cid="device_storage_img"' if editable_markers else ""

        st_total_tb = st_sum.get("total_storage_tb", 0)
        st_total_hdd = st_sum.get("total_hdd_count", 0)
        st_checked_nvrs = st_sum.get("checked_nvrs", 0)
        st_total_nvrs = st_sum.get("total_nvrs", total_nvrs_live)
        st_avg_est = st_sum.get("avg_estimated_days")
        st_avg_act = st_sum.get("avg_actual_days")
        st_avg_est_str = f"{st_avg_est} hari" if st_avg_est is not None else "-"
        st_avg_act_str = f"{st_avg_act} hari" if st_avg_act is not None else "-"
        hdd_issue_cnt = len(st_sum.get("hdd_issue_names") or [])

        wk_avg_color = (
            "#64748b"
            if wk_recorded_days == 0
            else ("#dc2626" if (wk_overall_pct is not None and wk_overall_pct < wk_target) else "#059669")
        )
        asset_status_line = (
            f'<span style="color:#059669;font-weight:700;">{online_cams_period} ON ({period_uptime_pct}%)</span> &bull; '
            f'<span style="color:#dc2626;font-weight:700;">{offline_cams_period} OFF</span>'
            if online_cams_period is not None
            else '<span style="color:#64748b;">Menunggu data periode ini</span>'
        )
        wk_sub_line = (
            f'<b>{wk_meeting_cnt}/{total_nvrs_recap} NVR</b> &ge; {wk_target}% &bull; <span style="color:#dc2626;font-weight:700;">{low_count} &lt; {wk_target}%</span>'
            if wk_recorded_days > 0
            else f'<span style="color:#64748b;">{"Periode belum berjalan" if is_future_week else "Belum ada data minggu ini"}</span>'
        )
        defect_title_val = (
            f'{temuan_cnt} Temuan Baru'
            if defect_has_data
            else '-'
        )
        defect_sub_line = (
            f'Pending (&gt;1h): <b>{pending_cnt}</b> &bull; Selesai: <span style="color:#0284c7;font-weight:700;">{selesai_cnt}</span>'
            if defect_has_data
            else f'<span style="color:#64748b;">{html.escape(defect_period_label)}</span>'
        )
        defect_card_hdr = (
            f'Status Defect ({html.escape(defect_period_label)})'
            if defect_has_data
            else 'Status Defect Periode'
        )
        best_html = (
            f'<span style="color:#059669;font-weight:700;">&#9650; Tertinggi: {html.escape(str(wk_best["name"]))} ({wk_best["average_pct"]}%)</span>'
            if wk_best and wk_recorded_days > 0
            else '<span style="color:#64748b;">Tertinggi: -</span>'
        )
        worst_html = (
            f'<span style="color:#dc2626;font-weight:700;">&#9660; Terendah: {html.escape(str(wk_worst["name"]))} ({wk_worst["average_pct"]}%)</span>'
            if wk_worst and wk_recorded_days > 0
            else '<span style="color:#64748b;">Terendah: -</span>'
        )

        blocks: List[str] = [
            '<!DOCTYPE html><html><body style="margin:0;padding:18px;background:#f8fafc;color:#111827;font-family:\'Segoe UI\',Arial,sans-serif;font-size:13.5px;line-height:1.58;">',
            '<div style="max-width:920px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">',
            # Corporate Header Strip
            f'<div{img_wrap_attr} style="background:#0f172a;color:#ffffff;padding:16px 22px;border-bottom:4px solid #0284c7;">'
            '<div style="font-size:11px;letter-spacing:0.8px;text-transform:uppercase;color:#38bdf8;font-weight:700;">PT TRANSCON INDONESIA &bull; IT INFRASTRUCTURE &amp; SECURITY</div>'
            '<div style="font-size:17px;font-weight:800;margin-top:3px;color:#ffffff;">Laporan Mingguan Performa &amp; Storage CCTV All Branch</div>'
            f'<div style="font-size:12px;color:#cbd5e1;margin-top:4px;">Periode: <b style="color:#ffffff;">{html.escape(period_title)}</b> &nbsp;|&nbsp; Diperbarui: {html.escape(generated_at_str)}</div>'
            '</div>',
            '<div style="padding:20px 22px;">',
            f'<p{_df("greeting")} style="margin:0 0 10px 0;font-weight:600;color:#0f172a;">{html.escape(greeting)}</p>',
            f'<p{_df("intro")} style="margin:0 0 16px 0;color:#334155;">{html.escape(intro_text)}</p>',
            # Executive Summary KPI Table (Email-safe 4 columns)
            f'<div{img_wrap_attr} style="margin:0 0 12px 0;">'
            '<table width="100%" cellpadding="0" cellspacing="0" border="0" style="border-collapse:separate;border-spacing:8px 0;margin:0 -8px;">'
            '<tr>'
            f'<td width="25%" valign="top" style="background:#f8fafc;border:1px solid #cbd5e1;border-top:3px solid #2563eb;border-radius:8px;padding:10px 12px;">'
            f'<div style="font-size:10.5px;text-transform:uppercase;letter-spacing:0.4px;color:#64748b;font-weight:700;">{asset_card_title}</div>'
            f'<div style="font-size:17px;font-weight:800;color:#0f172a;margin-top:3px;">{total_nvrs_live} NVR &bull; {total_cams_period} Cam</div>'
            f'<div style="font-size:11.5px;color:#334155;margin-top:3px;">{asset_status_line}</div>'
            f'<div style="font-size:11px;color:#64748b;margin-top:2px;">NVR Live: {online_nvrs_live} Online, {offline_nvrs_live} Offline</div>'
            '</td>'
            f'<td width="25%" valign="top" style="background:#f8fafc;border:1px solid #cbd5e1;border-top:3px solid {wk_avg_color};border-radius:8px;padding:10px 12px;">'
            '<div style="font-size:10.5px;text-transform:uppercase;letter-spacing:0.4px;color:#64748b;font-weight:700;">Uptime Mingguan</div>'
            f'<div style="font-size:17px;font-weight:800;color:{wk_avg_color};margin-top:3px;">{html.escape(wk_overall_str)}</div>'
            f'<div style="font-size:11.5px;color:#334155;margin-top:3px;">{wk_sub_line}</div>'
            f'<div style="font-size:11px;color:#64748b;margin-top:2px;">Tercatat: {wk_recorded_days} dari 7 hari</div>'
            '</td>'
            f'<td width="25%" valign="top" style="background:#f8fafc;border:1px solid #cbd5e1;border-top:3px solid {"#f59e0b" if defect_has_data else "#64748b"};border-radius:8px;padding:10px 12px;">'
            f'<div style="font-size:10.5px;text-transform:uppercase;letter-spacing:0.4px;color:#64748b;font-weight:700;">{defect_card_hdr}</div>'
            f'<div style="font-size:17px;font-weight:800;color:{"#b45309" if defect_has_data else "#64748b"};margin-top:3px;">{defect_title_val}</div>'
            f'<div style="font-size:11.5px;color:#334155;margin-top:3px;">{defect_sub_line}</div>'
            f'<div style="font-size:11px;color:#64748b;margin-top:2px;">Slot Channel: {used_slots}/{total_slots} ({slot_util_pct}%)</div>'
            '</td>'
            f'<td width="25%" valign="top" style="background:#f8fafc;border:1px solid #cbd5e1;border-top:3px solid #06b6d4;border-radius:8px;padding:10px 12px;">'
            '<div style="font-size:10.5px;text-transform:uppercase;letter-spacing:0.4px;color:#64748b;font-weight:700;">Storage &amp; Record (Live)</div>'
            f'<div style="font-size:17px;font-weight:800;color:#0369a1;margin-top:3px;">{st_total_tb} TB ({st_total_hdd} HDD)</div>'
            f'<div style="font-size:11.5px;color:#334155;margin-top:3px;">Aktual: <b>{html.escape(st_avg_act_str)}</b> &bull; Est: {html.escape(st_avg_est_str)}</div>'
            f'<div style="font-size:11px;color:{"#dc2626;font-weight:700" if hdd_issue_cnt else "#64748b"};margin-top:2px;">'
            + (f'{hdd_issue_cnt} NVR HDD Bermasalah' if hdd_issue_cnt else f'Slot Kosong: {unused_slots} ch &bull; HDD OK')
            + '</div>'
            '</td>'
            '</tr></table>'
            # Best / Worst & Slot strip
            '<div style="margin-top:8px;padding:8px 12px;background:#f1f5f9;border:1px solid #e2e8f0;border-radius:6px;font-size:12px;color:#334155;">'
            f'{best_html} &nbsp;&nbsp;|&nbsp;&nbsp; {worst_html} &nbsp;&nbsp;|&nbsp;&nbsp; '
            f'<span style="color:#0369a1;"><b>Sisa Slot Channel NVR:</b> {unused_slots} slot kosong</span>'
            '</div>'
            '</div>',
        ]
        if include_recap:
            blocks.append(
                f'<div{img_wrap_attr} style="margin:18px 0 8px 0;padding-bottom:5px;border-bottom:2px solid #e2e8f0;">'
                '<span style="font-size:12.5px;font-weight:800;color:#0f172a;letter-spacing:0.3px;">1. RECAP PERSENTASE PERFORMA CCTV MINGGUAN</span>'
                f'<span style="font-size:11.5px;color:#64748b;margin-left:8px;">({html.escape(period_title)})</span>'
                '</div>'
            )
            blocks.append(
                f'<div{img_wrap_attr} style="margin:0 0 12px 0;user-select:none;">'
                f'<img{recap_cid_attr} src="{recap_src}" alt="Recap Persentase per minggu" style="max-width:100%;height:auto;border:1px solid #cbd5e1;border-radius:6px;display:block;" />'
                f"</div>"
            )
            if wk_recorded_days == 0:
                perf_border = "#64748b"
                perf_bg = "#f8fafc"
            elif low_count > 0:
                perf_border = "#dc2626"
                perf_bg = "#fef2f2"
            else:
                perf_border = "#059669"
                perf_bg = "#ecfdf5"
            blocks.append(
                f'<div style="margin:0 0 18px 0;padding:11px 14px;background:{perf_bg};border-left:4px solid {perf_border};border-radius:6px;color:#1f2937;">'
                f'<p{_df("perf")} style="margin:0;">{html.escape(perf_conclusion)}</p>'
                '</div>'
            )
        if include_storage:
            st_meta_time = f" • Dicek live: {html.escape(st_last_checked)}" if st_last_checked else ""
            blocks.append(
                f'<div{img_wrap_attr} style="margin:18px 0 8px 0;padding-bottom:5px;border-bottom:2px solid #e2e8f0;">'
                '<span style="font-size:12.5px;font-weight:800;color:#0f172a;letter-spacing:0.3px;">2. PENGECEKAN PENYIMPANAN DEVICE STORAGE (HDD &amp; MASA RECORD)</span>'
                f'<span style="font-size:11.5px;color:#64748b;margin-left:8px;">({st_total_tb} TB &bull; {st_total_hdd} HDD &bull; {st_checked_nvrs}/{st_total_nvrs} NVR{st_meta_time})</span>'
                '</div>'
            )
            blocks.append(
                f'<div{img_wrap_attr} style="margin:0 0 12px 0;user-select:none;">'
                f'<img{storage_cid_attr} src="{storage_src}" alt="Pengecekan Penyimpanan Device Storage" style="max-width:100%;height:auto;border:1px solid #cbd5e1;border-radius:6px;display:block;" />'
                f"</div>"
            )
            blocks.append(
                '<div style="margin:0 0 16px 0;padding:12px 14px;background:#f8fafc;border:1px solid #cbd5e1;border-left:4px solid #0284c7;border-radius:6px;">'
                '<p style="margin:0 0 8px 0;font-weight:700;color:#0f172a;">Kesimpulan Recap Penyimpanan Device (Report PNG terlampir) :</p>'
                '<table cellpadding="4" cellspacing="0" border="0" style="font-size:13px;color:#1f2937;width:100%;">'
                f'<tr><td width="110" style="font-weight:700;color:#0369a1;vertical-align:top;">CLOUD</td><td width="12" style="vertical-align:top;">:</td><td{_df("cloud")}>{html.escape(cloud_note)}</td></tr>'
                f'<tr><td style="font-weight:700;color:#0369a1;vertical-align:top;">DEVICE</td><td style="vertical-align:top;">:</td><td{_df("device")}>{html.escape(device_note)}</td></tr>'
                f'<tr><td style="font-weight:700;color:#0369a1;vertical-align:top;">RINGKASAN</td><td style="vertical-align:top;">:</td><td style="color:#475569;">Total kapasitas <b>{st_total_tb} TB</b> ({st_total_hdd} HDD fisik pada {st_checked_nvrs}/{st_total_nvrs} NVR) &bull; Rata-rata masa record aktual <b>{html.escape(st_avg_act_str)}</b> vs estimasi <b>{html.escape(st_avg_est_str)}</b>.</td></tr>'
                "</table>"
                '</div>'
            )
        if portal_url:
            blocks.append(
                f'<div{img_wrap_attr} style="margin:0 0 16px 0;padding:10px 14px;background:#eff6ff;border:1px solid #bfdbfe;border-radius:6px;font-size:12.5px;color:#1e3a8a;">'
                '<b>Portal Monitoring Live 24 Jam:</b> Pantau status kamera realtime, grafik tren mingguan, diagram pie interaktif, &amp; laporan defect harian melalui '
                f'<a href="{html.escape(portal_url)}" target="_blank" style="color:#0284c7;font-weight:700;text-decoration:underline;">{html.escape(portal_url)}</a>'
                '</div>'
            )
        blocks.append(f'<p{_df("closing")} style="margin:0 0 14px 0;color:#1f2937;">{html.escape(closing)}</p>')
        blocks.append(
            f'<div style="padding-top:12px;border-top:1px solid #e2e8f0;">'
            f'<p{_df("signature")} style="margin:0;color:#374151;font-size:12.5px;line-height:1.5;">{sig_html}</p>'
            '</div>'
        )
        blocks.append("</div></div></body></html>")
        return "\n".join(blocks)

    html_email = _build_html("cid:recap_mingguan_img", "cid:device_storage_img", editable_markers=False)
    html_preview = _build_html(
        f"data:{recap_mime};base64,{recap_b64}",
        f"data:{storage_mime};base64,{storage_b64}",
        editable_markers=True,
    )

    # Plain-text fallback
    plain_cam_line = (
        f"{total_nvrs_live} NVR ({online_nvrs_live} Online / {offline_nvrs_live} Offline) | {total_cams_period} Kamera ({online_cams_period} ON / {offline_cams_period} OFF = {period_uptime_pct}%)"
        if online_cams_period is not None
        else f"{total_nvrs_live} NVR ({online_nvrs_live} Online / {offline_nvrs_live} Offline) | {total_cams_period} Kamera terdaftar (menunggu data periode ini)"
    )
    plain_defect_line = (
        f"{temuan_cnt} Temuan Baru | {pending_cnt} Pending (>1 hari) | {selesai_cnt} Selesai ({defect_period_label})"
        if defect_has_data
        else defect_period_label
    )
    plain_lines = [
        greeting,
        "",
        intro_text,
        "",
        f"=== RINGKASAN EKSEKUTIF ({period_title}) ===",
        f"Aset & Kamera   : {plain_cam_line}",
        f"Slot Channel    : {used_slots}/{total_slots} terpakai ({slot_util_pct}%, tersisa {unused_slots} slot kosong)",
        f"Status Defect   : {plain_defect_line}",
        f"Uptime Mingguan : {wk_overall_str} ({wk_meeting_cnt}/{total_nvrs_recap} NVR >= {wk_target}%, tercatat {wk_recorded_days}/7 hari)",
    ]
    if wk_best and wk_worst and wk_recorded_days > 0:
        plain_lines.append(
            f"Cabang Terbaik  : {wk_best['name']} ({wk_best['average_pct']}%) | Terendah: {wk_worst['name']} ({wk_worst['average_pct']}%)"
        )
    plain_lines.append("")
    if include_recap:
        plain_lines.extend(
            [
                f"=== 1. RECAP PERSENTASE PER MINGGU ({period_title}) ===",
                f"Rata-Rata All Branch: {wk_overall_str}",
                perf_conclusion,
                "",
            ]
        )
    if include_storage:
        plain_lines.extend(
            [
                "=== 2. PENGECEKAN PENYIMPANAN DEVICE STORAGE ===",
                f"Total Storage: {st_sum.get('total_storage_tb', 0)} TB ({st_sum.get('total_hdd_count', 0)} HDD) | Total CCTV: {st_sum.get('total_cctv', 0)} | Rata-rata Aktual: {st_sum.get('avg_actual_days')} hari vs Estimasi: {st_sum.get('avg_estimated_days')} hari",
                f"CLOUD  : {cloud_note}",
                f"DEVICE : {device_note}",
                "",
            ]
        )
    if portal_url:
        plain_lines.extend([f"Portal Monitoring Live 24 Jam: {portal_url}", ""])
    plain_lines.extend([closing, "", signature])
    plain_text = "\n".join(plain_lines)

    return {
        "ok": True,
        "subject": subject,
        "period_title": period_title,
        "week_start": week_start,
        "week_end": week_end,
        "week_mode": eff_mode,
        "week_label": weekly.get("week_label") or period_title,
        "to_list": parse_email_list(cfg.get("email_to") or ""),
        "cc_list": parse_email_list(cfg.get("email_cc") or ""),
        "bcc_list": parse_email_list(cfg.get("email_bcc") or ""),
        "include_recap": include_recap,
        "include_storage": include_storage,
        "attach_png_files": bool(cfg.get("email_attach_png_files", True)),
        "perf_conclusion": perf_conclusion,
        "cloud_note": cloud_note,
        "device_note": device_note,
        "plain_text": plain_text,
        "html_email": html_email,
        "html_preview": html_preview,
        "recap_filename": recap_filename,
        "storage_filename": storage_filename,
        "recap_mime": recap_mime,
        "storage_mime": storage_mime,
        "recap_png_bytes": recap_png,
        "storage_png_bytes": storage_png,
        "recap_png_b64": recap_b64,
        "storage_png_b64": storage_b64,
        "builtin_attachments": builtin_attachments,
        "custom_attachments": custom_attachments,
        "weekly_summary": {
            "overall_average_pct": weekly.get("overall_average_pct"),
            "below_target_count": low_count,
            "total_branches": total_nvrs_recap,
        },
        "storage_summary": st_sum,
    }


def _smtp_authenticate(client: smtplib.SMTP, username: str, password: str) -> None:
    """
    Authenticates cleanly without Python smtplib's multi-method retry bug on Gmail:
    Gmail immediately closes the TCP socket after a single 535 BadCredentials reply,
    so retrying AUTH LOGIN after AUTH PLAIN masks 535 as 'Connection unexpectedly closed'.
    """
    client.ehlo_or_helo_if_needed()
    if not client.has_extn("auth"):
        raise smtplib.SMTPNotSupportedError("Server SMTP tidak mendukung autentikasi AUTH.")

    advertised = [m.upper() for m in (client.esmtp_features.get("auth") or "").split()]
    # Prefer PLAIN, then LOGIN, then CRAM-MD5; stop IMMEDIATELY on 535 AuthenticationError!
    preferred = [m for m in ("PLAIN", "LOGIN", "CRAM-MD5") if m in advertised]
    if not preferred:
        client.login(username, password)
        return

    method = preferred[0]
    if method == "PLAIN":
        client.auth("PLAIN", lambda challenge=None: client.auth_plain(challenge), initial_response_ok=True)
    elif method == "LOGIN":
        client.auth("LOGIN", lambda challenge=None: client.auth_login(challenge), initial_response_ok=False)
    else:
        client.auth("CRAM-MD5", lambda challenge=None: client.auth_cram_md5(challenge), initial_response_ok=False)


def _clean_smtp_credentials(host: str, raw_user: str, raw_password: str) -> Tuple[str, str, Dict[str, Any]]:
    """
    Cleans invisible characters / Unicode spaces from SMTP username & Gmail App Passwords.
    Google's App Password modal copies non-breaking spaces (U+00A0) between 4-letter groups.
    """
    clean_user = re.sub(r"[\s\u00a0\u200b-\u200d\ufeff]+", "", str(raw_user or "")).strip()
    pw_raw = str(raw_password or "")
    # Remove invisible zero-width chars / BOM anywhere
    pw_no_zw = re.sub(r"[\u200b-\u200d\ufeff]+", "", pw_raw)
    pw_compact = re.sub(r"[\s\u00a0\-]+", "", pw_no_zw)

    is_gmail = "gmail.com" in (host or "").lower()
    stripped_spaces = False
    if is_gmail and len(pw_compact) == 16 and pw_compact.isascii() and pw_compact.isalpha():
        clean_pw = pw_compact
        stripped_spaces = clean_pw != pw_raw
    else:
        clean_pw = pw_no_zw.strip() if pw_no_zw.strip() else pw_no_zw

    meta = {
        "is_gmail": is_gmail,
        "pw_len": len(clean_pw),
        "pw_is_16_letters": len(clean_pw) == 16 and clean_pw.isascii() and clean_pw.isalpha(),
        "stripped_spaces": stripped_spaces,
        "has_non_ascii": any(ord(c) > 127 for c in clean_pw),
    }
    return clean_user, clean_pw, meta


def _open_smtp_client(settings: Dict[str, Any], timeout: int = 25) -> smtplib.SMTP:
    host = re.sub(r"[\s\u00a0\u200b-\u200d\ufeff]+", "", str(settings.get("email_smtp_host") or "")).strip()
    if not host:
        raise ValueError("SMTP Host belum diisi (contoh: mail.transcon.id atau smtp.gmail.com).")
    try:
        port = int(settings.get("email_smtp_port") or 587)
    except Exception:
        port = 587
    security = str(settings.get("email_smtp_security") or "starttls").strip().lower()
    username, password, meta = _clean_smtp_credentials(
        host,
        str(settings.get("email_smtp_user") or ""),
        str(settings.get("email_smtp_password") or ""),
    )
    logger.info(
        "SMTP connect -> host=%s port=%s sec=%s user=%s pw_len=%s gmail_16=%s stripped=%s",
        host,
        port,
        security,
        username,
        meta["pw_len"],
        meta["pw_is_16_letters"],
        meta["stripped_spaces"],
    )

    ctx = ssl.create_default_context()
    # Port 465 always expects implicit SSL/TLS (avoid plain SMTP hang/disconnect)
    use_ssl = (security == "ssl") or (port == 465 and security != "none")
    if use_ssl:
        client: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
        client.ehlo()
    else:
        client = smtplib.SMTP(host, port, timeout=timeout)
        client.ehlo()
        if security in ("starttls", "tls", "auto"):
            client.starttls(context=ctx)
            client.ehlo()

    if username:
        if not password:
            raise ValueError("Password SMTP belum diisi.")
        if meta["has_non_ascii"]:
            raise ValueError("Password SMTP mengandung karakter non-ASCII. Salin ulang App Password / password Anda.")
        # Set client.user & client.password for auth_plain / auth_login / auth_cram_md5 callbacks
        client.user = username
        client.password = password
        _smtp_authenticate(client, username, password)
    return client


def _format_smtp_auth_error(
    host: str,
    exc: smtplib.SMTPAuthenticationError,
    username: str = "",
    pw_meta: Optional[Dict[str, Any]] = None,
) -> str:
    detail = exc.smtp_error.decode("utf-8", errors="replace") if isinstance(exc.smtp_error, bytes) else str(exc.smtp_error)
    detail_short = " ".join(detail.split())[:160]
    meta = pw_meta or {}
    if "gmail.com" in (host or "").lower():
        if not meta.get("pw_is_16_letters"):
            hint = (
                f"Password yang dimasukkan ({meta.get('pw_len', 0)} karakter) bukan App Password Gmail 16 huruf. "
                "Buat App Password 16 huruf di myaccount.google.com/apppasswords lalu tempel di kolom Password."
            )
        else:
            hint = (
                f"App Password 16 huruf ditolak untuk akun '{username}'. "
                "Pastikan: (1) alamat email di kolom Username SAMA PERSIS dengan akun Google tempat Anda membuat App Password, "
                "(2) App Password belum dihapus/dicabut, dan (3) tidak ada salah ketik."
            )
        return f"Login Gmail ditolak (535). {hint} Alternatif paling mudah: klik Preset mail.transcon.id dan pakai email kantor. Detail: {detail_short}"
    return f"Login SMTP ditolak ({exc.smtp_code}) untuk akun '{username}': cek kembali Username & Password SMTP. Detail: {detail_short}"


def test_smtp_connection(settings: Dict[str, Any]) -> Tuple[bool, str]:
    """Tests SMTP server reachability, TLS handshake, and login credentials."""
    host = re.sub(r"[\s\u00a0\u200b-\u200d\ufeff]+", "", str(settings.get("email_smtp_host") or "")).strip()
    user_clean, _, pw_meta = _clean_smtp_credentials(
        host,
        str(settings.get("email_smtp_user") or ""),
        str(settings.get("email_smtp_password") or ""),
    )
    try:
        client = _open_smtp_client(settings, timeout=15)
        try:
            client.noop()
        finally:
            try:
                client.quit()
            except Exception:
                pass
        port = settings.get("email_smtp_port") or 587
        return True, f"Koneksi & login SMTP berhasil ke {host}:{port} ({user_clean or 'tanpa auth'})."
    except smtplib.SMTPAuthenticationError as exc:
        return False, _format_smtp_auth_error(host, exc, username=user_clean, pw_meta=pw_meta)
    except smtplib.SMTPServerDisconnected as exc:
        return (
            False,
            f"Koneksi ke {host} terputus oleh server ({exc}). Pastikan Port & Keamanan cocok "
            "(STARTTLS = 587, SSL = 465) dan kredensial benar.",
        )
    except Exception as exc:
        return False, f"Gagal terhubung ke server SMTP: {exc}"


def send_weekly_report_email(
    settings: Optional[Dict[str, Any]] = None,
    week_mode: Optional[str] = None,
    custom_week_start: Optional[str] = None,
    override_to: Optional[str] = None,
    is_test: bool = False,
    custom_subject: Optional[str] = None,
    custom_html: Optional[str] = None,
    custom_plain_text: Optional[str] = None,
    db_path: str = DB_PATH,
) -> Dict[str, Any]:
    """
    Generates the weekly report package (Recap Mingguan + Device Storage PNGs)
    and transmits it over SMTP. Supports direct edited HTML/subject from Preview editor.
    """
    cfg = settings if settings is not None else get_settings(db_path)
    pkg = build_weekly_email_package(
        settings=cfg,
        week_mode=week_mode,
        custom_week_start=custom_week_start,
        db_path=db_path,
    )

    to_list = parse_email_list(override_to) if override_to else list(pkg["to_list"])
    cc_list = [] if override_to else list(pkg["cc_list"])
    bcc_list = [] if override_to else list(pkg["bcc_list"])

    if not to_list:
        return {
            "ok": False,
            "status": "Alamat email penerima (To) belum diisi.",
            "subject": pkg["subject"],
            "period_title": pkg["period_title"],
        }

    from_addr = str(cfg.get("email_from_address") or cfg.get("email_smtp_user") or "").strip()
    if not from_addr or "@" not in from_addr:
        return {
            "ok": False,
            "status": "Alamat Email Pengirim (From / SMTP Username) belum valid.",
            "subject": pkg["subject"],
            "period_title": pkg["period_title"],
        }
    from_name = str(cfg.get("email_from_name") or "TCI CCTV Monitor").strip()
    eff_subject = (custom_subject or "").strip() or pkg["subject"]
    subject = f"[TEST] {eff_subject}" if is_test else eff_subject

    eff_html = pkg["html_email"]
    if custom_html and str(custom_html).strip():
        body_inner = str(custom_html).strip()
        # Strip editor-only attributes cleanly
        body_inner = re.sub(r'\s+contenteditable="[^"]*"', "", body_inner, flags=re.IGNORECASE)
        body_inner = re.sub(r'\s+data-email-field="[^"]*"', "", body_inner, flags=re.IGNORECASE)
        body_inner = re.sub(r'\s+data-tci-cid="[^"]*"', "", body_inner, flags=re.IGNORECASE)
        if "<html" not in body_inner.lower():
            eff_html = (
                '<!DOCTYPE html><html><body style="margin:0;padding:16px;background:#ffffff;color:#111827;'
                "font-family:'Segoe UI',Arial,sans-serif;font-size:13.5px;line-height:1.55;\">"
                + body_inner
                + "</body></html>"
            )
        else:
            eff_html = body_inner

    eff_plain = (custom_plain_text or "").strip() or pkg["plain_text"]

    # Outer multipart/mixed so both inline CID images AND downloadable PNG files work cleanly
    msg_root = MIMEMultipart("mixed")
    msg_root["Subject"] = str(Header(subject, "utf-8"))
    msg_root["From"] = formataddr((str(Header(from_name, "utf-8")), from_addr))
    msg_root["To"] = ", ".join(to_list)
    if cc_list:
        msg_root["Cc"] = ", ".join(cc_list)
    msg_root["Date"] = formatdate(localtime=True)
    domain_part = from_addr.split("@", 1)[1] if "@" in from_addr else "tci.local"
    msg_root["Message-ID"] = make_msgid(domain=domain_part)

    msg_related = MIMEMultipart("related")
    msg_alt = MIMEMultipart("alternative")
    msg_alt.attach(MIMEText(eff_plain, "plain", "utf-8"))
    msg_alt.attach(MIMEText(eff_html, "html", "utf-8"))
    msg_related.attach(msg_alt)

    # Inline CID images for email body
    recap_subtype = "jpeg" if "jpeg" in (pkg.get("recap_mime") or "") else "png"
    storage_subtype = "jpeg" if "jpeg" in (pkg.get("storage_mime") or "") else "png"

    if pkg["include_recap"]:
        inline_recap = MIMEImage(pkg["recap_png_bytes"], _subtype=recap_subtype)
        inline_recap.add_header("Content-ID", "<recap_mingguan_img>")
        inline_recap.add_header("Content-Disposition", "inline", filename=pkg["recap_filename"])
        msg_related.attach(inline_recap)

    if pkg["include_storage"]:
        inline_storage = MIMEImage(pkg["storage_png_bytes"], _subtype=storage_subtype)
        inline_storage.add_header("Content-ID", "<device_storage_img>")
        inline_storage.add_header("Content-Disposition", "inline", filename=pkg["storage_filename"])
        msg_related.attach(inline_storage)

    msg_root.attach(msg_related)

    sent_attachment_names: List[str] = []

    # Explicit downloadable PNG/JPG SS attachments (matches manual screenshot attachment workflow)
    if pkg["attach_png_files"]:
        if pkg["include_recap"]:
            att_recap = MIMEImage(pkg["recap_png_bytes"], _subtype=recap_subtype)
            att_recap.add_header("Content-Disposition", "attachment", filename=pkg["recap_filename"])
            msg_root.attach(att_recap)
            sent_attachment_names.append(pkg["recap_filename"])
        if pkg["include_storage"]:
            att_storage = MIMEImage(pkg["storage_png_bytes"], _subtype=storage_subtype)
            att_storage.add_header("Content-Disposition", "attachment", filename=pkg["storage_filename"])
            msg_root.attach(att_storage)
            sent_attachment_names.append(pkg["storage_filename"])

    # Custom uploaded file attachments (JPG, PNG, DOCX, Excel, PPTX)
    for custom_item in pkg.get("custom_attachments") or []:
        cid = custom_item.get("id")
        if not cid:
            continue
        try:
            c_fname, c_mime, c_bytes = read_custom_email_attachment(cid, db_path=db_path)
            if "/" in c_mime:
                maintype, subtype = c_mime.split("/", 1)
            else:
                maintype, subtype = "application", "octet-stream"
            part = MIMEBase(maintype, subtype)
            part.set_payload(c_bytes)
            encoders.encode_base64(part)
            part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", c_fname))
            msg_root.attach(part)
            sent_attachment_names.append(c_fname)
        except Exception as exc:
            logger.warning("Gagal melampirkan file custom %s: %s", cid, exc)

    all_recipients = to_list + cc_list + bcc_list
    try:
        client = _open_smtp_client(cfg, timeout=30)
        try:
            client.sendmail(from_addr, all_recipients, msg_root.as_string())
        finally:
            try:
                client.quit()
            except Exception:
                pass
        recip_info = f"To: {', '.join(to_list)}" + (f" | CC: {', '.join(cc_list)}" if cc_list else "")
        att_info = f" | {len(sent_attachment_names)} lampiran" if sent_attachment_names else ""
        return {
            "ok": True,
            "status": f"Email laporan mingguan berhasil dikirim ({recip_info}{att_info}).",
            "subject": subject,
            "period_title": pkg["period_title"],
            "recipients": all_recipients,
            "attachments": sent_attachment_names,
        }
    except smtplib.SMTPAuthenticationError as exc:
        host_s = str(cfg.get("email_smtp_host") or "")
        u_clean, _, p_meta = _clean_smtp_credentials(
            host_s,
            str(cfg.get("email_smtp_user") or ""),
            str(cfg.get("email_smtp_password") or ""),
        )
        return {
            "ok": False,
            "status": _format_smtp_auth_error(host_s, exc, username=u_clean, pw_meta=p_meta),
            "subject": subject,
            "period_title": pkg["period_title"],
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": f"Gagal kirim email via SMTP: {exc}",
            "subject": subject,
            "period_title": pkg["period_title"],
        }
