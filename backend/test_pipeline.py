"""Pytest unit and FastAPI endpoint verification for PhoText Local."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime
from pathlib import Path

import cv2
import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from auto_renderer import process_image_headless
from automation import AutomationManager
from cv_pipeline import (
    _cluster_region_font_sizes,
    _refine_line_from_otsu,
    analyze_and_inpaint_region,
    detect_text_regions,
    ensure_sample_plate,
    wcag_contrast,
)
from main import app
from smart_fields import build_smart_field_plan
from telegram_bot import TelegramBotController

client = TestClient(app)


def test_wcag_contrast_bounds() -> None:
    assert wcag_contrast((0, 0, 0), (255, 255, 255)) == 21.0
    assert wcag_contrast((120, 120, 120), (120, 120, 120)) == 1.0


def test_sample_plate_ocr_and_polarity_inpaint() -> None:
    path: Path = ensure_sample_plate()
    assert path.exists()
    img = cv2.imread(str(path))
    assert img is not None

    regions = detect_text_regions(img)
    assert len(regions) >= 4, f"Expected >= 4 OCR regions, got {len(regions)}"

    # Verify RapidOCR space reconstruction across all lines
    texts = [r["text"] for r in regions]
    assert any("ATELIER PROOF 04" in t for t in texts), f"Missing spaces in {texts}"
    assert any("AUTUMN EXHIBITION" in t for t in texts), f"Missing spaces in {texts}"
    assert any("240 GSM COTTON EDITION" in t for t in texts), f"Missing spaces in {texts}"

    # Verify both dark-on-gradient and white-on-dark banner regions work cleanly
    gradient_region = next(r for r in regions if "AUTUMN" in r["text"].upper())
    assert gradient_region["inferredFontWeight"] == "bold"
    regular_region = next(r for r in regions if "COTTON" in r["text"].upper())
    assert regular_region["inferredFontWeight"] == "normal"

    res_grad = analyze_and_inpaint_region(
        img,
        x=gradient_region["x"],
        y=gradient_region["y"],
        width=gradient_region["width"],
        height=gradient_region["height"],
        angle=gradient_region["angle"],
    )
    assert set(res_grad["candidates"].keys()) == {
        "solid_fill",
        "stroke_telea",
        "full_telea",
        "navier_stokes",
    }
    assert res_grad["contrastRatio"] > 4.5
    assert res_grad["recommendedMode"] in ("solid_fill", "stroke_telea")
    assert res_grad["inkBounds"]["height"] <= res_grad["tightBounds"]["height"]
    assert 0.05 < res_grad["inkDensity"] < 0.95
    assert res_grad["inferredWeightNumeric"] in (400, 500, 600, 700)

    dark_region = next(r for r in regions if "MILAN" in r["text"].upper() or "OCTOBER" in r["text"].upper())
    res_dark = analyze_and_inpaint_region(
        img,
        x=dark_region["x"],
        y=dark_region["y"],
        width=dark_region["width"],
        height=dark_region["height"],
        angle=dark_region["angle"],
    )
    # Light text on dark slate banner must identify light fg (>180) and dark bg (<60)
    fg_rgb = res_dark["fgColors"][0]["rgb"]
    bg_rgb = res_dark["bgColors"][0]["rgb"]
    assert sum(fg_rgb) / 3 > 180, f"Expected light ink RGB, got {fg_rgb}"
    assert sum(bg_rgb) / 3 < 60, f"Expected dark substrate RGB, got {bg_rgb}"


def test_fastapi_endpoints() -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["offlineReady"] is True

    ocr_resp = client.post("/api/ocr", data={"use_sample": "true", "provider": "local"})
    assert ocr_resp.status_code == 200
    body = ocr_resp.json()
    assert body["width"] == 960
    assert body["height"] == 720
    assert len(body["regions"]) >= 4

    first = body["regions"][0]
    analyze_resp = client.post(
        "/api/region/analyze",
        json={
            "useSample": True,
            "x": first["x"],
            "y": first["y"],
            "width": first["width"],
            "height": first["height"],
            "angle": first["angle"],
        },
    )
    assert analyze_resp.status_code == 200
    payload = analyze_resp.json()
    assert payload["candidates"]["stroke_telea"].startswith("data:image/png;base64,")

    # Verify custom uploaded image & invalid base64 boundary handling
    synthetic = np.full((120, 260, 3), 245, dtype=np.uint8)
    cv2.putText(synthetic, "TEST", (30, 75), cv2.FONT_HERSHEY_SIMPLEX, 1.8, (15, 23, 42), 3)
    ok, png = cv2.imencode(".png", synthetic)
    assert ok
    b64_str = base64.b64encode(png.tobytes()).decode("ascii")
    custom_analyze = client.post(
        "/api/region/analyze",
        json={"imageBase64": b64_str, "x": 24, "y": 25, "width": 160, "height": 65},
    )
    assert custom_analyze.status_code == 200

    bad_req = client.post("/api/region/analyze", json={"imageBase64": "!!!not-base64!!!", "x": 0, "y": 0, "width": 10, "height": 10})
    assert bad_req.status_code == 400


def test_tight_bounds_isolates_adjacent_lines_and_preserves_core_color() -> None:
    canvas = np.full((140, 420, 3), 252, dtype=np.uint8)
    # Render two tight lines only ~6px apart in uniform dark-gray ink (#242424)
    cv2.putText(canvas, "LINE ONE TOP", (24, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (36, 36, 36), 2, cv2.LINE_AA)
    cv2.putText(canvas, "on 15-12-26", (24, 78), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (36, 36, 36), 2, cv2.LINE_AA)

    res = analyze_and_inpaint_region(canvas, x=22, y=55, width=210, height=28, angle=0.0, text="on 15-12-26")
    assert res["tightBounds"]["y"] >= 54, f"Bled into top line: {res['tightBounds']}"
    assert res["tightBounds"]["height"] <= 30, f"Height inflated: {res['tightBounds']}"

    r, g, b = res["fgColors"][0]["rgb"]
    assert abs(r - 36) <= 14 and abs(g - 36) <= 14 and abs(b - 36) <= 14, f"AA halo skewed core color: {(r, g, b)}"


def test_otsu_case_normalization_and_size_clustering() -> None:
    # Render uppercase 'XXXX5610 is ok' and feed OCR word_chars with mixed wrong-case 'xXxx'
    canvas = np.full((80, 340, 3), 255, dtype=np.uint8)
    word_chars = list("xXxx5610isa")
    word_boxes = []
    x_cursor = 20
    for idx, ch in enumerate(word_chars):
        is_lower_run = idx >= 8
        glyph = ch.upper() if not is_lower_run else ch
        scale = 0.9 if not is_lower_run else 0.72
        (gw, _), _ = cv2.getTextSize(glyph, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
        cv2.putText(canvas, glyph, (x_cursor, 52), cv2.FONT_HERSHEY_SIMPLEX, scale, (20, 20, 20), 2)
        word_boxes.append(
            [[x_cursor, 24], [x_cursor + gw, 24], [x_cursor + gw, 56], [x_cursor, 56]]
        )
        x_cursor += gw + (14 if idx in (7, 9) else 2)

    pts = [[18, 22], [x_cursor + 8, 22], [x_cursor + 8, 58], [18, 58]]
    normalized, cap_h, low_h = _refine_line_from_otsu(
        canvas, pts, "".join(word_chars), word_boxes, word_chars, 0.0
    )
    assert normalized.startswith("XXXX5610"), f"Expected normalized uppercase prefix, got {normalized!r}"
    assert "is a" in normalized, f"Expected lowercase tail 'is a', got {normalized!r}"
    assert cap_h is not None and low_h is not None and cap_h > low_h

    # Verify sibling paragraph lines unify cleanly while distinct headings stay separate
    mock_regions = [
        {"text": "Dear Customer, Your line", "inferredFontSize": 31.2, "inferredFontWeight": "normal", "capHeight": 22.0},
        {"text": "XXXXXXXX5610 is credited by Rs", "inferredFontSize": 32.3, "inferredFontWeight": "normal", "capHeight": 23.0},
        {"text": "HERO DISPLAY TITLE", "inferredFontSize": 56.0, "inferredFontWeight": "bold", "capHeight": 40.0},
    ]
    _cluster_region_font_sizes(mock_regions)
    assert mock_regions[0]["inferredFontSize"] == mock_regions[1]["inferredFontSize"] == 32.3
    assert mock_regions[0]["sizeGroupId"] == mock_regions[1]["sizeGroupId"]
    assert mock_regions[2]["sizeGroupId"] != mock_regions[0]["sizeGroupId"]
    assert mock_regions[2]["inferredFontSize"] == 56.0


def test_python_smart_fields_and_headless_render(tmp_path: Path) -> None:
    # Parity test for 12h consistency + amount exclusions
    regions = [
        {"id": "r0", "text": "11:43:56"},
        {"id": "r1", "text": "$4GII"},
        {"id": "r2", "text": "11:43:56 am"},
        {"id": "r3", "text": "with Rs.12574.80"},
        {"id": "r4", "text": "15-12-2026 11:43:56"},
    ]
    now = datetime(2026, 12, 17, 17, 5, 22)
    plan = build_smart_field_plan(regions, now=now)
    assert plan["clockMode"] == "12h"
    assert plan["updates"]["r0"] == "05:05:22"
    assert plan["updates"]["r2"] == "05:05:22 pm"
    assert plan["updates"]["r4"] == "17-12-2026 05:05:22"
    assert "r1" not in plan["updates"]
    assert len(plan["amounts"]) == 1
    assert len(plan["amounts"][0]["current"]) == len("12574.80")

    # End-to-end headless Pillow render using crisp Arial/Roboto-sized receipt plate
    receipt = np.full((260, 520, 3), 250, dtype=np.uint8)
    cv2.putText(receipt, "11:43:56 am", (40, 65), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (25, 25, 25), 2, cv2.LINE_AA)
    cv2.putText(receipt, "Rs.12574.80", (40, 130), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (25, 25, 25), 2, cv2.LINE_AA)
    cv2.putText(receipt, "15-12-2026 11:43:56", (40, 195), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (25, 25, 25), 2, cv2.LINE_AA)
    ok, buf = cv2.imencode(".png", receipt)
    assert ok

    out = process_image_headless(buf.tobytes(), now=now)
    assert out["pngBytes"][:8] == b"\x89PNG\r\n\x1a\n"
    assert out["updatedCount"] >= 2

    # Account Records regression: ₹ prefix recovery across negative/positive amounts + degraded small time OCR
    from PIL import Image, ImageDraw, ImageFont

    card = Image.new("RGB", (1178, 937), (255, 255, 255))
    cd = ImageDraw.Draw(card)
    f_big = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 38)
    f_sub = ImageFont.truetype("C:/Windows/Fonts/segoeuib.ttf", 25)
    f_small = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 14)
    cd.text((220, 415), "-₹35,947.00", fill=(210, 48, 47), font=f_big)
    cd.text((220, 560), "17 Dec 2026 at 11:09 AM", fill=(155, 160, 170), font=f_small)
    cd.text((120, 680), "₹35,947.00", fill=(31, 41, 55), font=f_sub)
    cd.text((380, 680), "-₹3,594.70", fill=(210, 48, 47), font=f_sub)
    cd.text((640, 680), "₹32,352.30", fill=(34, 139, 94), font=f_sub)
    # Control plain number without ₹ must NOT get a fake ₹ added
    cd.text((220, 800), "232,352.30", fill=(31, 41, 55), font=f_sub)
    card_bgr = cv2.cvtColor(np.array(card), cv2.COLOR_RGB2BGR)
    ok_jpg, card_jpg = cv2.imencode(".jpg", card_bgr, [cv2.IMWRITE_JPEG_QUALITY, 82])
    assert ok_jpg

    card_out = process_image_headless(card_jpg.tobytes(), now=datetime(2026, 12, 17, 23, 5, 19))
    card_updates = list(card_out["plan"]["updates"].values())
    rupee_updates = [u for u in card_updates if "₹" in u]
    assert len(rupee_updates) == 4, f"Expected all 4 ₹ amounts recovered, got {card_updates}"
    assert any(u.startswith("-₹") and "." in u for u in rupee_updates)
    assert any("11:05 PM" in u for u in card_updates), f"Missing updated 12h time in {card_updates}"
    # Control plain 232,352.30 either stays un-prefixed or untouched
    assert not any("₹32,352.30" in u and "232" not in u for u in card_updates if "₹" not in u)

    degraded = build_smart_field_plan(
        [
            {"id": "d1", "text": "17 Dec 2026 at11:09 AM"},
            {"id": "d2", "text": "17Dec2026at11.09 AM"},
            {"id": "d3", "text": "17 Dec 2026 at 11 09 AM"},
            {"id": "d4", "text": "17 Dec 2026 at 1109AM"},
            {"id": "d5", "text": "17 Dec 2026 at 11:09.AM"},
            {"id": "d6", "text": "17Dec2026at 11D9AM"},
            {"id": "d7", "text": "17 Dec 2026 at l1:O9 AN"},
            {"id": "d8", "text": "17 Dec 2026 at 1109"},
            {"id": "d9", "text": "Paid Rs.10 an item"},
        ],
        now=datetime(2026, 12, 17, 23, 5, 19),
    )
    assert len(degraded["times"]) == 8, f"Expected 8 time detections, got {degraded['times']}"
    assert degraded["updates"]["d2"] == "17 Dec 2026 at 11:05 PM"
    assert degraded["updates"]["d5"] == "17 Dec 2026 at 11:05 PM"
    assert degraded["updates"]["d6"] == "17 Dec 2026 at 11:05 PM"
    assert degraded["updates"]["d7"] == "17 Dec 2026 at 11:05 PM"
    assert degraded["updates"]["d8"] == "17 Dec 2026 at 11:05"
    assert degraded["amounts"][0]["prefix"] == "Rs."

    # Faint ultra-light-gray 11px date+time + adjacent left clock icon test
    faint = Image.new("RGB", (640, 120), (255, 250, 250))
    fd = ImageDraw.Draw(faint)
    # Clock circle + hands ending at x=35 (4px gap before text at x=40)
    fd.ellipse((24, 46, 35, 57), outline=(170, 165, 168), width=1)
    fd.line((29, 49, 29, 52, 32, 52), fill=(170, 165, 168), width=1)
    f_rob = ImageFont.truetype(str(Path(__file__).resolve().parent.parent / "frontend" / "public" / "fonts" / "roboto-latin.woff2"), 11)
    fd.text((40, 46), "17 Dec 2026 at 11:09 AM", fill=(182, 176, 178), font=f_rob)
    faint_bgr = cv2.cvtColor(np.array(faint), cv2.COLOR_RGB2BGR)
    ok_f, faint_jpg = cv2.imencode(".jpg", faint_bgr, [cv2.IMWRITE_JPEG_QUALITY, 74])
    assert ok_f
    faint_out = process_image_headless(faint_jpg.tobytes(), now=datetime(2026, 12, 17, 23, 5, 19))
    assert faint_out["plan"]["dates"], f"Date lost on faint 11px Roboto: {faint_out['plan']}"
    assert any("11:05 PM" in v for v in faint_out["plan"]["updates"].values()), f"Faint rescue failed: {faint_out['plan']}"

    # Verify adjacent clock icon pixels stay intact and un-overwritten in rendered output
    out_arr = cv2.imdecode(np.frombuffer(faint_out["pngBytes"], dtype=np.uint8), cv2.IMREAD_COLOR)
    orig_arr = cv2.imdecode(np.frombuffer(faint_jpg.tobytes(), dtype=np.uint8), cv2.IMREAD_COLOR)
    icon_diff = float(np.max(np.abs(out_arr[44:59, 22:36].astype(int) - orig_arr[44:59, 22:36].astype(int))))
    assert icon_diff <= 2.0, f"Clock icon was overwritten/erased (max pixel diff={icon_diff})"


def test_automation_scheduler_backup_and_telegram_mock(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    backup = tmp_path / "backup"
    cfg_path = tmp_path / "data" / "config.json"
    st_path = tmp_path / "data" / "state.json"

    # Build a valid reference PNG in inbox
    img = np.full((180, 460, 3), 248, dtype=np.uint8)
    cv2.putText(img, "Paid Rs.43503.30 on 15-12-26", (24, 95), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (20, 20, 20), 2, cv2.LINE_AA)
    src_file = inbox / "01_sample_sms.png"
    inbox.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(src_file), img)

    sent_payloads: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sendPhoto"):
            sent_payloads.append(
                {
                    "url": str(request.url),
                    "body_len": str(len(request.content)),
                }
            )
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 777}})
        if request.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "photext_test_bot"}})
        if request.url.path.endswith("/sendMessage"):
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 778}})
        return httpx.Response(404, json={"ok": False})

    transport = httpx.MockTransport(handler)
    mgr = AutomationManager(
        config_path=cfg_path,
        state_path=st_path,
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )

    # Overlapping inbox/backup path must be rejected
    with pytest.raises(ValueError):
        mgr.update_config({"inboxDir": str(inbox), "backupDir": str(inbox)})

    status = mgr.update_config(
        {
            "enabled": True,
            "processingMode": "single",
            "scheduleMode": "daily",
            "triggerTimes": ["17:10"],
            "inboxDir": str(inbox),
            "backupDir": str(backup),
            "telegramBotToken": "123456:SECRET_TOKEN_9999",
            "telegramChatId": "987654321",
        }
    )
    assert status["config"]["hasBotToken"] is True
    assert status["config"]["botTokenMasked"] == "******9999"
    assert "SECRET_TOKEN" not in str(status)
    assert status["queue"]["count"] == 1

    # Matching minute fires once, keeps reference file persistently in inbox, writes edited PNG, sends to Telegram
    tick_now = datetime(2026, 12, 17, 17, 10, 12)
    fired = asyncio.run(mgr.scheduler_tick(now=tick_now))
    assert fired is True
    assert src_file.exists(), "Reference image must stay persistently in inbox for random cycle reuse"
    assert len(list((backup / "edited").glob("01_sample_sms-edited-*.png"))) == 1
    assert len(sent_payloads) == 1
    assert sent_payloads[0]["url"].endswith("/sendPhoto")
    assert mgr.state["lastRun"]["telegramStatus"] == "sent"
    assert mgr.state["lastRun"]["telegramMessageId"] == 777

    # Same minute second tick does not double-fire
    fired_again = asyncio.run(mgr.scheduler_tick(now=datetime(2026, 12, 17, 17, 10, 45)))
    assert fired_again is False

    # Test Telegram helper endpoint contract
    tg_test = asyncio.run(mgr.test_telegram())
    assert tg_test["ok"] is True
    assert tg_test["botUsername"] == "photext_test_bot"


def test_random_non_repeating_cycle_and_telegram_bot_management(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    backup = tmp_path / "backup"
    cfg_path = tmp_path / "data" / "config.json"
    st_path = tmp_path / "data" / "state.json"

    img = np.full((140, 380, 3), 248, dtype=np.uint8)
    cv2.putText(img, "Rs.12574.80 on 15-12-26", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (20, 20, 20), 2, cv2.LINE_AA)
    ok, png_buf = cv2.imencode(".png", img)
    assert ok
    png_bytes = png_buf.tobytes()

    inbox.mkdir(parents=True, exist_ok=True)
    for name in ("01_a.png", "02_b.png", "03_c.png"):
        (inbox / name).write_bytes(png_bytes)

    bot_messages: list[dict[str, Any]] = []
    edited_messages: list[dict[str, Any]] = []
    edited_captions: list[dict[str, Any]] = []
    sent_photos: list[str] = []
    commands_registered: list[list[dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/sendPhoto"):
            sent_photos.append(request.content.decode("latin1", errors="ignore"))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 888}})
        if path.endswith("/sendMessage"):
            body = json.loads(request.content.decode("utf-8"))
            bot_messages.append(
                {
                    "chat_id": str(body["chat_id"]),
                    "text": body["text"],
                    "reply_markup": body.get("reply_markup"),
                }
            )
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 900}})
        if path.endswith("/editMessageText"):
            body = json.loads(request.content.decode("utf-8"))
            edited_messages.append(body)
            return httpx.Response(200, json={"ok": True, "result": True})
        if path.endswith("/editMessageCaption"):
            body = json.loads(request.content.decode("utf-8"))
            edited_captions.append(body)
            return httpx.Response(200, json={"ok": True, "result": True})
        if path.endswith("/answerCallbackQuery"):
            return httpx.Response(200, json={"ok": True, "result": True})
        if path.endswith("/setMyCommands"):
            body = json.loads(request.content.decode("utf-8"))
            commands_registered.append(body.get("commands", []))
            return httpx.Response(200, json={"ok": True, "result": True})
        if path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "photext_test_bot"}})
        if path.endswith("/deleteWebhook"):
            webhook_state["active"] = False
            return httpx.Response(200, json={"ok": True, "result": True})
        if path.endswith("/getUpdates"):
            if webhook_state["active"]:
                return httpx.Response(409, json={"ok": False, "error_code": 409, "description": "Conflict: webhook active"})
            return httpx.Response(200, json={"ok": True, "result": []})
        if path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "photos/tg_ref.png"}})
        if path.endswith("/photos/tg_ref.png"):
            return httpx.Response(200, content=png_bytes)
        return httpx.Response(404, json={"ok": False})

    webhook_state = {"active": True}

    transport = httpx.MockTransport(handler)
    mgr = AutomationManager(
        config_path=cfg_path,
        state_path=st_path,
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    assert mgr.config["processingMode"] == "dual"
    assert mgr.config["scheduleMode"] == "quota"
    mgr.update_config(
        {
            "processingMode": "single",
            "scheduleMode": "daily",
            "inboxDir": str(inbox),
            "backupDir": str(backup),
            "telegramBotToken": "123456:TEST_TOKEN",
            "targetUserId": "55555",
        }
    )

    # Cycle 1 picks all 3 distinct images with zero repeats, then Cycle 2 repeats cleanly
    picked_cycle1 = []
    for _ in range(3):
        r = asyncio.run(mgr.run_next_queued_image())
        assert r["ok"] is True
        picked_cycle1.append(r["run"]["sourceFile"])
    assert set(picked_cycle1) == {"01_a.png", "02_b.png", "03_c.png"}
    assert mgr.state["cycleNumber"] == 1

    r4 = asyncio.run(mgr.run_next_queued_image())
    assert r4["ok"] is True
    assert mgr.state["cycleNumber"] == 2
    assert r4["run"]["sourceFile"] != picked_cycle1[-1]

    # Exercise Telegram bot management: admin claim -> photo upload -> /setduration -> /setuser -> auth guard
    ctrl = TelegramBotController(mgr)
    asyncio.run(ctrl.process_update({
        "update_id": 1,
        "message": {"from": {"id": 1111, "username": "owner_admin"}, "chat": {"id": 1111}, "text": "/start"},
    }))
    assert mgr.is_admin_user("1111") is True

    # Unauthorized stranger cannot configure bot
    asyncio.run(ctrl.process_update({
        "update_id": 2,
        "message": {"from": {"id": 9999, "username": "stranger"}, "chat": {"id": 9999}, "text": "/pause"},
    }))
    assert any("Unauthorized" in m["text"] for m in bot_messages if m["chat_id"] == "9999")

    # Admin sends photo -> stored persistently on local server inbox
    asyncio.run(ctrl.process_update({
        "update_id": 3,
        "message": {
            "from": {"id": 1111, "username": "owner_admin"},
            "chat": {"id": 1111},
            "photo": [{"file_id": "fid_99", "file_unique_id": "uniq99", "width": 380, "height": 140}],
        },
    }))
    assert len(list(inbox.rglob("*_uniq99.*"))) == 1
    assert len(mgr.list_queued_files()) == 4

    # Admin sets duration & recipient via inline button + slash command
    asyncio.run(ctrl.process_update({
        "update_id": 4,
        "message": {"from": {"id": 1111, "username": "owner_admin"}, "chat": {"id": 1111}, "text": "/setduration 45m"},
    }))
    assert mgr.config["scheduleMode"] == "interval"
    assert mgr.config["intervalMinutes"] == 45

    # Target user presses /start and auto-binds @rahul_client -> 77777
    asyncio.run(ctrl.process_update({
        "update_id": 5,
        "message": {"from": {"id": 1111, "username": "owner_admin"}, "chat": {"id": 1111}, "text": "/setuser @rahul_client"},
    }))
    assert mgr.config["targetUsername"] == "@rahul_client"
    asyncio.run(ctrl.process_update({
        "update_id": 6,
        "message": {"from": {"id": 77777, "username": "rahul_client"}, "chat": {"id": 77777}, "text": "/start"},
    }))
    assert mgr.effective_target_recipient()[0] == "77777"

    # Poller clears active webhook cleanly via deleteWebhook and registers command menu
    assert webhook_state["active"] is True
    assert asyncio.run(ctrl.poll_once(long_poll_timeout=1)) == 0
    assert webhook_state["active"] is False
    assert mgr.state["botUsername"] == "photext_test_bot"
    assert len(commands_registered) == 1
    assert any(c["command"] == "upload" for c in commands_registered[0])
    assert any(c["command"] == "images" for c in commands_registered[0])

    # Main menu stays clean (3 rows) with Schedule button bundling timer actions
    menu_kb = bot_messages[0]["reply_markup"]["inline_keyboard"]
    assert len(menu_kb) == 3
    assert menu_kb[0][0]["callback_data"] == "cb:ask_upload"
    assert menu_kb[0][1]["callback_data"] == "cb:pool:0"
    assert menu_kb[1][0]["callback_data"] == "cb:schedule"
    assert menu_kb[1][1]["callback_data"] == "cb:ask_user"

    # Clicking Schedule opens Set Daily Time, Set Duration, One-Time Timer inside one submenu
    asyncio.run(ctrl.process_update({
        "update_id": 15,
        "callback_query": {
            "id": "cb_sched",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:schedule",
        },
    }))
    sched_kb = edited_messages[-1]["reply_markup"]["inline_keyboard"]
    sched_cbs = [btn["callback_data"] for row in sched_kb for btn in row]
    assert {"cb:ask_time", "cb:ask_duration", "cb:ask_once", "cb:toggle_sched", "cb:refresh"}.issubset(set(sched_cbs))

    # Clicking Set Daily Time gives a short prompt with Cancel button, and cb:cancel clears pending
    asyncio.run(ctrl.process_update({
        "update_id": 16,
        "callback_query": {
            "id": "cb_time_ask",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:ask_time",
        },
    }))
    assert mgr.state["pendingActions"].get("1111") == "await_time"
    assert bot_messages[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "cb:cancel"
    asyncio.run(ctrl.process_update({
        "update_id": 17,
        "callback_query": {
            "id": "cb_cancel_1",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:cancel",
        },
    }))
    assert "1111" not in mgr.state["pendingActions"]

    # Admin clicks Upload Images -> enters await_upload -> sends uncompressed image document with empty mime_type
    asyncio.run(ctrl.process_update({
        "update_id": 7,
        "callback_query": {
            "id": "cb_up_1",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:ask_upload",
        },
    }))
    assert mgr.state["pendingActions"].get("1111") == "await_upload"

    # Uncompressed .png sent as document (even with octet-stream mime) succeeds and includes quick Manage/Menu buttons
    asyncio.run(ctrl.process_update({
        "update_id": 8,
        "message": {
            "from": {"id": 1111, "username": "owner_admin"},
            "chat": {"id": 1111},
            "document": {
                "file_id": "fid_doc1",
                "file_unique_id": "uniqdoc1",
                "file_name": "extra_screen.png",
                "mime_type": "application/octet-stream",
            },
        },
    }))
    assert len(list(inbox.rglob("*_uniqdoc1.*"))) == 1
    assert len(mgr.list_queued_files()) == 5
    upload_kb = bot_messages[-1]["reply_markup"]["inline_keyboard"]
    assert upload_kb[0][0]["callback_data"] == "cb:ul_mode:auto"
    assert upload_kb[-1][0]["callback_data"] == "cb:pool:all:0"

    # Admin taps Manage Images -> sees category filter row + View & Delete buttons; View sends photo preview
    asyncio.run(ctrl.process_update({
        "update_id": 9,
        "callback_query": {
            "id": "cb_pool_0",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:pool:all:0",
        },
    }))
    pool_edit = edited_messages[-1]
    pool_kb = pool_edit["reply_markup"]["inline_keyboard"]
    view_cb = pool_kb[1][0]["callback_data"]
    del_cb_first = pool_kb[1][1]["callback_data"]
    assert view_cb.startswith("cb:view:all:0:")
    assert del_cb_first.startswith("cb:del:all:0:")
    assert len(del_cb_first.encode("utf-8")) <= 64

    photos_before_preview = len(sent_photos)
    asyncio.run(ctrl.process_update({
        "update_id": 10,
        "callback_query": {
            "id": "cb_view_0",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": view_cb,
        },
    }))
    assert len(sent_photos) == photos_before_preview + 1

    # Tapping Delete directly on the photo preview message (cb:vdel) deletes exact image and edits caption
    vdel_cb = view_cb.replace("cb:view:", "cb:vdel:", 1)
    asyncio.run(ctrl.process_update({
        "update_id": 11,
        "callback_query": {
            "id": "cb_vdel_0",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 901, "photo": [{"file_id": "p1"}]},
            "data": vdel_cb,
        },
    }))
    assert len(mgr.list_queued_files()) == 4
    assert len(edited_captions) == 1
    assert "Deleted" in edited_captions[0]["caption"]

    # Clicking stale delete callback does not remove a different file
    asyncio.run(ctrl.process_update({
        "update_id": 12,
        "callback_query": {
            "id": "cb_stale_del",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": del_cb_first,
        },
    }))
    assert len(mgr.list_queued_files()) == 4

    # Confirm Clear All removes remaining files cleanly via inline confirmation
    asyncio.run(ctrl.process_update({
        "update_id": 13,
        "callback_query": {
            "id": "cb_clear_ask",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:clear_ask:all:0",
        },
    }))
    assert "Yes, Delete" in json.dumps(edited_messages[-1]["reply_markup"])
    asyncio.run(ctrl.process_update({
        "update_id": 14,
        "callback_query": {
            "id": "cb_clear_yes",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:clear_yes:all",
        },
    }))
    assert len(mgr.list_queued_files()) == 0


def test_automation_api_endpoints_validation() -> None:
    resp = client.get("/api/automation/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "config" in body and "queue" in body and "categories" in body["queue"]

    bad = client.post("/api/automation/config", json={"triggerTimes": ["99:99"]})
    assert bad.status_code == 400
    bad_img = client.get("/api/automation/run/missing_id/edited")
    assert bad_img.status_code == 404


def test_linked_application_payment_fee_math_and_folders(tmp_path: Path) -> None:
    import random
    from automation import APP_PAYMENT_CATEGORY, WITHDRAWAL_PAYMENT_CATEGORY, AutomationManager
    from smart_fields import _parse_amount_cents, build_smart_field_plan, classify_payment_category

    app_regions = [
        {"id": "reg_0", "x": 332, "y": 45, "width": 359, "height": 42, "text": "Account Records"},
        {"id": "reg_2", "x": 430, "y": 219, "width": 163, "height": 47, "text": "Recharge"},
        {"id": "reg_3", "x": 739, "y": 222, "width": 166, "height": 38, "text": "Withdraw"},
        {"id": "reg_4", "x": 201, "y": 389, "width": 290, "height": 33, "text": "BankWithdrawal"},
        {"id": "reg_5", "x": 698, "y": 384, "width": 250, "height": 44, "text": "-₹35,947.00"},
        {"id": "reg_8", "x": 239, "y": 555, "width": 318, "height": 37, "text": "17Dec 2026 at11:09 AM"},
        {"id": "reg_9", "x": 105, "y": 648, "width": 147, "height": 31, "text": "Requested"},
        {"id": "reg_10", "x": 382, "y": 646, "width": 129, "height": 37, "text": "Fee (10%)"},
        {"id": "reg_11", "x": 656, "y": 648, "width": 121, "height": 32, "text": "Credited"},
        {"id": "reg_12", "x": 105, "y": 687, "width": 190, "height": 34, "text": "₹35,947.00"},
        {"id": "reg_13", "x": 380, "y": 685, "width": 190, "height": 37, "text": "-₹3,594.70"},
        {"id": "reg_14", "x": 656, "y": 687, "width": 188, "height": 33, "text": "₹32,352.30"},
    ]
    assert classify_payment_category(app_regions) == APP_PAYMENT_CATEGORY
    sms_regions = [
        {"id": "s0", "text": "JD-SBIINB-S · Messages · Now"},
        {"id": "s1", "text": "XXXXXXXX5610 is credited by Rs.43503.30"},
        {"id": "s2", "text": "on 15-12-26 by a/c linked to mobile"},
    ]
    assert classify_payment_category(sms_regions) == WITHDRAWAL_PAYMENT_CATEGORY

    plan = build_smart_field_plan(app_regions, now=datetime(2026, 12, 18, 11, 5, 10), rng=random.Random(42))
    assert plan["linkedWithdrawal"] is True
    assert plan["category"] == APP_PAYMENT_CATEGORY
    assert plan["updates"]["reg_8"] == "18 Dec 2026 at 11:05 AM"

    top_str = plan["updates"]["reg_5"]
    req_str = plan["updates"]["reg_12"]
    fee_str = plan["updates"]["reg_13"]
    cred_str = plan["updates"]["reg_14"]
    assert top_str.startswith("-₹")
    assert req_str.startswith("₹")
    assert fee_str.startswith("-₹")
    assert cred_str.startswith("₹")

    top_cents = _parse_amount_cents(top_str.lstrip("-₹"))
    req_cents = _parse_amount_cents(req_str.lstrip("₹"))
    fee_cents = _parse_amount_cents(fee_str.lstrip("-₹"))
    cred_cents = _parse_amount_cents(cred_str.lstrip("₹"))
    assert top_cents == req_cents
    assert fee_cents == round(req_cents * 0.10)
    assert cred_cents == req_cents - fee_cents

    # Two category folders created and managed cleanly in AutomationManager
    mgr = AutomationManager(
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
    )
    inbox_path = tmp_path / "inbox"
    backup_path = tmp_path / "backup"
    mgr.update_config({"inboxDir": str(inbox_path), "backupDir": str(backup_path)})
    assert (inbox_path / APP_PAYMENT_CATEGORY).is_dir()
    assert (inbox_path / WITHDRAWAL_PAYMENT_CATEGORY).is_dir()

    from PIL import Image, ImageDraw, ImageFont

    f_ui = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 22)
    app_img = Image.new("RGB", (640, 260), (255, 255, 255))
    ad = ImageDraw.Draw(app_img)
    ad.text((40, 20), "Account Records", fill=(20, 20, 20), font=f_ui)
    ad.text((40, 70), "Bank Withdrawal   -Rs.35,947.00", fill=(20, 20, 20), font=f_ui)
    ad.text((40, 130), "Requested   Fee (10%)   Credited", fill=(20, 20, 20), font=f_ui)
    ad.text((40, 175), "Rs.35,947.00   -Rs.3,594.70   Rs.32,352.30", fill=(20, 20, 20), font=f_ui)
    ok_a, app_jpg = cv2.imencode(".jpg", cv2.cvtColor(np.array(app_img), cv2.COLOR_RGB2BGR))
    assert ok_a

    sms_img = Image.new("RGB", (540, 180), (250, 250, 250))
    sd = ImageDraw.Draw(sms_img)
    sd.text((24, 30), "JD-SBIINB-S", fill=(20, 20, 20), font=f_ui)
    sd.text((24, 90), "Credited by Rs.43503.30 on 15-12-26", fill=(20, 20, 20), font=f_ui)
    ok_s, sms_jpg = cv2.imencode(".jpg", cv2.cvtColor(np.array(sms_img), cv2.COLOR_RGB2BGR))
    assert ok_s

    r_app = mgr.save_local_reference_image(app_jpg.tobytes(), "app_test.jpg")
    r_sms = mgr.save_local_reference_image(sms_jpg.tobytes(), "sms_test.jpg")
    assert r_app["category"] == APP_PAYMENT_CATEGORY
    assert r_sms["category"] == WITHDRAWAL_PAYMENT_CATEGORY
    assert mgr.category_counts() == {APP_PAYMENT_CATEGORY: 1, WITHDRAWAL_PAYMENT_CATEGORY: 1}
    moved = mgr.move_pool_file_category(r_app["tag"], WITHDRAWAL_PAYMENT_CATEGORY)
    assert moved["category"] == WITHDRAWAL_PAYMENT_CATEGORY
    assert mgr.category_counts() == {APP_PAYMENT_CATEGORY: 0, WITHDRAWAL_PAYMENT_CATEGORY: 2}


def test_dual_paired_mode_fixed_app_looped_withdrawal_and_balance_invariant(tmp_path: Path) -> None:
    import asyncio
    import re
    import httpx
    from PIL import Image, ImageDraw, ImageFont
    from automation import APP_PAYMENT_CATEGORY, WITHDRAWAL_PAYMENT_CATEGORY, AutomationManager
    from cv_pipeline import decode_image_bytes
    from smart_fields import _parse_amount_cents
    from telegram_bot import TelegramBotController

    inbox = tmp_path / "inbox"
    backup = tmp_path / "backup"
    sent_photos: list[bytes] = []
    sent_albums: list[bytes] = []
    sent_msgs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sendPhoto"):
            sent_photos.append(request.content)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 77}})
        if request.url.path.endswith("/sendMediaGroup"):
            sent_albums.append(request.content)
            return httpx.Response(200, json={"ok": True, "result": [{"message_id": 79}, {"message_id": 80}]})
        if request.url.path.endswith("/sendMessage"):
            sent_msgs.append(request.content.decode("utf-8", errors="ignore"))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 78}})
        if request.url.path.endswith("/editMessageText") or request.url.path.endswith("/answerCallbackQuery"):
            return httpx.Response(200, json={"ok": True, "result": True})
        return httpx.Response(200, json={"ok": True, "result": {}})

    transport = httpx.MockTransport(handler)
    mgr = AutomationManager(
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )
    mgr.update_config({
        "inboxDir": str(inbox),
        "backupDir": str(backup),
        "processingMode": "dual",
        "telegramBotToken": "123456:DUAL_TEST",
        "targetUserId": "55555",
        "adminUserIds": ["1111"],
    })

    # Seed 1 fixed Application Payment image + 2 distinct Withdrawal Payment images
    repo_root = Path(__file__).resolve().parent.parent
    app_src = repo_root / "automation" / "inbox" / "Application Payment" / "app_account_records_01.jpg"
    pnb_src = repo_root / "automation" / "inbox" / "Withdrawal Payment" / "pnb_sms_01.jpg"
    assert app_src.exists() and pnb_src.exists()

    mgr.save_local_reference_image(app_src.read_bytes(), "fixed_app.jpg", category=APP_PAYMENT_CATEGORY)
    mgr.save_local_reference_image(pnb_src.read_bytes(), "01_pnb.jpg", category=WITHDRAWAL_PAYMENT_CATEGORY)

    f_ui = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 24)
    sbi_img = Image.new("RGB", (620, 220), (255, 255, 255))
    sd = ImageDraw.Draw(sbi_img)
    sd.text((28, 30), "JD-SBIINB-S", fill=(20, 20, 20), font=f_ui)
    sd.text((28, 85), "Ac XX5610 credited by Rs.43503.30", fill=(20, 20, 20), font=f_ui)
    sd.text((28, 140), "on 17-12-26 via IMPS", fill=(20, 20, 20), font=f_ui)
    ok_sbi, sbi_buf = cv2.imencode(".jpg", cv2.cvtColor(np.array(sbi_img), cv2.COLOR_RGB2BGR))
    assert ok_sbi
    mgr.save_local_reference_image(sbi_buf.tobytes(), "02_sbi.jpg", category=WITHDRAWAL_PAYMENT_CATEGORY)

    # Run 2 paired jobs -> fixed_app stays constant; 01_pnb and 02_sbi cycle without repeat
    r1 = asyncio.run(mgr.run_next_queued_image(now=datetime(2026, 12, 18, 12, 15, 0)))
    r2 = asyncio.run(mgr.run_next_queued_image(now=datetime(2026, 12, 18, 12, 16, 0)))
    r3 = asyncio.run(mgr.run_next_queued_image(now=datetime(2026, 12, 18, 12, 17, 0)))
    assert r1["ok"] and r2["ok"] and r3["ok"]
    runs = [r1["run"], r2["run"]]
    assert all(r["mode"] == "dual" for r in runs)
    assert all(r["sourceFile"] == "fixed_app.jpg" for r in runs)
    assert {r["secondarySourceFile"] for r in runs} == {"01_pnb.jpg", "02_sbi.jpg"}
    assert r3["run"]["secondarySourceFile"] != r2["run"]["secondarySourceFile"]

    # Verify combined side-by-side output PNG dimensions and exact Credited + Aval Bal > Credited invariant
    pnb_run = next(r for r in [r1["run"], r2["run"], r3["run"]] if r["secondarySourceFile"] == "01_pnb.jpg")
    combined_bgr = decode_image_bytes(Path(pnb_run["editedPath"]).read_bytes())
    assert combined_bgr.shape[1] >= 1800

    cred_cents = int(pnb_run["creditedCents"])
    assert cred_cents > 0
    w_updates = list(pnb_run["withdrawalOverrides"].values())
    with_lines = [u for u in w_updates if "Rs." in u and "Aval" not in u and "CR" not in u]
    bal_lines = [u for u in w_updates if "CR" in u and "RS." in u.upper()]
    assert with_lines, f"Expected synced Credited line in {w_updates}"
    assert bal_lines, f"Expected Aval Bal line in {w_updates}"
    tx_cents = _parse_amount_cents(re.search(r"Rs\.?\s*([\d,]+\.\d{2})", with_lines[0], re.I).group(1))
    bal_cents = _parse_amount_cents(re.search(r"Rs\.?\s*([\d,]+\.\d{2})", bal_lines[0], re.I).group(1))
    assert tx_cents == cred_cents
    assert bal_cents > cred_cents, f"Expected Aval Bal {bal_cents} > Credited {cred_cents}"
    # Dual mode attaches Image 1 + Image 2 together via sendMediaGroup
    assert len(sent_albums) == 3
    assert len(sent_photos) == 0
    assert b"attach://photo0" in sent_albums[0] and b"attach://photo1" in sent_albums[0]
    assert b"Payment Proof\\nDate:" in sent_albums[0]
    assert b"Credited:" in sent_albums[0]
    assert b"PhoText Dual Proof" not in sent_albums[0]

    # Verify Manual Push (Dual attached album + Single photo)
    dual_push = asyncio.run(
        mgr.push_current_output(
            left_bytes=app_src.read_bytes(),
            left_name="app_edited.png",
            right_bytes=pnb_src.read_bytes(),
            right_name="withd_edited.png",
        )
    )
    assert dual_push["ok"] is True
    assert len(sent_albums) == 4
    single_push = asyncio.run(
        mgr.push_current_output(left_bytes=app_src.read_bytes(), left_name="single_edited.png")
    )
    assert single_push["ok"] is True
    assert len(sent_photos) == 1

    # Verify Telegram /mode command and Schedule menu Mode: Dual toggle
    ctrl = TelegramBotController(mgr)
    asyncio.run(ctrl.process_update({
        "update_id": 100,
        "message": {"from": {"id": 1111, "username": "owner"}, "chat": {"id": 1111}, "text": "/mode single"},
    }))
    assert mgr.config["processingMode"] == "single"
    asyncio.run(ctrl.process_update({
        "update_id": 101,
        "callback_query": {
            "id": "cb_tmode",
            "from": {"id": 1111, "username": "owner"},
            "message": {"chat": {"id": 1111}, "message_id": 78},
            "data": "cb:toggle_mode",
        },
    }))
    assert mgr.config["processingMode"] == "dual"


def test_deadline_quota_auto_pacer_and_pool_endpoints(tmp_path: Path, monkeypatch) -> None:
    """Verify deadline quota auto-pacing (e.g. 06:32 -> 10:00x5, 12:00x4, 16:00x3), daily rollover, and web pool upload/delete/push APIs."""
    import asyncio
    from datetime import datetime, timedelta
    import httpx
    import main
    from fastapi.testclient import TestClient
    from automation import APP_PAYMENT_CATEGORY, WITHDRAWAL_PAYMENT_CATEGORY, AutomationManager
    from telegram_bot import TelegramBotController

    inbox = tmp_path / "inbox"
    backup = tmp_path / "backup"
    sent_albums: list[bytes] = []
    sent_photos: list[bytes] = []
    sent_msgs: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/sendMediaGroup"):
            sent_albums.append(request.content)
            return httpx.Response(200, json={"ok": True, "result": [{"message_id": 301}, {"message_id": 302}]})
        if request.url.path.endswith("/sendPhoto"):
            sent_photos.append(request.content)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 303}})
        if request.url.path.endswith("/sendMessage"):
            sent_msgs.append(request.content.decode("utf-8", errors="ignore"))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 304}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    transport = httpx.MockTransport(handler)
    mgr = AutomationManager(
        config_path=tmp_path / "data" / "config.json",
        state_path=tmp_path / "data" / "state.json",
        http_client_factory=lambda: httpx.AsyncClient(transport=transport),
    )

    repo_root = Path(__file__).resolve().parent.parent
    app_src = (repo_root / "automation" / "inbox" / "Application Payment" / "app_account_records_01.jpg").read_bytes()
    pnb_src = (repo_root / "automation" / "inbox" / "Withdrawal Payment" / "pnb_sms_01.jpg").read_bytes()

    mgr.update_config({
        "enabled": True,
        "scheduleMode": "quota",
        "processingMode": "dual",
        "quotaRules": [
            {"time": "10:00", "count": 5},
            {"time": "12:00", "count": 4},
            {"time": "16:00", "count": 3},
        ],
        "inboxDir": str(inbox),
        "backupDir": str(backup),
        "telegramBotToken": "123456:QUOTA_TEST",
        "targetUserId": "55555",
        "adminUserIds": ["1111"],
    })

    # Seed via FastAPI Web UI endpoints (upload multi-files & delete)
    monkeypatch.setattr(main, "get_automation_manager", lambda: mgr)
    client = TestClient(main.app)

    up_app = client.post(
        "/api/automation/pool/upload",
        data={"category": APP_PAYMENT_CATEGORY},
        files=[("files", ("base_app.jpg", app_src, "image/jpeg"))],
    )
    assert up_app.status_code == 200
    assert up_app.json()["status"]["queue"]["categories"][APP_PAYMENT_CATEGORY] == 1

    up_w = client.post(
        "/api/automation/pool/upload",
        data={"category": WITHDRAWAL_PAYMENT_CATEGORY},
        files=[
            ("files", ("w_one.jpg", pnb_src, "image/jpeg")),
            ("files", ("w_temp.jpg", pnb_src, "image/jpeg")),
        ],
    )
    assert up_w.status_code == 200
    assert up_w.json()["status"]["queue"]["categories"][WITHDRAWAL_PAYMENT_CATEGORY] == 2

    del_res = client.delete(
        "/api/automation/pool-image",
        params={"file": f"{WITHDRAWAL_PAYMENT_CATEGORY}/w_temp.jpg"},
    )
    assert del_res.status_code == 200
    assert del_res.json()["status"]["queue"]["categories"][WITHDRAWAL_PAYMENT_CATEGORY] == 1

    # Manual push-current from Web UI (Dual attached album)
    import base64
    b64_app = "data:image/jpeg;base64," + base64.b64encode(app_src).decode("ascii")
    b64_pnb = "data:image/jpeg;base64," + base64.b64encode(pnb_src).decode("ascii")
    push_res = client.post(
        "/api/automation/push-current",
        json={"leftImageBase64": b64_app, "rightImageBase64": b64_pnb},
    )
    assert push_res.status_code == 200 and push_res.json()["ok"] is True
    assert len(sent_albums) == 1

    # Simulate starting at 06:32:00 today with reset anchor
    start_dt = datetime(2026, 12, 18, 6, 32, 0)
    prog = mgr._ensure_quota_progress(start_dt)
    prog["anchorIso"] = start_dt.isoformat(timespec="seconds")
    prog["sentByTime"] = {}
    mgr._save_state()

    # Check 10:00 (5 pcs), 12:00 (4 pcs), 16:00 (3 pcs) all pace cleanly before each deadline
    # Avoid running full headless OCR 12x by counting tick triggers & patching run_next_queued_image fast stub
    fired_times: list[datetime] = []

    async def fast_run(now=None, mode_override=None, app_file_override=None):
        fired_times.append(now or datetime.now())
        return {"ok": True}

    monkeypatch.setattr(mgr, "run_next_queued_image", fast_run)

    # First 5 triggers must all happen inside [00:00, 10:00)
    cur_t = start_dt
    for i in range(5):
        plan = mgr.compute_quota_plan(cur_t)
        assert plan["activeRuleTime"] == "00:00-10:00"
        next_dt = plan["nextTriggerDt"]
        assert cur_t <= next_dt < datetime(2026, 12, 18, 10, 0, 0)
        if next_dt > cur_t:
            assert asyncio.run(mgr.scheduler_tick(now=next_dt - timedelta(seconds=1))) is False
        assert asyncio.run(mgr.scheduler_tick(now=next_dt)) is True
        cur_t = next_dt

    assert len([t for t in fired_times if t < datetime(2026, 12, 18, 10, 0, 0)]) == 5

    # Next 4 triggers pace cleanly inside [10:00, 12:00)
    cur_t = max(cur_t, datetime(2026, 12, 18, 10, 0, 0))
    for i in range(4):
        plan = mgr.compute_quota_plan(cur_t)
        assert plan["activeRuleTime"] == "10:00-12:00"
        next_dt = plan["nextTriggerDt"]
        assert datetime(2026, 12, 18, 10, 0, 0) <= next_dt < datetime(2026, 12, 18, 12, 0, 0)
        assert asyncio.run(mgr.scheduler_tick(now=next_dt)) is True
        cur_t = next_dt

    # Next 3 triggers pace cleanly inside [12:00, 16:00)
    cur_t = max(cur_t, datetime(2026, 12, 18, 12, 0, 0))
    for i in range(3):
        plan = mgr.compute_quota_plan(cur_t)
        assert plan["activeRuleTime"] == "12:00-16:00"
        next_dt = plan["nextTriggerDt"]
        assert datetime(2026, 12, 18, 12, 0, 0) <= next_dt < datetime(2026, 12, 18, 16, 0, 0)
        assert asyncio.run(mgr.scheduler_tick(now=next_dt)) is True
        cur_t = next_dt

    # After 12 total fires today, nothing else fires until next day
    assert len(fired_times) == 12
    assert asyncio.run(mgr.scheduler_tick(now=datetime(2026, 12, 18, 15, 59, 0))) is False

    # Next morning resets cleanly to 0/5 for 00:00-10:00
    next_morning = datetime(2026, 12, 19, 1, 0, 0)
    plan_tmw = mgr.compute_quota_plan(next_morning)
    assert plan_tmw["activeRuleTime"] == "00:00-10:00"
    assert plan_tmw["rules"][0]["sent"] == 0

    # Telegram /quota command with start-end windows (e.g. 10:00-11:00=10 -> 6.0 min intervals)
    ctrl = TelegramBotController(mgr)
    asyncio.run(ctrl.process_update({
        "update_id": 200,
        "message": {"from": {"id": 1111, "username": "owner"}, "chat": {"id": 1111}, "text": "/quota 10:00-11:00=10, 14:00-16:00=4"},
    }))
    assert mgr.config["quotaRules"] == [
        {"startTime": "10:00", "endTime": "11:00", "time": "11:00", "count": 10, "enabled": True, "appFile": ""},
        {"startTime": "14:00", "endTime": "16:00", "time": "16:00", "count": 4, "enabled": True, "appFile": ""},
    ]
    win_plan = mgr.compute_quota_plan(datetime(2026, 12, 20, 10, 0, 0))
    assert win_plan["rules"][0]["intervalMinutes"] == 6.0

    # Non-repeating random rotation with image IDs across 2 full loops (no repeats inside loop or at boundary)
    for k in range(2, 6):
        (inbox / WITHDRAWAL_PAYMENT_CATEGORY / f"w_{k:02d}.jpg").write_bytes(pnb_src)
    mgr.reset_cycle()
    st_rot = mgr.get_public_status()
    w_items = st_rot["queue"]["withdrawalItems"]
    assert [it["id"] for it in w_items] == [1, 2, 3, 4, 5]
    seen_loop_1: list[str] = []
    for _ in range(5):
        rem_list = mgr._sync_withdrawal_cycle_state(refill_if_empty=True)
        picked = rem_list.pop(0)
        mgr.state["withdrawalCycleRemainingFiles"] = rem_list
        mgr.state["lastRun"] = {"secondarySourceRelPath": picked}
        seen_loop_1.append(picked)
    assert len(set(seen_loop_1)) == 5
    rem_next = mgr._sync_withdrawal_cycle_state(refill_if_empty=True)
    assert len(rem_next) == 5 and rem_next[0] != seen_loop_1[-1]

    # Line-wrapped date ("15-12-" / "2026") and duplicate summary card amount ("₹12,240")
    from smart_fields import build_smart_field_plan
    split_regs = [
        {"id": "r1", "text": "Ac XX6180 Credited with Rs.12240.00 15-12-"},
        {"id": "r2", "text": "2026 15:38:05 by Om Pal thru UPI. Aval Bal"},
        {"id": "r3", "text": "Rs.12274.00 CR. (UPI RefID:634915926955)"},
        {"id": "r8", "text": "₹12,240"},
    ]
    split_plan = build_smart_field_plan(
        split_regs,
        now=datetime(2026, 12, 18, 18, 54, 24),
        override_credited_cents=1355760,
    )
    assert split_plan["updates"]["r1"] == "Ac XX6180 Credited with Rs.13557.60 18-12-"
    assert split_plan["updates"]["r2"] == "2026 18:54:24 by Om Pal thru UPI. Aval Bal"
    assert split_plan["updates"]["r8"] == "₹13,558"


def test_multi_recipient_slots_broadcast_and_bot_commands(tmp_path: Path) -> None:
    from io import BytesIO
    import re
    import httpx
    from PIL import Image
    from automation import AutomationManager
    from telegram_bot import TelegramBotController, _format_dashboard

    inbox = tmp_path / "inbox"
    backup = tmp_path / "backup"
    inbox.mkdir()

    # Legacy single-target persistence migrates cleanly to Slot #1 on load
    cfg_path = tmp_path / "cfg.json"
    st_path = tmp_path / "st.json"
    cfg_path.write_text(
        json.dumps(
            {
                "inboxDir": str(inbox),
                "backupDir": str(backup),
                "telegramBotToken": "123:MULTI",
                "targetUserId": "55555",
                "targetUsername": "@alice",
                "adminUserIds": ["1111"],
            }
        ),
        encoding="utf-8",
    )

    delivered_chats: list[tuple[str, str]] = []
    fail_chat_ids: set[str] = set()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "multi_bot"}})
        if path.endswith("/sendPhoto") or path.endswith("/sendMediaGroup") or path.endswith("/sendMessage"):
            raw = request.content.decode("utf-8", errors="ignore")
            m_json = re.search(r'"chat_id":\s*"?(-?\d+)"?', raw)
            m_form = re.search(r'name="chat_id"\r\n\r\n(-?\d+)', raw)
            cid = (m_json or m_form).group(1) if (m_json or m_form) else ""
            if cid in fail_chat_ids:
                return httpx.Response(403, json={"ok": False, "description": "Forbidden: bot was blocked"})
            delivered_chats.append((path.rsplit("/", 1)[-1], cid))
            if path.endswith("/sendMediaGroup"):
                return httpx.Response(200, json={"ok": True, "result": [{"message_id": 701}]})
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 702}})
        return httpx.Response(200, json={"ok": True, "result": []})

    mgr = AutomationManager(
        config_path=cfg_path,
        state_path=st_path,
        http_client_factory=lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    assert len(mgr.config["recipients"]) == 1
    assert mgr.config["recipients"][0]["userId"] == "55555"
    assert mgr.config["recipients"][0]["username"] == "@alice"

    # Configure 3 slots: @alice (ready), @bob (pending /start), channel -100999 (ready)
    mgr.update_config(
        {
            "recipients": [
                {"userId": "55555", "username": "@alice", "enabled": True},
                {"userId": "", "username": "bob", "enabled": True},
                {"userId": "-100999", "username": "", "enabled": True},
            ]
        }
    )
    pub = mgr.get_public_status()
    assert len(pub["config"]["recipients"]) == 3
    assert pub["config"]["recipients"][1]["username"] == "@bob"
    assert pub["config"]["recipients"][1]["ready"] is False

    # Dashboard text lists multi-recipient summary
    dash = _format_dashboard(pub)
    assert "Recipients (3):" in dash and "@bob (pending)" in dash

    buf = BytesIO()
    Image.new("RGB", (120, 80), (245, 246, 250)).save(buf, format="PNG")
    raw_png = buf.getvalue()

    # Broadcast sends grouped dual album to ready slots (55555 and -100999) and reports pending @bob
    res1 = asyncio.run(
        mgr.push_current_output(raw_png, "left.png", raw_png, "right.png", caption="Payment Proof")
    )
    assert res1["ok"] is True, f"res1={res1}"
    assert "2/3 recipients" in res1["telegramMessage"]
    assert "pending /start: @bob" in res1["telegramMessage"]
    assert [c for _, c in delivered_chats] == ["55555", "-100999"]

    # When @bob interacts (/start), Slot #2 auto-links his numeric ID 88888
    assert mgr.register_telegram_user("88888", "bob") is True
    assert mgr.config["recipients"][1]["userId"] == "88888"

    delivered_chats.clear()
    res2 = asyncio.run(mgr.test_telegram())
    assert res2["ok"] is True
    assert "3/3 recipients" in res2["detail"]
    assert [c for _, c in delivered_chats] == ["55555", "88888", "-100999"]

    # Partial failure on one recipient does not stop delivery to remaining recipients
    delivered_chats.clear()
    fail_chat_ids.add("-100999")
    res3 = asyncio.run(
        mgr.push_current_output(raw_png, "left.png", raw_png, "right.png", caption="Payment Proof")
    )
    assert res3["ok"] is True
    assert "2/3 recipients" in res3["telegramMessage"]
    assert "failed:" in res3["telegramMessage"]
    fail_chat_ids.clear()

    # Pause Slot #2 and verify only Slot #1 and Slot #3 receive sends
    slots = list(mgr.config["recipients"])
    slots[1]["enabled"] = False
    mgr.update_config({"recipients": slots})
    delivered_chats.clear()
    asyncio.run(mgr.push_current_output(raw_png, "single.png", caption="Payment Proof"))
    assert [c for _, c in delivered_chats] == ["55555", "-100999"]

    # Telegram bot /adduser and /deluser manage slots cleanly without wiping existing slots
    ctrl = TelegramBotController(mgr)
    asyncio.run(
        ctrl.process_update(
            {
                "update_id": 301,
                "message": {"from": {"id": 1111, "username": "owner"}, "chat": {"id": 1111}, "text": "/adduser @carol"},
            }
        )
    )
    assert [s["username"] for s in mgr.config["recipients"]] == ["@alice", "@bob", "", "@carol"]
    asyncio.run(
        ctrl.process_update(
            {
                "update_id": 302,
                "message": {"from": {"id": 1111, "username": "owner"}, "chat": {"id": 1111}, "text": "/deluser @carol"},
            }
        )
    )
    assert [s["username"] for s in mgr.config["recipients"]] == ["@alice", "@bob", ""]
    asyncio.run(
        ctrl.process_update(
            {
                "update_id": 303,
                "message": {"from": {"id": 1111, "username": "owner"}, "chat": {"id": 1111}, "text": "/deluser 2"},
            }
        )
    )
    assert [(s["userId"], s["username"]) for s in mgr.config["recipients"]] == [
        ("55555", "@alice"),
        ("-100999", ""),
    ]

    # /setuser @dave updates primary Slot #1 without leaving stale @alice ID 55555 attached to @dave
    asyncio.run(
        ctrl.process_update(
            {
                "update_id": 304,
                "message": {"from": {"id": 1111, "username": "owner"}, "chat": {"id": 1111}, "text": "/setuser @dave"},
            }
        )
    )
    assert mgr.config["recipients"][0] == {"userId": "", "username": "@dave", "enabled": True}
    assert mgr.config["recipients"][1]["userId"] == "-100999"


def test_under_50k_amount_cap_and_dual_5_to_10_min_gap() -> None:
    """Verify all generated amounts stay strictly < 50,000 and dual proofs keep a 5-10 min gap across AM/PM."""
    import random
    from datetime import datetime
    from smart_fields import build_smart_field_plan, generate_random_same_digit_amount, _parse_amount_cents
    from auto_renderer import process_dual_images_headless

    rng = random.Random(42)
    for _ in range(30):
        gen = generate_random_same_digit_amount("85,432.00", rng=rng)
        cents = _parse_amount_cents(gen)
        assert cents is not None and cents < 5000000, f"Expected < 50,000, got {gen}"

    repo_root = Path(__file__).resolve().parent.parent
    app_src = (repo_root / "automation" / "inbox" / "Application Payment" / "app_account_records_01.jpg").read_bytes()
    pnb_src = (repo_root / "automation" / "inbox" / "Withdrawal Payment" / "pnb_sms_01.jpg").read_bytes()

    # Withdrawal at 12:03 PM -> App must be 11:53 AM .. 11:58 AM (5-10m earlier, AM vs PM)
    noon_dt = datetime(2026, 12, 19, 12, 3, 20)
    dual = process_dual_images_headless(app_src, pnb_src, now=noon_dt, rng=random.Random(7))
    app_dt = datetime.strptime(dual["appTimestamp"], "%Y-%m-%d %H:%M:%S")
    w_dt = datetime.strptime(dual["withdrawalTimestamp"], "%Y-%m-%d %H:%M:%S")
    diff_secs = (w_dt - app_dt).total_seconds()
    assert 300 <= diff_secs <= 600, f"Expected 5-10 min gap, got {diff_secs}s"
    assert app_dt.hour == 11 and w_dt.hour == 12
    assert any("AM" in t["current"] for t in dual["appPlan"]["times"])
    assert all((_parse_amount_cents(a["current"]) or 0) < 5000000 for a in dual["appPlan"]["amounts"])
    assert all((_parse_amount_cents(a["current"]) or 0) < 5000000 for a in dual["withdrawalPlan"]["amounts"])


def test_withdrawal_history_layout_credited_and_to_name() -> None:
    """Verify Withdrawal History detects To: Happy, generates 2k-50k Requested, and matches top Credited (not Fee)."""
    import random
    from datetime import datetime
    from smart_fields import (
        build_smart_field_plan,
        extract_credited_cents_from_plan,
        _parse_amount_cents,
    )

    regions = [
        {"id": "h0", "text": "Withdrawal History", "x": 140, "y": 20, "width": 220, "height": 30},
        {"id": "h1", "text": "19 Dec 2026 at 02:03 AM", "x": 50, "y": 110, "width": 210, "height": 20},
        {"id": "h2", "text": "₹630.00", "x": 85, "y": 175, "width": 140, "height": 34},
        {"id": "h3", "text": "To: Happy", "x": 85, "y": 215, "width": 110, "height": 20},
        {"id": "h4", "text": "Requested Amount", "x": 55, "y": 280, "width": 180, "height": 22},
        {"id": "h5", "text": "₹700.00", "x": 380, "y": 280, "width": 110, "height": 22},
        {"id": "h6", "text": "Processing Fee (10%)", "x": 55, "y": 325, "width": 200, "height": 22},
        {"id": "h7", "text": "-₹70.00", "x": 385, "y": 325, "width": 105, "height": 22},
    ]
    plan = build_smart_field_plan(
        regions, now=datetime(2026, 12, 21, 13, 30, 0), rng=random.Random(11)
    )
    assert plan["linkedWithdrawal"] is True
    assert len(plan["names"]) == 1
    assert plan["names"][0]["original"] == "Happy"
    assert plan["names"][0]["current"] != "Happy"
    assert plan["updates"]["h3"].startswith("To: ")

    by_id = {a["regionId"]: a for a in plan["amounts"]}
    req_cents = _parse_amount_cents(by_id["h5"]["current"])
    fee_cents = _parse_amount_cents(by_id["h7"]["current"])
    cred_cents = _parse_amount_cents(by_id["h2"]["current"])
    assert req_cents is not None and 50000 <= req_cents < 5000000
    assert by_id["h2"]["roleLabel"] == "Credited"
    assert fee_cents == round(req_cents * 0.10)
    assert cred_cents == req_cents - fee_cents
    assert extract_credited_cents_from_plan(plan) == cred_cents






