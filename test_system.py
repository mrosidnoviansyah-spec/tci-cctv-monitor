"""
End-to-end synchronous verification tests for TCI All-Branch CCTV Automated Monitor.
Runs in < 2 seconds without needing external network or asyncio loopback sockets.
"""

from __future__ import annotations

import os
import shutil

from app import (
    BASE_DIR,
    MASK,
    STATIC_DIR,
    dispatch_api_request,
    is_request_authenticated,
    make_auth_token,
    parse_channels_input,
)
from checkers import (
    parse_hikvision_isapi_analog_xml,
    parse_hikvision_isapi_input_proxy_xml,
    smart_auto_match_and_apply,
)
from database import apply_branch_scan_result, get_recent_logs, init_db, record_check_log
from report_formatter import build_daily_report


SAMPLE_ISAPI_IP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<InputProxyChannelStatusList version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
    <InputProxyChannelStatus>
        <id>1</id>
        <online>true</online>
    </InputProxyChannelStatus>
    <InputProxyChannelStatus>
        <id>2</id>
        <online>false</online>
    </InputProxyChannelStatus>
    <InputProxyChannelStatus>
        <id>3</id>
        <online>true</online>
    </InputProxyChannelStatus>
</InputProxyChannelStatusList>
"""

SAMPLE_ISAPI_ANALOG_XML = """<?xml version="1.0" encoding="UTF-8"?>
<VideoInputChannelList version="2.0" xmlns="http://www.hikvision.com/ver20/XMLSchema">
    <VideoInputChannel>
        <id>1</id>
        <videoInputEnabled>true</videoInputEnabled>
        <resDesc>1920*1080P@25fps</resDesc>
    </VideoInputChannel>
    <VideoInputChannel>
        <id>2</id>
        <videoInputEnabled>true</videoInputEnabled>
        <resDesc>NO VIDEO</resDesc>
    </VideoInputChannel>
