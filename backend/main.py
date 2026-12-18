"""FastAPI local CV & OCR server for PhoText Local."""

from __future__ import annotations

import asyncio
import base64
import json
import os
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from automation import get_automation_manager
from telegram_bot import TelegramBotController
from cv_pipeline import (
    analyze_and_inpaint_region,
    decode_image_bytes,
    detect_text_regions,
    ensure_sample_plate,
    get_ocr_engine,
)

_SAMPLE_OCR_CACHE: dict[str, Any] | None = None


def _get_cached_sample_ocr() -> dict[str, Any]:
    global _SAMPLE_OCR_CACHE
    if _SAMPLE_OCR_CACHE is None:
        raw = ensure_sample_plate().read_bytes()
        img_bgr = decode_image_bytes(raw)
        h, w = img_bgr.shape[:2]
        _SAMPLE_OCR_CACHE = {
            "width": w,
            "height": h,
            "regions": detect_text_regions(img_bgr),
        }
    return _SAMPLE_OCR_CACHE


_BOT_CONTROLLER: TelegramBotController | None = None


def get_bot_controller() -> TelegramBotController:
    global _BOT_CONTROLLER
    if _BOT_CONTROLLER is None:
        _BOT_CONTROLLER = TelegramBotController(get_automation_manager())
    return _BOT_CONTROLLER


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_sample_plate()
    get_ocr_engine()
    _get_cached_sample_ocr()
    manager = get_automation_manager()
    bot_controller = get_bot_controller()

    async def _scheduler_loop() -> None:
        while True:
            try:
                await manager.scheduler_tick()
            except Exception:
                pass
            await asyncio.sleep(5.0)

    sched_task = asyncio.create_task(_scheduler_loop())
    tg_task = asyncio.create_task(bot_controller.run_forever())
    try:
        yield
    finally:
        sched_task.cancel()
        tg_task.cancel()
        for task in (sched_task, tg_task):
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="PhoText Local CV & OCR API", version="0.1.0", lifespan=lifespan)

_DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3011",
    "http://127.0.0.1:3011",
]
_ENV_CORS = [
    o.strip().rstrip("/")
    for o in os.getenv("CORS_ORIGINS", "").split(",")
    if o.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_ENV_CORS or _DEFAULT_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "ocrEngine": "rapidocr-onnxruntime",
        "offlineReady": True,
        "hasEnvApiKey": bool(os.getenv("OPENAI_API_KEY")),
    }


@app.get("/api/sample")
def get_sample_plate() -> FileResponse:
    path = ensure_sample_plate()
    return FileResponse(path, media_type="image/png", filename="sample-plate.png")


async def _optional_openai_ocr(
    raw_bytes: bytes, api_key: str
) -> list[dict[str, Any]]:
    """Optional BYO OpenAI Vision fallback when explicitly requested with an API key."""
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    img_bgr = decode_image_bytes(raw_bytes)
    h, w = img_bgr.shape[:2]

    prompt = (
        f"Image dimensions: {w}x{h}px. Return ONLY valid JSON object "
        '{"regions":[{"text":"...","x":0,"y":0,"width":100,"height":30}]} '
        "listing every visible text line in pixel coordinates."
    )
    payload = {
        "model": "gpt-4o-mini",
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    },
                ],
            }
        ],
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    if resp.status_code >= 400:
        raise HTTPException(
            status_code=502,
            detail=f"Optional cloud OCR failed ({resp.status_code}): {resp.text[:240]}",
        )
    data = resp.json()
    content = data["choices"][0]["message"]["content"]
    parsed = json.loads(content)
    regions = []
    for idx, item in enumerate(parsed.get("regions", [])):
        rx = max(0.0, float(item["x"]))
        ry = max(0.0, float(item["y"]))
        rw = max(4.0, float(item["width"]))
        rh = max(4.0, float(item["height"]))
        regions.append(
            {
                "id": f"reg_{idx}",
                "index": idx,
                "text": str(item["text"]).strip(),
                "score": 0.99,
                "pos": [
                    {"x": rx, "y": ry},
                    {"x": rx + rw, "y": ry},
                    {"x": rx + rw, "y": ry + rh},
                    {"x": rx, "y": ry + rh},
                ],
                "x": rx,
                "y": ry,
                "width": rw,
                "height": rh,
                "posW": rw,
                "posH": rh,
                "angle": 0.0,
                "center": {"x": rx + rw / 2.0, "y": ry + rh / 2.0},
            }
        )
    return regions


