"""Telegram Bot interactive management controller & image uploader for PhoText Local."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from automation import (
    IMAGE_EXTENSIONS,
    AutomationManager,
    _scrub_secret,
    file_tag,
    normalize_username,
    parse_duration_minutes,
)

_BOT_COMMANDS = [
    {"command": "menu", "description": "Open admin panel"},
    {"command": "upload", "description": "Upload images"},
    {"command": "images", "description": "View or delete images"},
    {"command": "schedule", "description": "Daily, duration, or timer"},
    {"command": "run", "description": "Send test proof now"},
    {"command": "setuser", "description": "Set recipient"},
    {"command": "pause", "description": "Pause schedule"},
    {"command": "resume", "description": "Resume schedule"},
    {"command": "cancel", "description": "Cancel prompt"},
]


def _sched_summary(cfg: dict[str, Any]) -> str:
    mode = cfg["scheduleMode"]
    if mode == "daily":
        return f"Daily {', '.join(cfg['triggerTimes'])}"
    if mode == "interval":
        return f"Every {cfg['intervalMinutes']}m"
    return f"Once {cfg['runAt'] or 'unset'}"


def _format_dashboard(status: dict[str, Any]) -> str:
    cfg = status["config"]
    q = status["queue"]
    state_label = "ACTIVE" if cfg["enabled"] else "PAUSED"
    uid = cfg.get("targetUserId") or "Not set"
    uname = cfg.get("targetUsername") or ""
    recipient_str = uname if uname and uid != "Not set" else (f"{uname} (pending)" if uname else str(uid))
    next_trig = status.get("nextTriggerAt") or "Paused"

    lines = [
        f"PhoText Admin [{state_label}]",
        f"Images: {q['count']} | Schedule: {_sched_summary(cfg)}",
        f"Next: {next_trig} | Recipient: {recipient_str}",
    ]
    if status.get("lastRun"):
        lr = status["lastRun"]
        lines.append(f"Last: {lr['sourceFile']} ({lr['telegramStatus']})")
    return "\n".join(lines)


def _format_schedule_text(status: dict[str, Any]) -> str:
    cfg = status["config"]
    q = status["queue"]
    state_label = "ACTIVE" if cfg["enabled"] else "PAUSED"
    next_trig = status.get("nextTriggerAt") or "Paused"
    return (
        f"Schedule [{state_label}]\n"
        f"Current: {_sched_summary(cfg)}\n"
        f"Next: {next_trig} | Cycle #{q['cycleNumber']} ({q['cycleRemainingCount']} left)"
    )


def _build_main_menu(status: dict[str, Any]) -> dict[str, Any]:
    count = int(status["queue"]["count"])
    return {
        "inline_keyboard": [
            [
                {"text": "Upload Image", "callback_data": "cb:ask_upload"},
                {"text": f"Manage Images ({count})", "callback_data": "cb:pool:0"},
            ],
            [
                {"text": "Schedule", "callback_data": "cb:schedule"},
                {"text": "Recipient", "callback_data": "cb:ask_user"},
            ],
            [
                {"text": "Send Test Now", "callback_data": "cb:run"},
                {"text": "Refresh", "callback_data": "cb:refresh"},
            ],
        ]
    }


def _build_schedule_menu(status: dict[str, Any]) -> dict[str, Any]:
    enabled = bool(status["config"]["enabled"])
    toggle_label = "Pause" if enabled else "Enable"
    return {
        "inline_keyboard": [
            [
                {"text": "Set Daily Time", "callback_data": "cb:ask_time"},
                {"text": "Set Duration", "callback_data": "cb:ask_duration"},
            ],
            [
                {"text": "One-Time Timer", "callback_data": "cb:ask_once"},
                {"text": toggle_label, "callback_data": "cb:toggle_sched"},
            ],
            [
                {"text": "Reset Cycle", "callback_data": "cb:reset_cycle_sched"},
                {"text": "Back", "callback_data": "cb:refresh"},
            ],
        ]
    }


def _upload_nav_keyboard(pool_count: int) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": f"Manage Images ({pool_count})", "callback_data": "cb:pool:0"},
                {"text": "Done", "callback_data": "cb:refresh"},
            ]
        ]
    }


_CANCEL_KB = {"inline_keyboard": [[{"text": "Cancel", "callback_data": "cb:cancel"}]]}


def _parse_user_spec(text: str, manager: AutomationManager) -> tuple[str, str]:
    """Parse inputs like '123456789 @rahul', '@rahul 123456789', '123456789', or '@rahul'."""
    tokens = text.strip().split()
    if not tokens:
        raise ValueError("Provide a numeric User ID and/or @username (e.g. 123456789 @rahul).")

    uid = ""
    uname = ""
    for tok in tokens:
        if re.fullmatch(r"-?\d+", tok):
            uid = tok
        elif tok.startswith("@") or re.fullmatch(r"[A-Za-z0-9_]{3,64}", tok):
            uname = normalize_username(tok)
        else:
            raise ValueError(f"Unrecognized user argument '{tok}'.")

    if not uid and uname:
        known = manager.state.get("knownUsersByUsername") or {}
        mapped = known.get(uname.lstrip("@").lower())
        if mapped:
            uid = str(mapped)

    return uid, uname


def _parse_once_datetime(raw: str, now: datetime | None = None) -> str:
    clean = raw.strip()
    cur = now or datetime.now()
    # Allow shorthand 'HH:MM' -> next occurrence today or tomorrow
    if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", clean):
        hh, mm = (int(x) for x in clean.split(":"))
        dt = cur.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if dt <= cur:
            dt = dt + timedelta(days=1)
        return dt.strftime("%Y-%m-%dT%H:%M")

    norm = clean.replace(" ", "T")
    try:
        dt = datetime.fromisoformat(norm)
        return dt.strftime("%Y-%m-%dT%H:%M")
    except ValueError as exc:
        raise ValueError(
            "Invalid date/time. Use YYYY-MM-DD HH:MM (e.g. 2026-12-17 19:30) or HH:MM."
        ) from exc


class TelegramBotController:
    """Processes incoming Telegram updates (uploads, inline menu taps, commands)."""

    def __init__(self, manager: AutomationManager) -> None:
        self.manager = manager
        self._album_batches: dict[str, dict[str, Any]] = {}
        self._verified_token: str = ""

    async def _api_post(
        self, method: str, payload: dict[str, Any]
    ) -> dict[str, Any] | None:
        token = self.manager.effective_bot_token()
        if not token:
            return None
        try:
            async with self.manager.make_http_client(timeout=20.0) as client:
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/{method}",
                    json=payload,
                )
            return resp.json()
        except Exception as exc:
            _ = _scrub_secret(str(exc), token)
            return None

    async def _send_text(
        self,
        chat_id: int | str,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> int | None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text[:4096]}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        res = await self._api_post("sendMessage", payload)
        if res and res.get("ok"):
            return res["result"].get("message_id")
        return None

    async def _edit_text(
        self,
        chat_id: int | str,
        message_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text[:4096],
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._api_post("editMessageText", payload)

    async def _edit_caption(
        self,
        chat_id: int | str,
        message_id: int,
        caption: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": message_id,
            "caption": caption[:1024],
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self._api_post("editMessageCaption", payload)

    async def _send_upload_prompt(self, chat_id: int | str, user_id: str) -> None:
        self._set_pending(user_id, "await_upload")
        total = len(self.manager.list_queued_files())
        await self._send_text(
            chat_id,
            f"Send photos or image files here to add.\nPool: {total} image(s)",
            reply_markup=_upload_nav_keyboard(total),
        )

    async def _send_schedule_menu(
        self,
        chat_id: int | str,
        prefix: str = "",
        edit_msg_id: int | None = None,
    ) -> None:
        st = self.manager.get_public_status()
        body = f"{prefix}\n\n{_format_schedule_text(st)}".strip() if prefix else _format_schedule_text(st)
        kb = _build_schedule_menu(st)
        if edit_msg_id is not None:
            await self._edit_text(chat_id, edit_msg_id, body, reply_markup=kb)
        else:
            await self._send_text(chat_id, body, reply_markup=kb)

    async def _send_menu(
        self,
        chat_id: int | str,
        prefix: str = "",
        edit_msg_id: int | None = None,
    ) -> None:
        st = self.manager.get_public_status()
        body = f"{prefix}\n\n{_format_dashboard(st)}".strip() if prefix else _format_dashboard(st)
        kb = _build_main_menu(st)
        if edit_msg_id is not None:
            await self._edit_text(chat_id, edit_msg_id, body, reply_markup=kb)
        else:
            await self._send_text(chat_id, body, reply_markup=kb)

    def _set_pending(self, user_id: str, action: str | None) -> None:
        pending = dict(self.manager.state.get("pendingActions") or {})
        if action is None:
            pending.pop(user_id, None)
        else:
            pending[user_id] = action
        self.manager.state["pendingActions"] = pending
        self.manager._save_state()

    async def _handle_pool_page(
        self,
        chat_id: int | str,
        page: int,
        edit_msg_id: int | None = None,
        notice: str = "",
    ) -> None:
        files = self.manager.list_queued_files()
        per_page = 5
        total = len(files)
        max_page = max(0, (total - 1) // per_page)
        page = max(0, min(page, max_page))
        start = page * per_page
        chunk = files[start : start + per_page]

        prefix = f"{notice.strip()}\n" if notice.strip() else ""
        buttons: list[list[dict[str, str]]] = []
        if not files:
            text = prefix + "No images stored."
        else:
            for offset, p in enumerate(chunk):
                idx = start + offset + 1
                tag = file_tag(p.name)
                short = p.name if len(p.name) <= 18 else f"{p.name[:11]}..{p.suffix}"
                buttons.append(
                    [
                        {"text": f"View #{idx} {short}", "callback_data": f"cb:view:{page}:{tag}"},
                        {"text": f"Delete #{idx}", "callback_data": f"cb:del:{page}:{tag}"},
                    ]
                )
            text = prefix + f"Images: {total} · Page {page + 1}/{max_page + 1}"

        nav_row = []
        if page > 0:
            nav_row.append({"text": "Prev", "callback_data": f"cb:pool:{page - 1}"})
        if start + per_page < total:
            nav_row.append({"text": "Next", "callback_data": f"cb:pool:{page + 1}"})
        if nav_row:
            buttons.append(nav_row)

        action_row = [{"text": "+ Upload", "callback_data": "cb:ask_upload"}]
        if total > 0:
            action_row.append({"text": f"Clear All ({total})", "callback_data": f"cb:clear_ask:{page}"})
        buttons.append(action_row)
        buttons.append([{"text": "Back", "callback_data": "cb:refresh"}])
        kb = {"inline_keyboard": buttons}

        if edit_msg_id is not None:
            await self._edit_text(chat_id, edit_msg_id, text, reply_markup=kb)
        else:
            await self._send_text(chat_id, text, reply_markup=kb)

    def _find_pool_file_by_tag(self, tag: str) -> tuple[int, Path, bool] | None:
        files = self.manager.list_queued_files()
        remaining = set(self.manager.state.get("cycleRemainingFiles") or [])
        for idx, p in enumerate(files, start=1):
            if file_tag(p.name) == tag:
                return idx, p, (p.name in remaining)
        return None

    async def _execute_config_action(
        self, kind: str, arg: str, user_id: str, chat_id: int | str
    ) -> str:
        if kind == "time":
            self.manager.update_config(
                {"scheduleMode": "daily", "triggerTimes": arg, "enabled": True}
            )
            return f"Updated Daily: {', '.join(self.manager.config['triggerTimes'])}"
        if kind == "duration":
            mins = parse_duration_minutes(arg)
            self.manager.update_config(
                {"scheduleMode": "interval", "intervalMinutes": mins, "enabled": True}
            )
            return f"Updated Duration: every {mins}m"
        if kind == "once":
            iso_dt = _parse_once_datetime(arg)
            self.manager.update_config(
                {"scheduleMode": "once", "runAt": iso_dt, "enabled": True}
            )
            return f"Updated Timer: {iso_dt.replace('T', ' ')}"
        if kind == "user":
            uid, uname = _parse_user_spec(arg, self.manager)
            patch: dict[str, Any] = {}
            if uid:
                patch["targetUserId"] = uid
            if uname:
                patch["targetUsername"] = uname
            elif uid:
                patch["targetUsername"] = ""
            self.manager.update_config(patch)
            who = uname or uid
            if uname and not uid:
                return f"Saved {uname}. Have them press /start on this bot once."
            return f"Recipient: {who}"
        return "Done"

    async def _handle_callback(self, cb: dict[str, Any]) -> None:
        cb_id = cb["id"]
        user = cb["from"]
        user_id = str(user["id"])
        username = user.get("username")
        self.manager.register_telegram_user(user_id, username)
        msg = cb.get("message") or {}
        chat_id = msg.get("chat", {}).get("id", user["id"])
        msg_id = msg.get("message_id")
        is_photo_msg = bool(msg.get("photo"))
        reply_edit_id = None if is_photo_msg else msg_id
        data = str(cb.get("data") or "")

        if not self.manager.is_admin_user(user_id):
            await self._api_post("answerCallbackQuery", {"callback_query_id": cb_id})
            await self._send_text(chat_id, "Admin access required.")
            return

        if data not in ("cb:ask_upload", "cb:ask_time", "cb:ask_duration", "cb:ask_once", "cb:ask_user"):
            if (self.manager.state.get("pendingActions") or {}).get(user_id):
                self._set_pending(user_id, None)

        cb_notice = ""
        try:
            if data in ("cb:refresh", "cb:cancel"):
                await self._send_menu(chat_id, edit_msg_id=reply_edit_id)
            elif data == "cb:schedule":
                await self._send_schedule_menu(chat_id, edit_msg_id=reply_edit_id)
            elif data == "cb:toggle_sched":
                next_enabled = not bool(self.manager.config.get("enabled"))
                self.manager.update_config({"enabled": next_enabled})
                await self._send_schedule_menu(
                    chat_id,
                    prefix=f"Schedule {'ACTIVE' if next_enabled else 'PAUSED'}.",
                    edit_msg_id=reply_edit_id,
                )
                cb_notice = "Schedule active" if next_enabled else "Schedule paused"
            elif data == "cb:reset_cycle_sched":
                self.manager.reset_cycle()
                await self._send_schedule_menu(
                    chat_id,
                    prefix="Cycle reset.",
                    edit_msg_id=reply_edit_id,
                )
                cb_notice = "Cycle reset"
            elif data == "cb:toggle":
                next_enabled = not bool(self.manager.config.get("enabled"))
                self.manager.update_config({"enabled": next_enabled})
                await self._send_menu(
                    chat_id,
                    prefix=f"Schedule {'ACTIVE' if next_enabled else 'PAUSED'}.",
                    edit_msg_id=reply_edit_id,
                )
                cb_notice = "Schedule active" if next_enabled else "Schedule paused"
            elif data == "cb:reset_cycle":
                self.manager.reset_cycle()
                await self._send_menu(
                    chat_id,
                    prefix="Cycle reset.",
                    edit_msg_id=reply_edit_id,
                )
                cb_notice = "Cycle reset"
            elif data == "cb:ask_upload":
                await self._send_upload_prompt(chat_id, user_id)
            elif data.startswith("cb:pool:"):
                parts = data.split(":")
                page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                await self._handle_pool_page(chat_id, page, edit_msg_id=reply_edit_id)
            elif data.startswith("cb:view:"):
                parts = data.split(":", 3)
                page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                tag = parts[3] if len(parts) > 3 else ""
                match = self._find_pool_file_by_tag(tag)
                if match is None:
                    await self._handle_pool_page(
                        chat_id,
                        page,
                        edit_msg_id=reply_edit_id,
                        notice="Image already removed.",
                    )
                    cb_notice = "Not found"
                else:
                    idx, path, _ = match
                    try:
                        raw = path.read_bytes()
                        sent = await self.manager.send_photo_bytes(
                            chat_id,
                            raw,
                            path.name,
                            caption=f"#{idx} · {path.name}",
                            reply_markup={
                                "inline_keyboard": [
                                    [
                                        {
                                            "text": f"Delete #{idx}",
                                            "callback_data": f"cb:vdel:{page}:{tag}",
                                        },
                                        {
                                            "text": "Back",
                                            "callback_data": f"cb:pool:{page}",
                                        },
                                    ]
                                ]
                            },
                        )
                        if sent["status"] != "sent":
                            await self._send_text(
                                chat_id,
                                f"Preview failed ({path.name}): {sent['message']}",
                            )
                            cb_notice = "Preview failed"
                        else:
                            cb_notice = f"Preview #{idx}"
                    except OSError as exc:
                        await self._send_text(chat_id, f"Read error: {exc}")
                        cb_notice = "Read error"
            elif data.startswith("cb:del:") or data.startswith("cb:vdel:"):
                parts = data.split(":", 3)
                from_preview = data.startswith("cb:vdel:")
                page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                tag = parts[3] if len(parts) > 3 else ""
                try:
                    removed = self.manager.remove_pool_file_by_index_or_name(
                        tag, expected_tag=tag
                    )
                    notice = f"Deleted: {removed}"
                    cb_notice = "Deleted"
                except ValueError:
                    notice = "Already removed."
                    cb_notice = "Already removed"

                if from_preview and is_photo_msg and msg_id is not None:
                    await self._edit_caption(
                        chat_id,
                        msg_id,
                        notice,
                        reply_markup={
                            "inline_keyboard": [
                                [
                                    {"text": "Manage Images", "callback_data": f"cb:pool:{page}"},
                                    {"text": "Menu", "callback_data": "cb:refresh"},
                                ]
                            ]
                        },
                    )
                else:
                    await self._handle_pool_page(
                        chat_id, page, edit_msg_id=reply_edit_id, notice=notice
                    )
            elif data.startswith("cb:clear_ask:"):
                parts = data.split(":")
                page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
                total = len(self.manager.list_queued_files())
                if total == 0:
                    await self._handle_pool_page(
                        chat_id, 0, edit_msg_id=reply_edit_id, notice="No images stored."
                    )
                else:
                    confirm_text = f"Delete all {total} images?"
                    confirm_kb = {
                        "inline_keyboard": [
                            [
                                {"text": f"Yes, Delete All ({total})", "callback_data": "cb:clear_yes"},
                                {"text": "Cancel", "callback_data": f"cb:pool:{page}"},
                            ]
                        ]
                    }
                    if reply_edit_id is not None:
                        await self._edit_text(
                            chat_id, reply_edit_id, confirm_text, reply_markup=confirm_kb
                        )
                    else:
                        await self._send_text(chat_id, confirm_text, reply_markup=confirm_kb)
            elif data == "cb:clear_yes":
                cnt = self.manager.clear_pool()
                cb_notice = f"Cleared {cnt}"
                await self._handle_pool_page(
                    chat_id,
                    0,
                    edit_msg_id=reply_edit_id,
                    notice=f"Cleared {cnt} image(s).",
                )
            elif data == "cb:run":
                res = await self.manager.run_next_queued_image()
                if not res.get("ok"):
                    await self._send_menu(
                        chat_id, prefix=str(res.get("detail")), edit_msg_id=reply_edit_id
                    )
                else:
                    r = res["run"]
                    await self._send_menu(
                        chat_id,
                        prefix=f"Sent {r['sourceFile']} ({r['telegramStatus']})",
                        edit_msg_id=reply_edit_id,
                    )
                    cb_notice = f"Status: {r['telegramStatus']}"
            elif data == "cb:ask_time":
                self._set_pending(user_id, "await_time")
                await self._send_text(
                    chat_id,
                    "Send daily time(s) in 24h HH:MM\nExample: 09:30 or 09:30, 17:30",
                    reply_markup=_CANCEL_KB,
                )
            elif data == "cb:ask_duration":
                self._set_pending(user_id, "await_duration")
                await self._send_text(
                    chat_id,
                    "Send interval duration\nExample: 30m or 2h",
                    reply_markup=_CANCEL_KB,
                )
            elif data == "cb:ask_once":
                self._set_pending(user_id, "await_once")
                await self._send_text(
                    chat_id,
                    "Send date & time\nExample: 19:30 or 2026-12-17 19:30",
                    reply_markup=_CANCEL_KB,
                )
            elif data == "cb:ask_user":
                self._set_pending(user_id, "await_user")
                await self._send_text(
                    chat_id,
                    "Send recipient @username or User ID\nExample: @Go_Pay_support",
                    reply_markup=_CANCEL_KB,
                )
        except ValueError as exc:
            cb_notice = str(exc)[:180]
            await self._send_text(chat_id, f"Error: {exc}")
        finally:
            cb_payload: dict[str, Any] = {"callback_query_id": cb_id}
            if cb_notice:
                cb_payload["text"] = cb_notice[:180]
            await self._api_post("answerCallbackQuery", cb_payload)

    async def _handle_media_upload(self, msg: dict[str, Any], chat_id: int | str) -> None:
        photo_sizes = msg.get("photo")
        doc = msg.get("document")
        file_id = ""
        file_unique_id = ""
        ext = ".jpg"

        if photo_sizes and isinstance(photo_sizes, list):
            largest = photo_sizes[-1]
            file_id = str(largest.get("file_id") or "")
            file_unique_id = str(largest.get("file_unique_id") or "")
        elif doc and isinstance(doc, dict):
            doc_name = str(doc.get("file_name") or "")
            doc_ext = Path(doc_name).suffix.lower()
            doc_mime = str(doc.get("mime_type") or "").lower()
            if doc_mime.startswith("image/") or doc_ext in IMAGE_EXTENSIONS:
                file_id = str(doc.get("file_id") or "")
                file_unique_id = str(doc.get("file_unique_id") or "")
                ext = doc_ext if doc_ext in IMAGE_EXTENSIONS else ".png"
            else:
                await self._send_text(
                    chat_id,
                    "Send an image file (PNG, JPG, WEBP, BMP).",
                    reply_markup=_upload_nav_keyboard(len(self.manager.list_queued_files())),
                )
                return
        else:
            return

        if not file_id:
            return

        try:
            res = await self.manager.ingest_telegram_file(file_id, file_unique_id, ext)
        except ValueError as exc:
            await self._send_text(chat_id, f"Upload failed: {exc}")
            return

        nav_kb = _upload_nav_keyboard(res["poolCount"])
        mg_id = str(msg.get("media_group_id") or "")
        if mg_id:
            if len(self._album_batches) > 50:
                self._album_batches.clear()
            batch = self._album_batches.get(mg_id)
            if batch is None:
                bot_msg_id = await self._send_text(
                    chat_id,
                    f"Added 1 image (Pool: {res['poolCount']})",
                    reply_markup=nav_kb,
                )
                self._album_batches[mg_id] = {
                    "count": 1,
                    "chat_id": chat_id,
                    "message_id": bot_msg_id,
                }
            else:
                batch["count"] += 1
                if batch["message_id"]:
                    await self._edit_text(
                        batch["chat_id"],
                        batch["message_id"],
                        f"Added {batch['count']} image(s) (Pool: {res['poolCount']})",
                        reply_markup=nav_kb,
                    )
            return

        if res.get("duplicate"):
            await self._send_text(
                chat_id,
                f"Already in pool ({res['poolCount']})",
                reply_markup=nav_kb,
            )
        else:
            await self._send_text(
                chat_id,
                f"Added (Pool: {res['poolCount']})",
                reply_markup=nav_kb,
            )

    async def _handle_message(self, msg: dict[str, Any]) -> None:
        user = msg.get("from") or {}
        if not user:
            return
        user_id = str(user["id"])
        username = user.get("username")
        chat_id = msg.get("chat", {}).get("id", user["id"])
        self.manager.register_telegram_user(user_id, username)

        text = str(msg.get("text") or "").strip()
        cmd = text.split()[0].lower().split("@")[0] if text.startswith("/") else ""
        arg = text.split(maxsplit=1)[1].strip() if len(text.split(maxsplit=1)) > 1 else ""

        if cmd in ("/start", "/menu", "/done"):
            claimed = self.manager.claim_first_admin_if_empty(user_id)
            if not self.manager.is_admin_user(user_id):
                await self._send_text(chat_id, f"Registered (ID: {user_id}).")
                return
            self._set_pending(user_id, None)
            prefix = "Admin linked." if claimed else ""
            await self._send_menu(chat_id, prefix=prefix)
            return

        if not self.manager.is_admin_user(user_id):
            if text or msg.get("photo") or msg.get("document"):
                await self._send_text(
                    chat_id,
                    f"Unauthorized: admin access only. ID: {user_id}",
                )
            return

        # Photo or document upload -> store persistently on local server
        if msg.get("photo") or msg.get("document"):
            await self._handle_media_upload(msg, chat_id)
            return

        if not text:
            return

        if cmd == "/cancel":
            self._set_pending(user_id, None)
            await self._send_menu(chat_id, prefix="Cancelled.")
            return

        # Resolve pending inline button prompt replies
        pending = (self.manager.state.get("pendingActions") or {}).get(user_id)
        if pending and not cmd:
            if pending == "await_upload":
                total = len(self.manager.list_queued_files())
                await self._send_text(
                    chat_id,
                    "Send a photo or image file, or tap Done.",
                    reply_markup=_upload_nav_keyboard(total),
                )
                return
            action_map = {
                "await_time": "time",
                "await_duration": "duration",
                "await_once": "once",
                "await_user": "user",
            }
            kind = action_map.get(pending)
            if kind:
                try:
                    msg_out = await self._execute_config_action(kind, text, user_id, chat_id)
                    self._set_pending(user_id, None)
                    await self._send_menu(chat_id, prefix=msg_out)
                except ValueError as exc:
                    await self._send_text(chat_id, f"Invalid input: {exc}", reply_markup=_CANCEL_KB)
                return

        try:
            if cmd == "/status":
                await self._send_menu(chat_id)
            elif cmd == "/schedule":
                await self._send_schedule_menu(chat_id)
            elif cmd in ("/upload", "/add"):
                await self._send_upload_prompt(chat_id, user_id)
            elif cmd == "/pause":
                self.manager.update_config({"enabled": False})
                await self._send_menu(chat_id, prefix="Schedule PAUSED.")
            elif cmd == "/resume":
                self.manager.update_config({"enabled": True})
                await self._send_menu(chat_id, prefix="Schedule ACTIVE.")
            elif cmd == "/settime":
                if not arg:
                    raise ValueError("Usage: /settime 09:30, 17:30")
                note = await self._execute_config_action("time", arg, user_id, chat_id)
                await self._send_menu(chat_id, prefix=note)
            elif cmd == "/setduration":
                if not arg:
                    raise ValueError("Usage: /setduration 30m")
                note = await self._execute_config_action("duration", arg, user_id, chat_id)
                await self._send_menu(chat_id, prefix=note)
            elif cmd == "/once":
                if not arg:
                    raise ValueError("Usage: /once 19:30")
                note = await self._execute_config_action("once", arg, user_id, chat_id)
                await self._send_menu(chat_id, prefix=note)
            elif cmd == "/setuser":
                if not arg:
                    raise ValueError("Usage: /setuser @username")
                note = await self._execute_config_action("user", arg, user_id, chat_id)
                await self._send_menu(chat_id, prefix=note)
            elif cmd == "/run":
                res = await self.manager.run_next_queued_image()
                if not res.get("ok"):
                    await self._send_text(chat_id, str(res.get("detail")))
                else:
                    r = res["run"]
                    await self._send_menu(
                        chat_id,
                        prefix=f"Sent {r['sourceFile']} ({r['telegramStatus']})",
                    )
            elif cmd in ("/list", "/images", "/pool"):
                pg = int(arg) - 1 if arg.isdigit() else 0
                await self._handle_pool_page(chat_id, pg)
            elif cmd == "/delete":
                if not arg:
                    raise ValueError("Usage: /delete <number>")
                removed = self.manager.remove_pool_file_by_index_or_name(arg)
                await self._send_menu(chat_id, prefix=f"Deleted: {removed}")
            elif cmd == "/resetcycle":
                self.manager.reset_cycle()
                await self._send_menu(chat_id, prefix="Cycle reset.")
            elif cmd == "/clearpool":
                cnt = self.manager.clear_pool()
                await self._send_menu(chat_id, prefix=f"Cleared {cnt} image(s).")
            else:
                await self._send_menu(chat_id)
        except ValueError as exc:
            await self._send_text(chat_id, f"Error: {exc}")

    async def process_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            await self._handle_callback(update["callback_query"])
        elif "message" in update:
            await self._handle_message(update["message"])

    async def _ensure_bot_ready(self, token: str) -> None:
        """Verify token via getMe and clear any leftover webhook that blocks getUpdates."""
        if self._verified_token == token:
            return
        async with self.manager.make_http_client(timeout=15.0) as client:
            me_resp = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            me_json = me_resp.json()
            if me_json.get("ok"):
                self.manager.state["botUsername"] = me_json["result"].get("username", "")
                self.manager.state["telegramPollerError"] = ""
            await client.post(
                f"https://api.telegram.org/bot{token}/deleteWebhook",
                json={"drop_pending_updates": False},
            )
            try:
                await client.post(
                    f"https://api.telegram.org/bot{token}/setMyCommands",
                    json={"commands": _BOT_COMMANDS},
                )
            except Exception:
                pass
        self._verified_token = token
        self.manager._save_state()

    async def poll_once(self, long_poll_timeout: int = 20) -> int:
        """Fetch and handle pending Telegram updates once; returns count processed."""
        token = self.manager.effective_bot_token()
        if not token:
            return 0

        await self._ensure_bot_ready(token)
        offset = int(self.manager.state.get("lastTelegramUpdateId") or 0) + 1
        try:
            async with self.manager.make_http_client(
                timeout=float(long_poll_timeout + 10)
            ) as client:
                resp = await client.get(
                    f"https://api.telegram.org/bot{token}/getUpdates",
                    params={
                        "offset": offset,
                        "timeout": long_poll_timeout,
                        "allowed_updates": '["message","callback_query"]',
                    },
                )
                data = resp.json()
                # If a webhook was re-enabled externally, delete it and retry immediately
                if not data.get("ok") and (
                    data.get("error_code") == 409
                    or "webhook" in str(data.get("description", "")).lower()
                ):
                    await client.post(
                        f"https://api.telegram.org/bot{token}/deleteWebhook",
                        json={"drop_pending_updates": False},
                    )
                    resp = await client.get(
                        f"https://api.telegram.org/bot{token}/getUpdates",
                        params={
                            "offset": offset,
                            "timeout": long_poll_timeout,
                            "allowed_updates": '["message","callback_query"]',
                        },
                    )
                    data = resp.json()
        except Exception as exc:
            self.manager.state["telegramPollerError"] = _scrub_secret(str(exc), token)
            self.manager._save_state()
            return 0

        if not data.get("ok"):
            desc = _scrub_secret(str(data.get("description") or "Telegram poll error"), token)
            self.manager.state["telegramPollerError"] = desc
            self.manager._save_state()
            return 0

        if self.manager.state.get("telegramPollerError"):
            self.manager.state["telegramPollerError"] = ""
            self.manager._save_state()

        updates = data.get("result") or []
        for upd in updates:
            uid = int(upd.get("update_id") or 0)
            if uid > int(self.manager.state.get("lastTelegramUpdateId") or 0):
                self.manager.state["lastTelegramUpdateId"] = uid
                self.manager._save_state()
            await self.process_update(upd)

        return len(updates)

    async def run_forever(self) -> None:
        while True:
            token = self.manager.effective_bot_token()
            if not token:
                await asyncio.sleep(3.0)
                continue
            await self.poll_once(long_poll_timeout=20)
            await asyncio.sleep(0.5)