</VideoInputChannelList>
"""


def run_tests() -> None:
    print("[1/5] Menguji parser rentang channel NVR...")
    assert parse_channels_input("1-5, 7, 10-12") == [1, 2, 3, 4, 5, 7, 10, 11, 12]

    print("[2/5] Menguji parser XML Hikvision ISAPI (IP NVR & Analog DVR)...")
    ip_parsed = parse_hikvision_isapi_input_proxy_xml(SAMPLE_ISAPI_IP_XML)
    assert ip_parsed == {1: True, 2: False, 3: True}, f"Unexpected IP XML: {ip_parsed}"

    an_parsed = parse_hikvision_isapi_analog_xml(SAMPLE_ISAPI_ANALOG_XML)
    assert an_parsed == {1: True, 2: False}, f"Unexpected Analog XML: {an_parsed}"

    tmpdir = os.path.join(BASE_DIR, "data", "_test_tmp")
    if os.path.exists(tmpdir):
        shutil.rmtree(tmpdir, ignore_errors=True)
    os.makedirs(tmpdir, exist_ok=True)

    try:
        test_db = os.path.join(tmpdir, "test_tci.db")
        init_db(test_db)

        print("[3/5] Memverifikasi baseline data 14 lokasi TCI & format Defect List (09-12-2026)...")
        rep_day1 = build_daily_report(report_date="2026-12-09", db_path=test_db)
        s1 = rep_day1["summary"]
        assert s1["total_branches"] == 14
        assert s1["total_cameras"] == 280
        assert s1["temuan_count"] == 4
        assert s1["pending_count"] == 33
        assert s1["total_offline"] == 37
        assert s1["total_online"] == 243
        assert s1["selesai_count"] == 1

        txt1 = rep_day1["report_text"]
        assert "Rabu, 09 Desember 2026" in txt1
        assert "-PLB Gresik (27 Camera) :\nON: 23\nOFF: 4" in txt1
        assert "-Gudang Umum Gresik (7 Camera) :\nON: 4\nOFF: 3" in txt1
        assert "PKR (14 Camera) :\nON: 12\nOFF: 2" in txt1

        print("[4/5] Menguji perpindahan status otomatis hari berikutnya (TEMUAN -> PENDING -> SELESAI)...")
        gresik_scan = {ch: True for ch in range(1, 28)}
        gresik_scan[11] = False
        gresik_scan[14] = False
        gresik_scan[26] = False
        gresik_scan[25] = True  # Pending sejak 28-10-2026 kini kembali ONLINE -> masuk SELESAI!
        apply_branch_scan_result(
            "plb_gresik", gresik_scan, report_date="2026-12-10", db_path=test_db
        )

        morowali_scan = {ch: True for ch in range(1, 23)}
        morowali_scan[2] = False  # Kamera baru mati hari ini -> masuk TEMUAN!
        apply_branch_scan_result(
            "morowali", morowali_scan, report_date="2026-12-10", db_path=test_db
        )

        rep_day2 = build_daily_report(report_date="2026-12-10", db_path=test_db)
        txt2 = rep_day2["report_text"]
        assert "Kamis, 10 Desember 2026" in txt2
        assert "-MOROWALI\ncam2 (camera offline)(10-12-2026)" in txt2
        assert "cam11 (camera offline)(09-12-2026)" in txt2
        assert "-PLB GRESIK\ncam25 (camera online)(10-12-2026)" in txt2

        print("[5/5] Menguji endpoint API Dashboard, Update Kamera, Pengaturan & Push Agent...")
        assert os.path.isfile(os.path.join(STATIC_DIR, "index.html"))

        st_dash, dash_data = dispatch_api_request(
            "GET", "/api/dashboard", {"date": ["2026-12-10"]}, {}, {}, db_path=test_db
        )
        assert st_dash == 200
        assert dash_data["report"]["summary"]["total_cameras"] == 280

        st_push, push_data = dispatch_api_request(
            "POST",
            "/api/agent/push",
            {},
            {"X-Agent-Key": "tci-cctv-secret-2026"},
            {
                "branch_id": "balikpapan",
                "nvr_online": True,
                "channels": {str(i): (i != 5) for i in range(1, 11)},
            },
            db_path=test_db,
        )
        assert st_push == 200 and push_data["ok"] is True

        st_cam, cam_data = dispatch_api_request(
            "POST",
            "/api/cameras/update",
            {},
            {},
            {
                "branch_id": "balikpapan",
                "cam_num": 5,
                "is_online": True,
                "note": "Kabel LAN sudah diganti",
            },
            db_path=test_db,
        )
        assert st_cam == 200 and cam_data["ok"] is True

        st_chk, chk_data = dispatch_api_request(
            "POST",
            "/api/check",
            {},
            {},
            {"send_wa": False, "report_date": "2026-12-10"},
            db_path=test_db,
        )
        assert st_chk == 200 and chk_data["ok"] is True

        # Verify secret masking & external tunnel login protection
        dispatch_api_request(
            "POST",
            "/api/settings",
            {},
            {},
            {"fonnte_token": "SUPER_SECRET_TOKEN", "team_access_code": "tci2026"},
            db_path=test_db,
        )
        _, safe_s = dispatch_api_request("GET", "/api/settings", {}, {}, {}, db_path=test_db)
        assert safe_s["settings"]["fonnte_token"] == MASK
        # Cloudflare tunnel request without cookie MUST be rejected
        assert not is_request_authenticated(
            "127.0.0.1",
            {"Host": "demo.trycloudflare.com", "Cf-Connecting-Ip": "203.0.113.5"},
            db_path=test_db,
        )
        # Cloudflare tunnel request WITH valid signed cookie MUST succeed
        valid_tok = make_auth_token("tci2026")
        assert is_request_authenticated(
            "127.0.0.1",
            {
                "Host": "demo.trycloudflare.com",
                "Cf-Connecting-Ip": "203.0.113.5",
                "Cookie": f"tci_session={valid_tok}",
            },
            db_path=test_db,
        )

        # Test 1-Account Smart Auto-Match across multiple discovered NVRs (without manual SN typing!)
        mock_inventory = {
            "SN_GRESIK_01": {
                "serial": "SN_GRESIK_01",
                "name": "NVR PLB GRESIK",
                "type": "DS-7732NI-K4",
                "nvr_online": True,
                "channels": {i: (i not in (11, 14, 26)) for i in range(1, 33)},
                "shown_channels": list(range(1, 28)),
                "all_channels": list(range(1, 33)),
                "camera_names_sample": ["Gate Gresik", "Gudang PLB"],
            },
            "SN_GENERIC_32": {
                # Generic Hikvision model name! Should still auto-match PLB MARUNDA MAKMUR via 12-camera offline pattern!
                "serial": "SN_GENERIC_32",
                "name": "DS-7732NI-K4(SN_GENERIC_32)",
                "type": "DS-7732NI-K4",
                "nvr_online": True,
                "channels": {
                    i: (i not in (4, 6, 11, 17, 19, 20, 24, 25, 29, 30, 31, 32))
                    for i in range(1, 33)
                },
                "shown_channels": list(range(1, 33)),
                "all_channels": list(range(1, 33)),
                "camera_names_sample": ["Camera 01"],
            },
            "SN_MORO_01": {
                "serial": "SN_MORO_01",
                "name": "CCTV MOROWALI",
                "type": "DS-7732NI-I4",
                "nvr_online": True,
                "channels": {i: True for i in range(1, 23)},
                "shown_channels": list(range(1, 23)),
                "all_channels": list(range(1, 23)),
                "camera_names_sample": ["Morowali Yard"],
            },
        }
        auto_res = smart_auto_match_and_apply(
            mock_inventory, apply_to_db=True, report_date="2026-12-10", db_path=test_db
        )
        assert auto_res["matched_count"] == 3, f"Expected 3 auto-matches, got {auto_res}"
        paired_map = {p["branch_id"]: p["device_serial"] for p in auto_res["pairings"]}
        assert paired_map["plb_gresik"] == "SN_GRESIK_01"
        assert paired_map["plb_marunda_makmur"] == "SN_GENERIC_32"
        assert paired_map["morowali"] == "SN_MORO_01"

        print("[6/6] Menguji endpoint Recap Persentase Mingguan & Snapshot Harian...")
        st_wk, resp_wk = dispatch_api_request(
            "GET", "/api/weekly", {"week_start": ["2026-12-07"]}, {}, {}, db_path=test_db
        )
        assert st_wk == 200 and resp_wk["ok"] is True
        assert resp_wk["week_start"] == "2026-12-07"
        assert resp_wk["week_end"] == "2026-12-13"
        assert len(resp_wk["days"]) == 7
        assert len(resp_wk["rows"]) == 14
        row_tpp = next(r for r in resp_wk["rows"] if r["branch_id"] == "tpp_jkt_denpasar")
        assert row_tpp["daily"]["2026-12-07"]["percentage_int"] == 69
        assert row_tpp["is_below_target"] is True

        st_up, resp_up = dispatch_api_request(
            "POST",
            "/api/weekly/snapshot",
            {},
            {},
            {
                "branch_id": "morowali",
                "snapshot_date": "2026-12-08",
                "online_cameras": 20,
                "total_cameras": 22,
                "week_start": "2026-12-07",
            },
            db_path=test_db,
        )
        assert st_up == 200 and resp_up["ok"] is True
        assert resp_up["snapshot"]["percentage"] == 90.9
        row_moro = next(
            r for r in resp_up["weekly"]["rows"] if r["branch_id"] == "morowali"
        )
        assert row_moro["daily"]["2026-12-08"]["online"] == 20

        # Test unarchived past date before clicking Check -> honest notice
        st_dec1_pre, dec1_pre = dispatch_api_request(
            "GET", "/api/dashboard", {"date": ["2026-12-01"]}, {}, {}, db_path=test_db
        )
        assert st_dec1_pre == 200 and dec1_pre["has_archive"] is False
        assert "BELUM DIGENERATE" in dec1_pre["report"]["report_text"]

        # Clicking "Cek Semua Cabang (01-12-2026)" MUST auto-generate Preview Defect List without WA import!
        st_d1chk, d1chk = dispatch_api_request(
            "POST", "/api/check", {}, {}, {"report_date": "2026-12-01"}, db_path=test_db
        )
        assert st_d1chk == 200 and d1chk["ok"] is True and d1chk["mode"] == "historical_generated"
        assert "Selasa, 01 Desember 2026" in d1chk["report"]["report_text"]
        assert d1chk["report"]["summary"]["total_offline"] > 0
        assert d1chk["weekly"]["overall_average_pct"] is not None

        # Editing a camera on 2026-12-01 must NOT corrupt today's live state
        st_ed1, ed1 = dispatch_api_request(
            "POST",
            "/api/cameras/update",
            {},
            {},
            {
                "branch_id": "morowali",
                "cam_num": 1,
                "is_online": False,
                "offline_since": "2026-12-01",
                "report_date": "2026-12-01",
            },
            db_path=test_db,
        )
        assert st_ed1 == 200 and ed1["ok"] is True
        _, d1_after = dispatch_api_request(
            "GET", "/api/dashboard", {"date": ["2026-12-01"]}, {}, {}, db_path=test_db
        )
        moro_d1 = next(b for b in d1_after["branches"] if b["id"] == "morowali")
        assert moro_d1["offline_count"] == 1
        _, today_after = dispatch_api_request(
            "GET", "/api/dashboard", {"date": ["2026-12-10"]}, {}, {}, db_path=test_db
        )
        moro_today = next(b for b in today_after["branches"] if b["id"] == "morowali")
        assert next(c for c in moro_today["cameras"] if c["cam_num"] == 1)["is_online"] == 1

        # Optional WA report import still works cleanly for any past date!
        sample_wa_sep = """Selamat Pagi