@app.post("/api/ocr")
async def ocr_endpoint(
    file: UploadFile | None = File(default=None),
    use_sample: bool = Form(default=False),
    provider: str = Form(default="local"),
    x_api_key: str | None = Header(default=None),
) -> dict[str, Any]:
    if use_sample and provider == "local":
        cached = _get_cached_sample_ocr()
        return {
            "width": cached["width"],
            "height": cached["height"],
            "provider": provider,
            "regions": cached["regions"],
        }

    if use_sample:
        raw = ensure_sample_plate().read_bytes()
    elif file is not None:
        raw = await file.read()
    else:
        raise HTTPException(status_code=400, detail="Provide an image file or use_sample=true")

    try:
        img_bgr = decode_image_bytes(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    h, w = img_bgr.shape[:2]
    resolved_key = (x_api_key or os.getenv("OPENAI_API_KEY") or "").strip()

    if provider == "openai":
        if not resolved_key:
            raise HTTPException(
                status_code=400,
                detail="Cloud OCR selected without an API key. Provide X-Api-Key or switch to Local Offline OCR.",
            )
        regions = await _optional_openai_ocr(raw, resolved_key)
    else:
        regions = detect_text_regions(img_bgr)

    return {
        "width": w,
        "height": h,
        "provider": provider,
        "regions": regions,
    }


class RegionPayload(BaseModel):
    imageBase64: str | None = Field(default=None)
    useSample: bool = Field(default=False)
    x: float
    y: float
    width: float
    height: float
    angle: float = 0.0
    text: str = ""


def _decode_b64_bytes(payload_b64: str) -> bytes:
    """Decode raw or data-URL base64 image payload."""
    b64 = payload_b64.split(",", 1)[-1]
    try:
        return base64.b64decode(b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 image payload") from exc


@app.post("/api/region/analyze")
def analyze_region_endpoint(payload: RegionPayload) -> dict[str, Any]:
    if payload.useSample:
        raw = ensure_sample_plate().read_bytes()
    elif payload.imageBase64:
        raw = _decode_b64_bytes(payload.imageBase64)
    else:
        raise HTTPException(status_code=400, detail="Provide imageBase64 or useSample=true")

    try:
        img_bgr = decode_image_bytes(raw)
        return analyze_and_inpaint_region(
            img_bgr,
            x=payload.x,
            y=payload.y,
            width=payload.width,
            height=payload.height,
            angle=payload.angle,
            text=payload.text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


class AutomationConfigPayload(BaseModel):
    enabled: bool | None = None
    scheduleMode: str | None = None
    processingMode: str | None = None
    fixedApplicationFile: str | None = None
    triggerTimes: list[str] | str | None = None
    intervalMinutes: int | None = None
    runAt: str | None = None
    quotaRules: list[dict[str, Any]] | str | None = None
    resetQuotaProgress: bool = False
    inboxDir: str | None = None
    backupDir: str | None = None
    telegramBotToken: str | None = None
    clearBotToken: bool = False
    telegramChatId: str | None = None
    targetUserId: str | None = None
    targetUsername: str | None = None
    recipients: list[dict[str, Any]] | str | None = None
    adminUserIds: list[str] | str | None = None
    autoLoadInUi: bool | None = None


class PushCurrentPayload(BaseModel):
    leftImageBase64: str
    leftFileName: str = "application-proof.png"
    rightImageBase64: str | None = None
    rightFileName: str | None = "withdrawal-proof.png"
    caption: str = ""


@app.get("/api/automation/status")
def automation_status() -> dict[str, Any]:
    return get_automation_manager().get_public_status()


@app.post("/api/automation/config")
def automation_update_config(payload: AutomationConfigPayload) -> dict[str, Any]:
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    try:
        return get_automation_manager().update_config(updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/automation/run-now")
async def automation_run_now() -> dict[str, Any]:
    return await get_automation_manager().run_next_queued_image()


@app.post("/api/automation/push-current")
async def automation_push_current(payload: PushCurrentPayload) -> dict[str, Any]:
    left_bytes = _decode_b64_bytes(payload.leftImageBase64)
    right_bytes = _decode_b64_bytes(payload.rightImageBase64) if payload.rightImageBase64 else None
    try:
        return await get_automation_manager().push_current_output(
            left_bytes=left_bytes,
            left_name=payload.leftFileName,
            right_bytes=right_bytes,
            right_name=payload.rightFileName,
            caption=payload.caption,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/automation/pool/upload")
async def automation_pool_upload(
    files: list[UploadFile] = File(...),
    category: str | None = Form(default=None),
) -> dict[str, Any]:
    if not files:
        raise HTTPException(status_code=400, detail="Select at least one image to upload.")
    mgr = get_automation_manager()
    uploaded: list[dict[str, Any]] = []
    for up in files:
        raw = await up.read()
        if not raw:
            continue
        try:
            saved = mgr.save_local_reference_image(
                raw, up.filename or "reference.jpg", category=category
            )
            uploaded.append(saved)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not uploaded:
        raise HTTPException(status_code=400, detail="No valid images were uploaded.")
    return {"ok": True, "uploaded": uploaded, "status": mgr.get_public_status()}


@app.delete("/api/automation/pool-image")
def automation_pool_delete(file: str) -> dict[str, Any]:
    mgr = get_automation_manager()
    try:
        deleted = mgr.remove_pool_file_by_index_or_name(file)
        return {"ok": True, "deleted": deleted, "status": mgr.get_public_status()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/automation/reset-cycle")
def automation_reset_cycle() -> dict[str, Any]:
    return get_automation_manager().reset_cycle()


@app.post("/api/automation/test-telegram")
async def automation_test_telegram() -> dict[str, Any]:
    try:
        # Flush pending /start updates first so newly messaged @usernames resolve immediately
        await get_bot_controller().poll_once(long_poll_timeout=1)
        return await get_automation_manager().test_telegram()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/automation/run/{run_id}/{kind}")
def automation_run_image(run_id: str, kind: str) -> FileResponse:
    if kind not in ("source", "secondary_source", "edited"):
        raise HTTPException(
            status_code=400, detail="kind must be 'source', 'secondary_source', or 'edited'"
        )
    img_path = get_automation_manager().get_run_image_path(run_id, kind)
    if img_path is None:
        raise HTTPException(status_code=404, detail="Automation run image not found")
    return FileResponse(img_path, filename=img_path.name, headers={"Cache-Control": "no-store"})


@app.get("/api/automation/pool-image")
def automation_pool_image(file: str) -> FileResponse:
    img_path = get_automation_manager().get_pool_file_path(file)
    if img_path is None:
        raise HTTPException(status_code=404, detail="Reference image not found in pool")
    return FileResponse(img_path, filename=img_path.name, headers={"Cache-Control": "no-store"})
