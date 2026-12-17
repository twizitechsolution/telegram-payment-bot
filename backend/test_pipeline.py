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
    mgr.update_config(
        {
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
    assert len(list(inbox.glob("*_uniq99.*"))) == 1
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
    assert len(list(inbox.glob("*_uniqdoc1.*"))) == 1
    assert len(mgr.list_queued_files()) == 5
    assert bot_messages[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "cb:pool:0"

    # Admin taps Manage Images -> sees View & Delete buttons for each image; View sends photo preview
    asyncio.run(ctrl.process_update({
        "update_id": 9,
        "callback_query": {
            "id": "cb_pool_0",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:pool:0",
        },
    }))
    pool_edit = edited_messages[-1]
    pool_kb = pool_edit["reply_markup"]["inline_keyboard"]
    view_cb = pool_kb[0][0]["callback_data"]
    del_cb_first = pool_kb[0][1]["callback_data"]
    assert view_cb.startswith("cb:view:0:")
    assert del_cb_first.startswith("cb:del:0:")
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
            "data": "cb:clear_ask:0",
        },
    }))
    assert "Yes, Delete All" in json.dumps(edited_messages[-1]["reply_markup"])
    asyncio.run(ctrl.process_update({
        "update_id": 14,
        "callback_query": {
            "id": "cb_clear_yes",
            "from": {"id": 1111, "username": "owner_admin"},
            "message": {"chat": {"id": 1111}, "message_id": 900},
            "data": "cb:clear_yes",
        },
    }))
    assert len(mgr.list_queued_files()) == 0


def test_automation_api_endpoints_validation() -> None:
    resp = client.get("/api/automation/status")
    assert resp.status_code == 200
    body = resp.json()
    assert "config" in body and "queue" in body

    bad = client.post("/api/automation/config", json={"triggerTimes": ["99:99"]})
    assert bad.status_code == 400
    bad_img = client.get("/api/automation/run/missing_id/edited")
    assert bad_img.status_code == 404