Berikut Defect List CCTV TCI All Branch
Rabu, 30 September 2026

TEMUAN :
-PLB JKT JL DENPASAR
cam13 (camera offline)(30-09-2026)

CCTV PENDING :
-TPP JKT JL DENPASAR
cam2 (camera offline)(15-09-2026)
cam3 (camera offline)(20-09-2026)

SELESAI :
-NIHIL-
"""
        st_imp, imp_res = dispatch_api_request(
            "POST",
            "/api/archive/import-report",
            {},
            {},
            {"report_text": sample_wa_sep},
            db_path=test_db,
        )
        assert st_imp == 200 and imp_res["ok"] is True
        assert imp_res["selected_date"] == "2026-09-30"
        assert imp_res["imported"]["temuan_count"] == 1
        assert imp_res["imported"]["pending_count"] == 2

        st_fchk, fchk = dispatch_api_request(
            "POST", "/api/check", {}, {}, {"report_date": "2099-01-01"}, db_path=test_db
        )
        assert st_fchk == 400 and fchk["ok"] is False

        # Test clearing all weekly percentage snapshots for a week + single cell delete
        st_del1, del1 = dispatch_api_request(
            "POST",
            "/api/weekly/snapshot",
            {},
            {},
            {
                "branch_id": "morowali",
                "snapshot_date": "2026-12-08",
                "week_start": "2026-12-07",
                "delete": True,
            },
            db_path=test_db,
        )
        assert st_del1 == 200 and del1["ok"] is True
        moro_del = next(r for r in del1["weekly"]["rows"] if r["branch_id"] == "morowali")
        assert moro_del["daily"]["2026-12-08"] is None

        # Test clearing a single date across ALL 14 branches (scope='date'), preserving other days
        st_clr_dt, clr_dt = dispatch_api_request(
            "POST",
            "/api/weekly/clear",
            {},
            {},
            {"scope": "date", "target_date": "2026-12-07", "week_start": "2026-12-07"},
            db_path=test_db,
        )
        assert st_clr_dt == 200 and clr_dt["ok"] is True
        assert clr_dt["cleared"]["deleted_snapshots"] == 14
        assert all(r["daily"]["2026-12-07"] is None for r in clr_dt["weekly"]["rows"])
        assert any(r["daily"]["2026-12-09"] is not None for r in clr_dt["weekly"]["rows"])

        st_clr, clr = dispatch_api_request(
            "POST",
            "/api/weekly/clear",
            {},
            {},
            {"week_start": "2026-12-07", "clear_all": False},
            db_path=test_db,
        )
        assert st_clr == 200 and clr["ok"] is True
        assert clr["cleared"]["deleted_snapshots"] > 0
        assert clr["weekly"]["overall_average_pct"] is None
        assert all(r["average_pct"] is None for r in clr["weekly"]["rows"])

        # Test Device Storage endpoints & TCI estimation formula
        st_su, su_res = dispatch_api_request(
            "POST",
            "/api/storage/update",
            {},
            {},
            {
                "branch_id": "plb_jkt_denpasar",
                "storage_text": "10TB + 2TB + 16TB + 16TB",
                "camera_count": 32,
                "actual_days": 215,
            },
            db_path=test_db,
        )
        assert st_su == 200 and su_res["ok"] is True
        assert su_res["saved"]["total_tb"] == 44.0
        assert su_res["saved"]["hdd_count"] == 4
        assert su_res["saved"]["estimated_days"] == 123
        st_sg, sg_res = dispatch_api_request("GET", "/api/storage", {}, {}, {}, db_path=test_db)
        assert st_sg == 200 and sg_res["ok"] is True and sg_res["summary"]["total_storage_tb"] == 44.0

        print("[7/7] Menguji generator Email Mingguan (Rabu), PNG SS Recap & Device Storage, serta sensor password SMTP...")
        st_es, es_res = dispatch_api_request(
            "POST",
            "/api/settings",
            {},
            {},
            {
                "email_weekly_enabled": True,
                "email_schedule_day": "wednesday",
                "email_schedule_time": "08:30",
                "email_smtp_host": "mail.transcon.id",
                "email_smtp_port": 587,
                "email_smtp_user": "moch.rosid@transcon.id",
                "email_smtp_password": "secret-smtp-password-123",
                "email_to": "ng@transconindonesia.com",
                "email_cc": "ariffaahmad@transcon.id",
            },
            db_path=test_db,
        )
        assert st_es == 200 and es_res["ok"] is True
        assert es_res["settings"]["email_smtp_password"] == MASK
        assert es_res["settings"]["email_schedule_day"] == "wednesday"

        # Preserving masked SMTP password when saving other fields
        st_es2, es_res2 = dispatch_api_request(
            "POST",
            "/api/settings",
            {},
            {},
            {"email_smtp_password": MASK, "email_schedule_time": "09:00"},
            db_path=test_db,
        )
        assert st_es2 == 200 and es_res2["settings"]["email_smtp_password"] == MASK

        st_ep, ep_res = dispatch_api_request(
            "GET",
            "/api/email/preview",
            {"week_mode": ["current_week"]},
            {},
            {},
            db_path=test_db,
        )
        assert st_ep == 200 and ep_res["ok"] is True
        assert "REPORT PERFORMA CCTV" in ep_res["subject"]
        assert len(ep_res["recap_png_b64"]) > 1000
        assert len(ep_res["storage_png_b64"]) > 1000
        assert "data:image/png;base64," in ep_res["html_preview"]
        assert ep_res["to_list"] == ["ng@transconindonesia.com"]
        assert ep_res["cc_list"] == ["ariffaahmad@transcon.id"]

        # Verify check_logs single delete & clear all
        lid1 = record_check_log("Test 1", s1, wa_sent=True, wa_status="OK", db_path=test_db)
        lid2 = record_check_log("Test 2", s1, wa_sent=False, wa_status="", db_path=test_db)
        assert len(get_recent_logs(limit=10, db_path=test_db)) == 2

        st_ld1, ld1_res = dispatch_api_request(
            "POST", "/api/logs/delete", {}, {}, {"id": lid1}, db_path=test_db
        )
        assert st_ld1 == 200 and ld1_res["ok"] is True and ld1_res["deleted"] == 1
        assert [r["id"] for r in ld1_res["logs"]] == [lid2]

        st_ld_miss, _ = dispatch_api_request(
            "POST", "/api/logs/delete", {}, {}, {"id": lid1}, db_path=test_db
        )
        assert st_ld_miss == 404

        st_ld_all, ld_all_res = dispatch_api_request(
            "POST", "/api/logs/delete", {}, {}, {"clear_all": True}, db_path=test_db
        )
        assert st_ld_all == 200 and ld_all_res["ok"] is True and ld_all_res["deleted"] == 1
        assert ld_all_res["logs"] == []

        # Initialize the main production DB so it's ready immediately on first launch
        init_db()

    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    print("\nSEMUA PENGUJIAN (7/7) LULUS 100%!")


if __name__ == "__main__":
    run_tests()
