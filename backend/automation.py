"""Server-side queue watcher, non-repeating random cycle loop, backup archiver, and Telegram delivery."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from auto_renderer import process_image_headless
from cv_pipeline import decode_image_bytes

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_INBOX_DIR = ROOT_DIR / "automation" / "inbox"
DEFAULT_BACKUP_DIR = ROOT_DIR / "automation" / "backup"
DATA_DIR = Path(__file__).resolve().parent / "automation_data"
CONFIG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "state.json"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_TIME_SLOT_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_SYS_RNG = random.SystemRandom()


def _mask_token(token: str) -> str:
    clean = token.strip()
    if not clean:
        return ""
    if len(clean) <= 6:
        return "******"
    return f"******{clean[-4:]}"


def file_tag(name: str) -> str:
    """Stable short 8-char identifier for callback_data (stays well under 64 bytes)."""
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]


def _scrub_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _validate_and_prepare_dirs(inbox_str: str, backup_str: str) -> tuple[Path, Path]:
    if not inbox_str.strip() or not backup_str.strip():
        raise ValueError("Inbox and Backup folder paths cannot be empty.")

    inbox = Path(inbox_str.strip()).expanduser().resolve()
    backup = Path(backup_str.strip()).expanduser().resolve()

    if inbox == backup or backup in inbox.parents or inbox in backup.parents:
        raise ValueError(
            "Inbox folder and Backup folder must be separate (cannot overlap or nest inside each other)."
        )

    inbox.mkdir(parents=True, exist_ok=True)
    backup.mkdir(parents=True, exist_ok=True)
    (backup / "originals").mkdir(parents=True, exist_ok=True)
    (backup / "edited").mkdir(parents=True, exist_ok=True)
    return inbox, backup


def normalize_trigger_times(raw_times: list[str] | str) -> list[str]:
    if isinstance(raw_times, str):
        items = [s.strip() for s in raw_times.split(",") if s.strip()]
    else:
        items = [str(s).strip() for s in raw_times if str(s).strip()]

    normalized: list[str] = []
    seen: set[str] = set()
    for clean in items:
        m = _TIME_SLOT_RE.match(clean)
        if not m:
            raise ValueError(
                f"Invalid trigger time '{clean}'. Use 24h HH:MM format (e.g. 09:30 or 17:45)."
            )
        hhmm = f"{int(m.group(1)):02d}:{m.group(2)}"
        if hhmm not in seen:
            seen.add(hhmm)
            normalized.append(hhmm)
    return sorted(normalized)


def parse_duration_minutes(raw_value: str | int) -> int:
    """Parse durations like '30m', '2h', '45', or '1h30m' into integer minutes (1..10080)."""
    if isinstance(raw_value, int):
        mins = raw_value
    else:
        clean = raw_value.strip().lower()
        m = re.fullmatch(r"(?:(\d+)\s*h(?:ours?|rs?)?\s*)?(?:(\d+)\s*m(?:in(?:utes?|s)?)?)?", clean)
        if m and (m.group(1) or m.group(2)):
            mins = int(m.group(1) or 0) * 60 + int(m.group(2) or 0)
        elif clean.isdigit():
            mins = int(clean)
        else:
            raise ValueError(
                f"Invalid duration '{raw_value}'. Use minutes or hours (e.g. 30m, 2h, or 45)."
            )
    if mins < 1 or mins > 10080:
        raise ValueError("Duration must be between 1 minute and 10080 minutes (7 days).")
    return mins


def normalize_username(raw: str | None) -> str:
    clean = str(raw or "").strip().lstrip("@")
    if not clean:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", clean):
        raise ValueError(
            f"Invalid Telegram username '@{clean}'. Use letters, digits, or underscores."
        )
    return f"@{clean}"


def parse_admin_ids(raw: list[str] | str | None) -> list[str]:
    if raw is None:
        return []
    parts = (
        [s.strip() for s in raw.split(",") if s.strip()]
        if isinstance(raw, str)
        else [str(s).strip() for s in raw if str(s).strip()]
    )
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        if not re.fullmatch(r"-?\d+", p):
            raise ValueError(f"Admin User ID '{p}' must be a numeric Telegram ID.")
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def default_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "scheduleMode": "daily",
        "triggerTimes": ["09:00"],
        "intervalMinutes": 60,
        "runAt": "",
        "inboxDir": str(DEFAULT_INBOX_DIR),
        "backupDir": str(DEFAULT_BACKUP_DIR),
        "telegramBotToken": "",
        "telegramChatId": "",
        "targetUserId": "",
        "targetUsername": "",
        "adminUserIds": [],
        "autoLoadInUi": True,
    }


def default_state() -> dict[str, Any]:
    return {
        "lastTriggeredSlot": "",
        "lastIntervalRunEpoch": 0.0,
        "lastRun": None,
        "runCounter": 0,
        "cycleNumber": 0,
        "cycleRemainingFiles": [],
        "knownPoolFiles": [],
        "lastTelegramUpdateId": 0,
        "botUsername": "",
        "telegramPollerError": "",
        "knownUsersByUsername": {},
        "pendingActions": {},
        "history": [],
    }


class AutomationManager:
    """Thread-safe / asyncio-safe coordinator for scheduled non-repeating loops and Telegram management."""

    def __init__(
        self,
        config_path: Path = CONFIG_PATH,
        state_path: Path = STATE_PATH,
        http_client_factory: Any = None,
    ) -> None:
        self.config_path = config_path
        self.state_path = state_path
        self.http_client_factory = http_client_factory
        self._lock = asyncio.Lock()

        self.config = default_config()
        self.state = default_state()
        self._load_persisted()

    def _load_persisted(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)

        if self.config_path.exists():
            try:
                saved = json.loads(self.config_path.read_text(encoding="utf-8"))
                self.config.update(saved)
            except Exception:
                pass
        else:
            self._save_config()

        # Backward compatibility: sync legacy telegramChatId <-> targetUserId
        if self.config.get("telegramChatId") and not self.config.get("targetUserId"):
            self.config["targetUserId"] = str(self.config["telegramChatId"]).strip()
        elif self.config.get("targetUserId") and not self.config.get("telegramChatId"):
            self.config["telegramChatId"] = str(self.config["targetUserId"]).strip()

        if self.state_path.exists():
            try:
                saved_st = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.state.update(saved_st)
            except Exception:
                pass
        else:
            self._save_state()

        try:
            _validate_and_prepare_dirs(self.config["inboxDir"], self.config["backupDir"])
        except Exception:
            self.config["inboxDir"] = str(DEFAULT_INBOX_DIR)
            self.config["backupDir"] = str(DEFAULT_BACKUP_DIR)
            _validate_and_prepare_dirs(self.config["inboxDir"], self.config["backupDir"])

    def _save_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(self.config, indent=2), encoding="utf-8")

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def make_http_client(self, timeout: float = 30.0) -> Any:
        if self.http_client_factory:
            return self.http_client_factory()
        return httpx.AsyncClient(timeout=timeout)

    def effective_bot_token(self) -> str:
        return (self.config.get("telegramBotToken") or os.getenv("TELEGRAM_BOT_TOKEN") or "").strip()

    def effective_target_recipient(self) -> tuple[str, str]:
        """Return (resolved_chat_id, display_username)."""
        uid = str(
            self.config.get("targetUserId")
            or self.config.get("telegramChatId")
            or os.getenv("TELEGRAM_CHAT_ID")
            or ""
        ).strip()
        uname = str(self.config.get("targetUsername") or "").strip()

        if not uid and uname:
            known = self.state.get("knownUsersByUsername") or {}
            mapped = known.get(uname.lstrip("@").lower())
            if mapped:
                uid = str(mapped)
        return uid, uname

    def effective_admin_ids(self) -> set[str]:
        env_ids = parse_admin_ids(os.getenv("TELEGRAM_ADMIN_IDS", ""))
        cfg_ids = [str(x) for x in (self.config.get("adminUserIds") or []) if str(x).strip()]
        return set(env_ids) | set(cfg_ids)

    def is_admin_user(self, user_id: str | int) -> bool:
        admins = self.effective_admin_ids()
        if not admins:
            return False
        return str(user_id) in admins

    def register_telegram_user(self, user_id: int | str, username: str | None) -> bool:
        """Record username -> chat_id mapping and auto-link matching targetUsername."""
        changed = False
        uid_str = str(user_id).strip()
        if username:
            key = username.lstrip("@").lower()
            known = dict(self.state.get("knownUsersByUsername") or {})
            if known.get(key) != uid_str:
                known[key] = uid_str
                self.state["knownUsersByUsername"] = known
                changed = True

            target_uname = str(self.config.get("targetUsername") or "").lstrip("@").lower()
            if target_uname and target_uname == key and self.config.get("targetUserId") != uid_str:
                self.config["targetUserId"] = uid_str
                self.config["telegramChatId"] = uid_str
                self._save_config()
        if changed:
            self._save_state()
        return changed

    def claim_first_admin_if_empty(self, user_id: int | str) -> bool:
        if self.effective_admin_ids():
            return False
        uid_str = str(user_id).strip()
        self.config["adminUserIds"] = [uid_str]
        if not self.config.get("targetUserId") and not self.config.get("targetUsername"):
            self.config["targetUserId"] = uid_str
            self.config["telegramChatId"] = uid_str
        self._save_config()
        return True

    def list_queued_files(self) -> list[Path]:
        inbox = Path(self.config["inboxDir"])
        if not inbox.exists() or not inbox.is_dir():
            return []
        files = [
            p
            for p in inbox.iterdir()
            if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
        ]
        return sorted(files, key=lambda p: p.name.lower())

    def _sync_cycle_state(self, refill_if_empty: bool = False) -> list[str]:
        """Keep cycleRemainingFiles aligned with inboxDir without deleting reference files."""
        all_names = [p.name for p in self.list_queued_files()]
        all_set = set(all_names)
        if not all_names:
            self.state["cycleRemainingFiles"] = []
            self.state["knownPoolFiles"] = []
            return []

        remaining = [
            n for n in (self.state.get("cycleRemainingFiles") or []) if n in all_set
        ]
        known_set = set(self.state.get("knownPoolFiles") or [])
        newly_added = [n for n in all_names if n not in known_set and n not in remaining]

        for name in newly_added:
            pos = _SYS_RNG.randint(0, len(remaining)) if remaining else 0
            remaining.insert(pos, name)

        if int(self.state.get("cycleNumber") or 0) == 0 and remaining:
            self.state["cycleNumber"] = 1

        if refill_if_empty and not remaining:
            remaining = list(all_names)
            _SYS_RNG.shuffle(remaining)
            last_src = (self.state.get("lastRun") or {}).get("sourceFile")
            if len(remaining) > 1 and last_src and remaining[0] == last_src:
                remaining[0], remaining[-1] = remaining[-1], remaining[0]
            self.state["cycleNumber"] = int(self.state.get("cycleNumber") or 0) + 1

        self.state["knownPoolFiles"] = all_names
        self.state["cycleRemainingFiles"] = remaining
        return remaining

    def reset_cycle(self) -> dict[str, Any]:
        """Start a fresh shuffled cycle across all server reference images."""
        all_names = [p.name for p in self.list_queued_files()]
        shuffled = list(all_names)
        if shuffled:
            _SYS_RNG.shuffle(shuffled)
            self.state["cycleNumber"] = int(self.state.get("cycleNumber") or 0) + 1
        self.state["knownPoolFiles"] = all_names
        self.state["cycleRemainingFiles"] = shuffled
        self._save_state()
        return self.get_public_status()

    def clear_pool(self) -> int:
        """Delete all reference images in inboxDir when explicitly requested via /clearpool."""
        files = self.list_queued_files()
        removed = 0
        for p in files:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
        self.state["cycleRemainingFiles"] = []
        self.state["knownPoolFiles"] = []
        self._save_state()
        return removed

    def remove_pool_file_by_index_or_name(
        self, query: str, expected_tag: str | None = None
    ) -> str:
        files = self.list_queued_files()
        if not files:
            raise ValueError("Reference pool is empty.")
        clean = query.strip()
        target: Path | None = None
        if expected_tag:
            for p in files:
                if file_tag(p.name) == expected_tag:
                    target = p
                    break
            if target is None:
                raise ValueError("That image is no longer in the reference pool.")
        elif clean.isdigit():
            idx = int(clean) - 1
            if 0 <= idx < len(files):
                target = files[idx]
        else:
            for p in files:
                if p.name.lower() == clean.lower():
                    target = p
                    break
        if target is None:
            raise ValueError(f"Could not find image '{clean}' in reference pool.")

        name = target.name
        target.unlink()
        self._sync_cycle_state(refill_if_empty=False)
        self._save_state()
        return name

    def compute_next_trigger(self, now: datetime | None = None) -> str | None:
        if not self.config.get("enabled"):
            return None
        cur = now or datetime.now()
        mode = self.config.get("scheduleMode", "daily")

        if mode == "daily":
            times = self.config.get("triggerTimes") or []
            if not times:
                return None
            candidates: list[datetime] = []
            last_slot = self.state.get("lastTriggeredSlot", "")
            for hhmm in times:
                hh, mm = (int(x) for x in hhmm.split(":"))
                dt = cur.replace(hour=hh, minute=mm, second=0, microsecond=0)
                slot = dt.strftime("%Y-%m-%d %H:%M")
                if dt < cur.replace(second=0, microsecond=0) or slot == last_slot:
                    dt = dt + timedelta(days=1)
                candidates.append(dt)
            return min(candidates).strftime("%Y-%m-%d %H:%M")

        if mode == "once":
            run_at = str(self.config.get("runAt") or "").strip()
            return run_at.replace("T", " ") if run_at else None

        if mode == "interval":
            mins = max(1, int(self.config.get("intervalMinutes") or 60))
            last_ep = float(self.state.get("lastIntervalRunEpoch") or 0.0)
            if last_ep <= 0:
                return cur.strftime("%Y-%m-%d %H:%M:%S")
            next_dt = datetime.fromtimestamp(last_ep) + timedelta(minutes=mins)
            return max(cur, next_dt).strftime("%Y-%m-%d %H:%M:%S")

        return None

    def get_public_status(self) -> dict[str, Any]:
        queued = self.list_queued_files()
        remaining = self._sync_cycle_state(refill_if_empty=False)
        token = self.effective_bot_token()
        target_uid, target_uname = self.effective_target_recipient()
        return {
            "config": {
                "enabled": bool(self.config.get("enabled")),
                "scheduleMode": self.config.get("scheduleMode", "daily"),
                "triggerTimes": self.config.get("triggerTimes", ["09:00"]),
                "intervalMinutes": int(self.config.get("intervalMinutes", 60)),
                "runAt": self.config.get("runAt", ""),
                "inboxDir": self.config["inboxDir"],
                "backupDir": self.config["backupDir"],
                "telegramChatId": target_uid,
                "targetUserId": target_uid,
                "targetUsername": target_uname,
                "adminUserIds": [str(x) for x in (self.config.get("adminUserIds") or [])],
                "hasBotToken": bool(token),
                "botTokenMasked": _mask_token(token),
                "autoLoadInUi": bool(self.config.get("autoLoadInUi", True)),
            },
            "queue": {
                "count": len(queued),
                "nextFiles": [p.name for p in queued[:10]],
                "cycleRemainingCount": len(remaining),
                "cycleNumber": int(self.state.get("cycleNumber") or 0),
                "nextPick": remaining[0] if remaining else (queued[0].name if queued else None),
            },
            "serverTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "nextTriggerAt": self.compute_next_trigger(),
            "botUsername": self.state.get("botUsername", ""),
            "telegramPollerError": self.state.get("telegramPollerError", ""),
            "lastRun": self.state.get("lastRun"),
            "history": self.state.get("history", [])[:10],
        }

    def update_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        mode = str(payload.get("scheduleMode", self.config["scheduleMode"]))
        if mode not in ("daily", "interval", "once"):
            raise ValueError("scheduleMode must be 'daily', 'interval', or 'once'")

        inbox_dir = str(payload.get("inboxDir", self.config["inboxDir"]))
        backup_dir = str(payload.get("backupDir", self.config["backupDir"]))
        inbox_path, backup_path = _validate_and_prepare_dirs(inbox_dir, backup_dir)

        raw_times = payload.get("triggerTimes", self.config["triggerTimes"])
        times = normalize_trigger_times(raw_times)
        if mode == "daily" and not times:
            raise ValueError("Provide at least one HH:MM trigger time for Daily mode.")

        interval_mins = parse_duration_minutes(
            payload.get("intervalMinutes", self.config["intervalMinutes"])
        )

        run_at = str(payload.get("runAt", self.config.get("runAt", ""))).strip()
        if mode == "once":
            if not run_at:
                raise ValueError("Provide a valid date/time in runAt for One-Time mode.")
            try:
                datetime.fromisoformat(run_at)
            except ValueError as exc:
                raise ValueError(
                    "runAt must be valid ISO date/time (YYYY-MM-DDTHH:MM)."
                ) from exc

        token_in = payload.get("telegramBotToken")
        clear_token = bool(payload.get("clearBotToken", False))
        if clear_token:
            self.config["telegramBotToken"] = ""
        elif token_in is not None:
            cleaned = str(token_in).strip()
            if cleaned and not cleaned.startswith("******"):
                self.config["telegramBotToken"] = cleaned

        if "targetUserId" in payload or "telegramChatId" in payload:
            raw_uid = payload.get("targetUserId", payload.get("telegramChatId"))
            uid_str = str(raw_uid or "").strip()
            if uid_str and not re.fullmatch(r"(?:-?\d+|@[A-Za-z0-9_]{3,64})", uid_str):
                raise ValueError("Target User ID must be a numeric Chat ID or @channel handle.")
            self.config["targetUserId"] = uid_str
            self.config["telegramChatId"] = uid_str

        if "targetUsername" in payload:
            uname = normalize_username(str(payload.get("targetUsername") or ""))
            self.config["targetUsername"] = uname
            # Auto-fill targetUserId if this username already interacted with the bot
            if uname and not self.config.get("targetUserId"):
                known = self.state.get("knownUsersByUsername") or {}
                mapped = known.get(uname.lstrip("@").lower())
                if mapped:
                    self.config["targetUserId"] = str(mapped)
                    self.config["telegramChatId"] = str(mapped)

        if "adminUserIds" in payload:
            self.config["adminUserIds"] = parse_admin_ids(payload.get("adminUserIds"))

        self.config["enabled"] = bool(payload.get("enabled", self.config["enabled"]))
        self.config["scheduleMode"] = mode
        self.config["triggerTimes"] = times
        self.config["intervalMinutes"] = interval_mins
        self.config["runAt"] = run_at
        self.config["inboxDir"] = str(inbox_path)
        self.config["backupDir"] = str(backup_path)
        if "autoLoadInUi" in payload:
            self.config["autoLoadInUi"] = bool(payload["autoLoadInUi"])

        self._save_config()
        return self.get_public_status()

    async def ingest_telegram_file(
        self, file_id: str, file_unique_id: str, preferred_ext: str = ".jpg"
    ) -> dict[str, Any]:
        """Download an image sent in Telegram via getFile and store persistently in inboxDir."""
        token = self.effective_bot_token()
        if not token:
            raise ValueError("Telegram bot token is not configured.")

        safe_uid = re.sub(r"[^A-Za-z0-9_-]", "", file_unique_id) or re.sub(
            r"[^A-Za-z0-9_-]", "", file_id[:16]
        )
        inbox = Path(self.config["inboxDir"])
        inbox.mkdir(parents=True, exist_ok=True)

        existing = list(inbox.glob(f"*_{safe_uid}.*"))
        if existing:
            self._sync_cycle_state(refill_if_empty=False)
            self._save_state()
            return {
                "added": False,
                "duplicate": True,
                "filename": existing[0].name,
                "poolCount": len(self.list_queued_files()),
                "cycleRemainingCount": len(self.state.get("cycleRemainingFiles") or []),
            }

        async with self.make_http_client(timeout=30.0) as client:
            meta_resp = await client.get(
                f"https://api.telegram.org/bot{token}/getFile",
                params={"file_id": file_id},
            )
            meta_json = meta_resp.json()
            if meta_resp.status_code >= 400 or not meta_json.get("ok"):
                desc = _scrub_secret(str(meta_json.get("description") or meta_resp.text[:200]), token)
                raise ValueError(f"Telegram getFile failed: {desc}")
            file_path = meta_json["result"]["file_path"]
            ext = Path(file_path).suffix.lower()
            if ext not in IMAGE_EXTENSIONS:
                ext = preferred_ext if preferred_ext in IMAGE_EXTENSIONS else ".jpg"

            dl_resp = await client.get(
                f"https://api.telegram.org/file/bot{token}/{file_path}"
            )
            if dl_resp.status_code >= 400:
                raise ValueError(f"Failed to download image from Telegram ({dl_resp.status_code})")
            raw_bytes = dl_resp.content

        # Validate decoded raster before persisting
        decode_image_bytes(raw_bytes)

        async with self._lock:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dest_name = f"tg_{stamp}_{safe_uid}{ext}"
            dest_path = inbox / dest_name
            dest_path.write_bytes(raw_bytes)
            remaining = self._sync_cycle_state(refill_if_empty=False)
            self._save_state()
            return {
                "added": True,
                "duplicate": False,
                "filename": dest_name,
                "poolCount": len(self.list_queued_files()),
                "cycleRemainingCount": len(remaining),
            }

    async def send_photo_bytes(
        self,
        chat_id: int | str,
        photo_bytes: bytes,
        filename: str,
        caption: str = "",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = self.effective_bot_token()
        if not token or not str(chat_id).strip():
            return {
                "status": "skipped",
                "message": "Bot token or chat ID missing.",
                "messageId": None,
            }

        ext = Path(filename).suffix.lower()
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
        }
        mime_type = mime_map.get(ext, "image/png")

        form_data: dict[str, str] = {"chat_id": str(chat_id)}
        if caption:
            form_data["caption"] = caption[:1024]
        if reply_markup is not None:
            form_data["reply_markup"] = json.dumps(reply_markup)

        url = f"https://api.telegram.org/bot{token}/sendPhoto"
        try:
            async with self.make_http_client(timeout=30.0) as client:
                resp = await client.post(
                    url,
                    data=form_data,
                    files={"photo": (filename, photo_bytes, mime_type)},
                )
            data = resp.json()
            if resp.status_code >= 400 or not data.get("ok"):
                desc = _scrub_secret(str(data.get("description") or resp.text[:200]), token)
                return {
                    "status": "error",
                    "message": f"Telegram API error ({resp.status_code}): {desc}",
                    "messageId": None,
                }
            return {
                "status": "sent",
                "message": "Delivered",
                "messageId": data.get("result", {}).get("message_id"),
            }
        except Exception as exc:
            safe_err = _scrub_secret(str(exc), token)
            return {"status": "error", "message": safe_err, "messageId": None}

    async def _send_telegram_photo(
        self, png_bytes: bytes, filename: str, caption: str
    ) -> dict[str, Any]:
        token = self.effective_bot_token()
        target_uid, target_uname = self.effective_target_recipient()
        if not token or not target_uid:
            hint = (
                f" Ask {target_uname} to press /start on the bot first."
                if target_uname
                else " Set Target User ID in Telegram or Schedule panel."
            )
            return {
                "status": "skipped",
                "message": f"Bot token or Target User ID not configured.{hint}",
                "messageId": None,
            }

        res = await self.send_photo_bytes(target_uid, png_bytes, filename, caption=caption)
        if res["status"] == "sent":
            who = f"{target_uname} ({target_uid})" if target_uname else target_uid
            res["message"] = f"Delivered to {who}"
        return res

    async def test_telegram(self) -> dict[str, Any]:
        token = self.effective_bot_token()
        if not token:
            raise ValueError("Configure Telegram Bot Token first.")

        base = f"https://api.telegram.org/bot{token}"
        try:
            async with self.make_http_client(timeout=20.0) as client:
                me_resp = await client.get(f"{base}/getMe")
                me_json = me_resp.json()
                if me_resp.status_code >= 400 or not me_json.get("ok"):
                    desc = _scrub_secret(str(me_json.get("description") or me_resp.text[:200]), token)
                    raise ValueError(f"Invalid Bot Token: {desc}")
                bot_user = me_json["result"].get("username", "bot")
                self.state["botUsername"] = bot_user
                self._save_state()

                target_uid, target_uname = self.effective_target_recipient()
                if not target_uid:
                    if target_uname:
                        raise ValueError(
                            f"Bot @{bot_user} connected! Waiting for {target_uname} to open https://t.me/{bot_user} and send /start once (or enter numeric Recipient User ID)."
                        )
                    raise ValueError(
                        f"Bot @{bot_user} connected! Set Recipient User ID or @username first."
                    )

                msg_resp = await client.post(
                    f"{base}/sendMessage",
                    json={
                        "chat_id": target_uid,
                        "text": f"PhoText Local bot connected (@{bot_user}) at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.",
                    },
                )
                msg_json = msg_resp.json()
                if msg_resp.status_code >= 400 or not msg_json.get("ok"):
                    desc = _scrub_secret(str(msg_json.get("description") or msg_resp.text[:200]), token)
                    raise ValueError(f"Bot cannot message '{target_uid}': {desc}")

            who = f"{target_uname} ({target_uid})" if target_uname else target_uid
            return {
                "ok": True,
                "botUsername": bot_user,
                "messageId": msg_json["result"].get("message_id"),
                "detail": f"Test message delivered via @{bot_user} to {who}",
            }
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(_scrub_secret(str(exc), token)) from exc

    async def run_next_queued_image(self, now: datetime | None = None) -> dict[str, Any]:
        """Pick next non-repeating random image from persistent inboxDir, render, backup output, and send to Telegram."""
        async with self._lock:
            current_dt = now or datetime.now()
            inbox_dir, backup_dir = _validate_and_prepare_dirs(
                self.config["inboxDir"], self.config["backupDir"]
            )
            remaining = self._sync_cycle_state(refill_if_empty=True)
            if not remaining:
                return {
                    "ok": False,
                    "detail": f"No reference images found in {inbox_dir}. Send images in Telegram to store them.",
                    "status": self.get_public_status(),
                }

            chosen_name = remaining.pop(0)
            self.state["cycleRemainingFiles"] = remaining
            source_path = inbox_dir / chosen_name

            stamp = current_dt.strftime("%Y%m%d_%H%M%S")
            self.state["runCounter"] = int(self.state.get("runCounter") or 0) + 1
            run_seq = self.state["runCounter"]
            run_id = f"run_{stamp}_{run_seq}"

            raw_bytes = source_path.read_bytes()
            rendered = await asyncio.to_thread(process_image_headless, raw_bytes, current_dt)
            png_bytes: bytes = rendered["pngBytes"]
            plan: dict[str, Any] = rendered["plan"]

            edited_name = f"{source_path.stem}-edited-{stamp}_{run_seq}.png"
            edited_path = backup_dir / "edited" / edited_name
            edited_path.write_bytes(png_bytes)

            date_summary = ", ".join(d["current"] for d in plan.get("dates", [])) or "unchanged"
            time_summary = ", ".join(t["current"] for t in plan.get("times", [])) or "unchanged"
            amt_summary = (
                ", ".join(
                    f"{a.get('prefix', '')} {a['current']}".strip()
                    for a in plan.get("amounts", [])
                )
                or "unchanged"
            )
            cycle_num = int(self.state.get("cycleNumber") or 1)
            total_pool = len(self.list_queued_files())
            used_in_cycle = max(1, total_pool - len(remaining))
            caption = (
                f"PhoText Auto Proof · Cycle #{cycle_num} ({used_in_cycle}/{total_pool})\n"
                f"Date: {date_summary}\n"
                f"Time: {time_summary}\n"
                f"Amount: {amt_summary}"
            )

            tg_res = await self._send_telegram_photo(png_bytes, edited_name, caption)

            record = {
                "id": run_id,
                "timestamp": current_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "sourceFile": source_path.name,
                "sourcePath": str(source_path),
                "backupOriginalPath": str(source_path),
                "editedPath": str(edited_path),
                "editedFile": edited_name,
                "updatedCount": int(rendered["updatedCount"]),
                "cycleNumber": cycle_num,
                "cycleRemaining": len(remaining),
                "poolTotal": total_pool,
                "dateSummary": date_summary,
                "timeSummary": time_summary,
                "amountSummary": amt_summary,
                "regionOverrides": plan.get("updates", {}),
                "telegramStatus": tg_res["status"],
                "telegramMessage": tg_res["message"],
                "telegramMessageId": tg_res["messageId"],
            }
            self.state["lastRun"] = record
            self.state["lastIntervalRunEpoch"] = time.time()
            history = [record] + list(self.state.get("history") or [])
            self.state["history"] = history[:15]
            self._save_state()

            return {
                "ok": True,
                "run": record,
                "status": self.get_public_status(),
            }

    def get_run_image_path(self, run_id: str, kind: str) -> Path | None:
        all_runs = list(self.state.get("history") or [])
        if self.state.get("lastRun"):
            all_runs.insert(0, self.state["lastRun"])
        for r in all_runs:
            if r and r.get("id") == run_id:
                keys = ("sourcePath", "backupOriginalPath") if kind == "source" else ("editedPath",)
                for k in keys:
                    p = Path(str(r.get(k) or ""))
                    if p.exists() and p.is_file():
                        return p
        return None

    async def scheduler_tick(self, now: datetime | None = None) -> bool:
        """Check whether configured trigger time/duration has arrived; returns True if run executed."""
        if not self.config.get("enabled"):
            return False
        if not self.list_queued_files():
            return False

        cur = now or datetime.now()
        mode = self.config.get("scheduleMode", "daily")
        should_fire = False
        slot_marker = ""

        if mode == "daily":
            hhmm = cur.strftime("%H:%M")
            slot_marker = cur.strftime("%Y-%m-%d %H:%M")
            if hhmm in (self.config.get("triggerTimes") or []) and slot_marker != self.state.get("lastTriggeredSlot"):
                should_fire = True

        elif mode == "once":
            run_at = str(self.config.get("runAt") or "").strip()
            if run_at:
                try:
                    target_dt = datetime.fromisoformat(run_at)
                    slot_marker = f"once:{run_at}"
                    if cur >= target_dt and slot_marker != self.state.get("lastTriggeredSlot"):
                        should_fire = True
                except ValueError:
                    pass

        elif mode == "interval":
            mins = max(1, int(self.config.get("intervalMinutes") or 60))
            last_ep = float(self.state.get("lastIntervalRunEpoch") or 0.0)
            if (time.time() - last_ep) >= mins * 60:
                should_fire = True

        if not should_fire:
            return False

        if slot_marker:
            self.state["lastTriggeredSlot"] = slot_marker
        if mode == "once":
            self.config["enabled"] = False
            self._save_config()
        self._save_state()

        await self.run_next_queued_image(now=cur)
        return True


_MANAGER: AutomationManager | None = None


def get_automation_manager() -> AutomationManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = AutomationManager()
    return _MANAGER
