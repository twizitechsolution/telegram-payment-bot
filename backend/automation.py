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

from auto_renderer import process_dual_images_headless, process_image_headless
from cv_pipeline import decode_image_bytes, detect_text_regions
from smart_fields import classify_payment_category

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_INBOX_DIR = ROOT_DIR / "automation" / "inbox"
DEFAULT_BACKUP_DIR = ROOT_DIR / "automation" / "backup"
APP_PAYMENT_CATEGORY = "Application Payment"
WITHDRAWAL_PAYMENT_CATEGORY = "Withdrawal Payment"
IMAGE_CATEGORIES = (APP_PAYMENT_CATEGORY, WITHDRAWAL_PAYMENT_CATEGORY)
DATA_DIR = Path(__file__).resolve().parent / "automation_data"
CONFIG_PATH = DATA_DIR / "config.json"
STATE_PATH = DATA_DIR / "state.json"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_TIME_SLOT_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_TARGET_UID_RE = re.compile(r"^(?:-?\d+|@[A-Za-z0-9_]{3,64})$")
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


def normalize_payment_category(raw: str | None) -> str | None:
    clean = str(raw or "").strip().lower()
    if not clean or clean in ("all", "auto"):
        return None
    if clean in ("app", "application", "application payment", "application payment proof", "app_payment"):
        return APP_PAYMENT_CATEGORY
    if clean in ("withd", "withdrawal", "withdrawal payment", "withdrawal payment proof", "withdrawal_payment"):
        return WITHDRAWAL_PAYMENT_CATEGORY
    raise ValueError(f"Unknown reference image category '{raw}'.")


def classify_reference_bytes(raw_bytes: bytes) -> str:
    """Identify uploaded proof layout cleanly as Application Payment vs Withdrawal Payment."""
    try:
        img_bgr = decode_image_bytes(raw_bytes)
        regions = detect_text_regions(img_bgr)
        return classify_payment_category(regions)
    except Exception:
        return WITHDRAWAL_PAYMENT_CATEGORY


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
    for cat in IMAGE_CATEGORIES:
        (inbox / cat).mkdir(parents=True, exist_ok=True)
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


def normalize_recipients(
    raw_recipients: Any,
    known_users: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Parse multi-recipient slots ({userId, username, enabled} or strings) cleanly."""
    if raw_recipients is None:
        return []

    if isinstance(raw_recipients, str):
        items: list[Any] = [s.strip() for s in re.split(r"[\n,;]+", raw_recipients) if s.strip()]
    elif isinstance(raw_recipients, list):
        items = raw_recipients
    else:
        raise ValueError("recipients must be a list of recipient slots.")

    known_map = known_users or {}
    out: list[dict[str, Any]] = []
    for item in items:
        uid = ""
        uname = ""
        enabled = True
        if isinstance(item, dict):
            uid = str(item.get("userId") or item.get("telegramChatId") or "").strip()
            uname = normalize_username(str(item.get("username") or ""))
            enabled = bool(item.get("enabled", True))
        elif isinstance(item, str):
            for tok in item.strip().split():
                if re.fullmatch(r"-?\d+", tok):
                    uid = tok
                elif tok.startswith("@") or re.fullmatch(r"[A-Za-z0-9_]{3,64}", tok):
                    uname = normalize_username(tok)
                else:
                    raise ValueError(f"Unrecognized recipient token '{tok}'.")
        else:
            raise ValueError("Each recipient slot must have 'userId' or 'username'.")

        if not uid and not uname:
            continue
        if uid and not _TARGET_UID_RE.match(uid):
            raise ValueError(
                f"Target User ID '{uid}' must be a numeric Chat ID or @channel handle."
            )
        if not uid and uname:
            mapped = known_map.get(uname.lstrip("@").lower())
            if mapped:
                uid = str(mapped)

        # Merge duplicate userId or @username entries while preserving slot order.
        existing = next(
            (
                slot
                for slot in out
                if (uid and slot["userId"] == uid)
                or (uname and slot["username"].lower() == uname.lower())
            ),
            None,
        )
        if existing is not None:
            if uid and not existing["userId"]:
                existing["userId"] = uid
            if uname and not existing["username"]:
                existing["username"] = uname
            existing["enabled"] = bool(existing["enabled"] or enabled)
        else:
            out.append({"userId": uid, "username": uname, "enabled": enabled})

    return out


def _rule_key(start_time: str, end_time: str) -> str:
    return f"{start_time}-{end_time}"


def _time_to_minutes(hhmm: str) -> int:
    hh, mm = (int(x) for x in hhmm.split(":"))
    return hh * 60 + mm


def normalize_quota_rules(raw_rules: Any) -> list[dict[str, Any]]:
    """Parse Daily Schedule windows like [{'startTime': '10:00', 'endTime': '12:00', 'count': 10, 'enabled': True}].
    Also accepts legacy {'time': '10:00', 'count': 5} or string '10:00-12:00=10, 14:00-16:00=5' / '10:00=5'.
    """
    parsed_items: list[dict[str, Any]] = []
    if isinstance(raw_rules, str):
        for chunk in [s.strip() for s in raw_rules.split(",") if s.strip()]:
            m_win = re.fullmatch(
                r"([01]?\d|2[0-3]):([0-5]\d)\s*(?:-|to|–)\s*([01]?\d|2[0-3]):([0-5]\d)\s*(?:=|:|\s+|->|x)\s*(\d+)",
                chunk,
                flags=re.IGNORECASE,
            )
            if m_win:
                st = f"{int(m_win.group(1)):02d}:{m_win.group(2)}"
                et = f"{int(m_win.group(3)):02d}:{m_win.group(4)}"
                cnt = int(m_win.group(5))
                if _time_to_minutes(et) <= _time_to_minutes(st):
                    raise ValueError(f"End time '{et}' must be after start time '{st}'.")
                if cnt < 1 or cnt > 100:
                    raise ValueError(f"Image count for {st}-{et} must be between 1 and 100.")
                parsed_items.append({"startTime": st, "endTime": et, "count": cnt, "enabled": True})
                continue

            m_leg = re.fullmatch(
                r"([01]?\d|2[0-3]):([0-5]\d)\s*(?:=|:|\s+|->|x)\s*(\d+)", chunk
            )
            if not m_leg:
                raise ValueError(
                    f"Invalid schedule '{chunk}'. Use START-END=COUNT (e.g. 10:00-12:00=10)."
                )
            et = f"{int(m_leg.group(1)):02d}:{m_leg.group(2)}"
            cnt = int(m_leg.group(3))
            if cnt < 1 or cnt > 100:
                raise ValueError(f"Image count for {et} must be between 1 and 100.")
            parsed_items.append({"startTime": "", "endTime": et, "count": cnt, "enabled": True})
    elif isinstance(raw_rules, list):
        for item in raw_rules:
            if not isinstance(item, dict):
                raise ValueError("Each schedule rule must be an object.")
            raw_st = str(item.get("startTime") or "").strip()
            raw_et = str(item.get("endTime") or item.get("time") or "").strip()
            mt_et = _TIME_SLOT_RE.match(raw_et)
            if not mt_et:
                raise ValueError(
                    f"Invalid end time '{raw_et}'. Use 24h HH:MM format (e.g. 12:00)."
                )
            et = f"{int(mt_et.group(1)):02d}:{mt_et.group(2)}"
            if raw_st:
                mt_st = _TIME_SLOT_RE.match(raw_st)
                if not mt_st:
                    raise ValueError(
                        f"Invalid start time '{raw_st}'. Use 24h HH:MM format (e.g. 10:00)."
                    )
                st = f"{int(mt_st.group(1)):02d}:{mt_st.group(2)}"
                if _time_to_minutes(et) <= _time_to_minutes(st):
                    raise ValueError(f"End time '{et}' must be after start time '{st}'.")
            else:
                st = ""
            cnt = int(item.get("count") or 0)
            if cnt < 1 or cnt > 100:
                raise ValueError(f"Image count for {st or 'before '}{et} must be between 1 and 100.")
            enabled = bool(item.get("enabled", True))
            app_file = str(item.get("appFile") or "").strip()
            parsed_items.append({
                "startTime": st,
                "endTime": et,
                "count": cnt,
                "enabled": enabled,
                "appFile": app_file,
            })
    else:
        raise ValueError("quotaRules must be a list of schedule windows or 'START-END=COUNT' string.")

    parsed_items.sort(key=lambda r: (r["endTime"], r["startTime"]))
    prev_et = "00:00"
    for r in parsed_items:
        if not r["startTime"]:
            r["startTime"] = prev_et if _time_to_minutes(prev_et) < _time_to_minutes(r["endTime"]) else "00:00"
        prev_et = r["endTime"]

    by_key: dict[str, dict[str, Any]] = {}
    for r in parsed_items:
        key = _rule_key(r["startTime"], r["endTime"])
        by_key[key] = {
            "startTime": r["startTime"],
            "endTime": r["endTime"],
            "time": r["endTime"],
            "count": int(r["count"]),
            "enabled": bool(r["enabled"]),
            "appFile": str(r.get("appFile") or "").strip(),
        }
    return [by_key[k] for k in sorted(by_key, key=lambda x: (by_key[x]["startTime"], by_key[x]["endTime"]))]


def _mime_for_filename(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
    }.get(ext, "image/png")


def default_config() -> dict[str, Any]:
    return {
        "enabled": False,
        "scheduleMode": "quota",
        "triggerTimes": ["09:00"],
        "intervalMinutes": 60,
        "runAt": "",
        "quotaRules": [
            {"startTime": "10:00", "endTime": "12:00", "time": "12:00", "count": 5, "enabled": True},
            {"startTime": "12:00", "endTime": "16:00", "time": "16:00", "count": 4, "enabled": True},
        ],
        "inboxDir": str(DEFAULT_INBOX_DIR),
        "backupDir": str(DEFAULT_BACKUP_DIR),
        "processingMode": "dual",
        "fixedApplicationFile": "",
        "telegramBotToken": "",
        "telegramChatId": "",
        "targetUserId": "",
        "targetUsername": "",
        "recipients": [],
        "adminUserIds": [],
        "autoLoadInUi": True,
    }


def default_state() -> dict[str, Any]:
    return {
        "lastTriggeredSlot": "",
        "lastIntervalRunEpoch": 0.0,
        "quotaProgress": {"date": "", "sentByTime": {}, "anchorIso": ""},
        "lastRun": None,
        "runCounter": 0,
        "cycleNumber": 0,
        "cycleRemainingFiles": [],
        "knownPoolFiles": [],
        "withdrawalCycleNumber": 0,
        "withdrawalCycleRemainingFiles": [],
        "withdrawalKnownPoolFiles": [],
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

        if self.state_path.exists():
            try:
                saved_st = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.state.update(saved_st)
            except Exception:
                pass
        else:
            self._save_state()

        # Backward compatibility: sync legacy telegramChatId / targetUserId / recipients
        if self.config.get("telegramChatId") and not self.config.get("targetUserId"):
            self.config["targetUserId"] = str(self.config["telegramChatId"]).strip()
        elif self.config.get("targetUserId") and not self.config.get("telegramChatId"):
            self.config["telegramChatId"] = str(self.config["targetUserId"]).strip()

        known_users = self.state.get("knownUsersByUsername") or {}
        if self.config.get("recipients"):
            try:
                self.config["recipients"] = normalize_recipients(
                    self.config.get("recipients"), known_users=known_users
                )
            except Exception:
                self.config["recipients"] = []
        if not self.config.get("recipients") and (
            self.config.get("targetUserId") or self.config.get("targetUsername")
        ):
            try:
                self.config["recipients"] = normalize_recipients(
                    [
                        {
                            "userId": str(self.config.get("targetUserId") or "").strip(),
                            "username": str(self.config.get("targetUsername") or "").strip(),
                            "enabled": True,
                        }
                    ],
                    known_users=known_users,
                )
            except Exception:
                pass
        self._sync_legacy_target_from_recipients()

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

    def _sync_legacy_target_from_recipients(self) -> None:
        slots = list(self.config.get("recipients") or [])
        primary = next((s for s in slots if s.get("enabled", True)), None)
        if primary is None and slots:
            primary = slots[0]
        uid = str(primary.get("userId") or "").strip() if primary else ""
        uname = str(primary.get("username") or "").strip() if primary else ""
        self.config["targetUserId"] = uid
        self.config["telegramChatId"] = uid
        self.config["targetUsername"] = uname

    def _resolved_recipient_slots(self, *, only_enabled: bool = False) -> list[dict[str, Any]]:
        known = self.state.get("knownUsersByUsername") or {}
        raw_slots = list(self.config.get("recipients") or [])
        if not raw_slots:
            legacy_uid = str(
                self.config.get("targetUserId")
                or self.config.get("telegramChatId")
                or os.getenv("TELEGRAM_CHAT_ID")
                or ""
            ).strip()
            legacy_uname = str(self.config.get("targetUsername") or "").strip()
            if legacy_uid or legacy_uname:
                raw_slots = [{"userId": legacy_uid, "username": legacy_uname, "enabled": True}]

        resolved: list[dict[str, Any]] = []
        for slot in raw_slots:
            enabled = bool(slot.get("enabled", True))
            if only_enabled and not enabled:
                continue
            uid = str(slot.get("userId") or "").strip()
            uname = str(slot.get("username") or "").strip()
            if not uid and uname:
                mapped = known.get(uname.lstrip("@").lower())
                if mapped:
                    uid = str(mapped)
            resolved.append(
                {
                    "userId": uid,
                    "username": uname,
                    "enabled": enabled,
                    "ready": bool(uid),
                }
            )
        return resolved

    def effective_target_recipients(self) -> list[tuple[str, str]]:
        """Return active [(resolved_chat_id, display_username), ...] pairs in slot order."""
        return [
            (s["userId"], s["username"])
            for s in self._resolved_recipient_slots(only_enabled=True)
        ]

    def effective_target_recipient(self) -> tuple[str, str]:
        """Return primary (resolved_chat_id, display_username) for single-target callers."""
        pairs = self.effective_target_recipients()
        for uid, uname in pairs:
            if uid:
                return uid, uname
        return pairs[0] if pairs else ("", "")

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
        """Record username -> chat_id mapping and auto-link matching recipient slots."""
        changed = False
        cfg_changed = False
        uid_str = str(user_id).strip()
        if username:
            key = username.lstrip("@").lower()
            known = dict(self.state.get("knownUsersByUsername") or {})
            if known.get(key) != uid_str:
                known[key] = uid_str
                self.state["knownUsersByUsername"] = known
                changed = True

            for slot in self.config.get("recipients") or []:
                slot_uname = str(slot.get("username") or "").lstrip("@").lower()
                if slot_uname and slot_uname == key and slot.get("userId") != uid_str:
                    slot["userId"] = uid_str
                    cfg_changed = True

            target_uname = str(self.config.get("targetUsername") or "").lstrip("@").lower()
            if target_uname and target_uname == key and self.config.get("targetUserId") != uid_str:
                self.config["targetUserId"] = uid_str
                self.config["telegramChatId"] = uid_str
                cfg_changed = True

        if cfg_changed:
            self._sync_legacy_target_from_recipients()
            self._save_config()
        if changed:
            self._save_state()
        return changed or cfg_changed

    def claim_first_admin_if_empty(self, user_id: int | str) -> bool:
        if self.effective_admin_ids():
            return False
        uid_str = str(user_id).strip()
        self.config["adminUserIds"] = [uid_str]
        if not self.config.get("recipients") and not self.config.get("targetUserId") and not self.config.get("targetUsername"):
            self.config["recipients"] = [{"userId": uid_str, "username": "", "enabled": True}]
            self._sync_legacy_target_from_recipients()
        self._save_config()
        return True

    def pool_rel_name(self, path: Path) -> str:
        inbox = Path(self.config["inboxDir"]).resolve()
        try:
            return path.resolve().relative_to(inbox).as_posix()
        except Exception:
            return path.name

    def pool_category_of(self, path: Path) -> str:
        rel = self.pool_rel_name(path)
        if "/" in rel:
            top = rel.split("/", 1)[0]
            if top in IMAGE_CATEGORIES:
                return top
        return "Root"

    def category_counts(self) -> dict[str, int]:
        counts = {cat: 0 for cat in IMAGE_CATEGORIES}
        for p in self.list_queued_files():
            cat = self.pool_category_of(p)
            if cat in counts:
                counts[cat] += 1
        return counts

    def list_queued_files(self, category: str | None = None) -> list[Path]:
        inbox = Path(self.config["inboxDir"])
        if not inbox.exists() or not inbox.is_dir():
            return []
        cat_filter = normalize_payment_category(category) if category is not None else None
        files: list[Path] = []
        if cat_filter is not None:
            sub = inbox / cat_filter
            if sub.exists() and sub.is_dir():
                files.extend(
                    p for p in sub.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
                )
        else:
            for cat in IMAGE_CATEGORIES:
                sub = inbox / cat
                if sub.exists() and sub.is_dir():
                    files.extend(
                        p for p in sub.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
                    )
            # Keep backward compatibility if files exist directly in inbox root
            files.extend(
                p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
            )
        return sorted(files, key=lambda p: self.pool_rel_name(p).lower())

    def _advance_cycle_list(
        self,
        all_names: list[str],
        remaining_key: str,
        known_key: str,
        cycle_num_key: str,
        last_src: str | None,
        refill_if_empty: bool = False,
    ) -> list[str]:
        all_set = set(all_names)
        if not all_names:
            self.state[remaining_key] = []
            self.state[known_key] = []
            return []

        remaining = [n for n in (self.state.get(remaining_key) or []) if n in all_set]
        known_set = set(self.state.get(known_key) or [])
        newly_added = [n for n in all_names if n not in known_set and n not in remaining]

        for name in newly_added:
            pos = _SYS_RNG.randint(0, len(remaining)) if remaining else 0
            remaining.insert(pos, name)

        if int(self.state.get(cycle_num_key) or 0) == 0 and remaining:
            self.state[cycle_num_key] = 1

        if refill_if_empty and not remaining:
            remaining = list(all_names)
            _SYS_RNG.shuffle(remaining)
            if len(remaining) > 1 and last_src and remaining[0] == last_src:
                remaining[0], remaining[-1] = remaining[-1], remaining[0]
            self.state[cycle_num_key] = int(self.state.get(cycle_num_key) or 0) + 1

        self.state[known_key] = all_names
        self.state[remaining_key] = remaining
        return remaining

    def _sync_cycle_state(self, refill_if_empty: bool = False) -> list[str]:
        """Keep cycleRemainingFiles aligned with inboxDir & category subfolders without deleting reference files."""
        all_names = [self.pool_rel_name(p) for p in self.list_queued_files()]
        last_run = self.state.get("lastRun") or {}
        last_src = last_run.get("sourceRelPath") or last_run.get("sourceFile")
        return self._advance_cycle_list(
            all_names,
            "cycleRemainingFiles",
            "knownPoolFiles",
            "cycleNumber",
            last_src,
            refill_if_empty=refill_if_empty,
        )

    def _sync_withdrawal_cycle_state(self, refill_if_empty: bool = False) -> list[str]:
        """Maintain a separate non-repeating random loop over Withdrawal Payment images for Dual mode."""
        all_names = [
            self.pool_rel_name(p)
            for p in self.list_queued_files(category=WITHDRAWAL_PAYMENT_CATEGORY)
        ]
        last_run = self.state.get("lastRun") or {}
        last_src = last_run.get("secondarySourceRelPath") or last_run.get("secondarySourceFile")
        return self._advance_cycle_list(
            all_names,
            "withdrawalCycleRemainingFiles",
            "withdrawalKnownPoolFiles",
            "withdrawalCycleNumber",
            last_src,
            refill_if_empty=refill_if_empty,
        )

    def resolve_fixed_application_file(self, preferred_override: str | None = None) -> Path | None:
        app_files = self.list_queued_files(category=APP_PAYMENT_CATEGORY)
        if not app_files:
            return None
        preferred = str(preferred_override or self.config.get("fixedApplicationFile") or "").strip().lower()
        if preferred:
            for p in app_files:
                rel = self.pool_rel_name(p).lower()
                if rel == preferred or p.name.lower() == preferred:
                    return p
        return app_files[0]

    def get_pool_file_path(self, query_or_rel: str) -> Path | None:
        clean = str(query_or_rel or "").strip()
        if not clean:
            return None
        for p in self.list_queued_files():
            rel = self.pool_rel_name(p)
            if rel == clean or p.name == clean or file_tag(rel) == clean:
                if p.exists() and p.is_file():
                    return p
        return None

    def reset_cycle(self) -> dict[str, Any]:
        """Start a fresh shuffled cycle across all server reference images & Withdrawal dual loop."""
        last_run = self.state.get("lastRun") or {}
        last_src = last_run.get("sourceRelPath") or last_run.get("sourceFile")
        all_names = [self.pool_rel_name(p) for p in self.list_queued_files()]
        shuffled = list(all_names)
        if shuffled:
            _SYS_RNG.shuffle(shuffled)
            if len(shuffled) > 1 and last_src and shuffled[0] == last_src:
                shuffled[0], shuffled[-1] = shuffled[-1], shuffled[0]
            self.state["cycleNumber"] = int(self.state.get("cycleNumber") or 0) + 1
        self.state["knownPoolFiles"] = all_names
        self.state["cycleRemainingFiles"] = shuffled

        last_w_src = last_run.get("secondarySourceRelPath") or last_run.get("secondarySourceFile")
        w_names = [
            self.pool_rel_name(p)
            for p in self.list_queued_files(category=WITHDRAWAL_PAYMENT_CATEGORY)
        ]
        w_shuffled = list(w_names)
        if w_shuffled:
            _SYS_RNG.shuffle(w_shuffled)
            if len(w_shuffled) > 1 and last_w_src and w_shuffled[0] == last_w_src:
                w_shuffled[0], w_shuffled[-1] = w_shuffled[-1], w_shuffled[0]
            self.state["withdrawalCycleNumber"] = int(self.state.get("withdrawalCycleNumber") or 0) + 1
        self.state["withdrawalKnownPoolFiles"] = w_names
        self.state["withdrawalCycleRemainingFiles"] = w_shuffled
        self._save_state()
        return self.get_public_status()

    def clear_pool(self, category: str | None = None) -> int:
        """Delete reference images in the chosen category (or all categories) when explicitly requested."""
        files = self.list_queued_files(category=category)
        removed = 0
        for p in files:
            try:
                p.unlink()
                removed += 1
            except OSError:
                pass
        self._sync_cycle_state(refill_if_empty=False)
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
                rel = self.pool_rel_name(p)
                if file_tag(rel) == expected_tag or file_tag(p.name) == expected_tag:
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
                rel = self.pool_rel_name(p)
                if rel.lower() == clean.lower() or p.name.lower() == clean.lower():
                    target = p
                    break
        if target is None:
            raise ValueError(f"Could not find image '{clean}' in reference pool.")

        rel_name = self.pool_rel_name(target)
        target.unlink()
        if str(self.config.get("fixedApplicationFile") or "").strip() == rel_name:
            self.config["fixedApplicationFile"] = ""
            self._save_config()
        self._sync_cycle_state(refill_if_empty=False)
        self._sync_withdrawal_cycle_state(refill_if_empty=False)
        self._save_state()
        return rel_name

    def move_pool_file_category(
        self, query_or_tag: str, target_category: str
    ) -> dict[str, Any]:
        norm_cat = normalize_payment_category(target_category)
        if not norm_cat:
            raise ValueError("Specify Application Payment or Withdrawal Payment.")
        files = self.list_queued_files()
        target: Path | None = None
        for p in files:
            rel = self.pool_rel_name(p)
            if (
                file_tag(rel) == query_or_tag
                or rel.lower() == query_or_tag.lower()
                or p.name.lower() == query_or_tag.lower()
            ):
                target = p
                break
        if target is None:
            raise ValueError("That image is no longer in the reference pool.")

        old_rel = self.pool_rel_name(target)
        inbox = Path(self.config["inboxDir"]).resolve()
        dest_dir = inbox / norm_cat
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / target.name
        if dest_path.exists() and dest_path.resolve() != target.resolve():
            dest_path = dest_dir / f"{target.stem}_{file_tag(old_rel)[:4]}{target.suffix}"
        if dest_path.resolve() != target.resolve():
            target.replace(dest_path)

        new_rel = self.pool_rel_name(dest_path)
        rem = [
            new_rel if item == old_rel else item
            for item in (self.state.get("cycleRemainingFiles") or [])
        ]
        known = [
            new_rel if item == old_rel else item
            for item in (self.state.get("knownPoolFiles") or [])
        ]
        self.state["cycleRemainingFiles"] = rem
        self.state["knownPoolFiles"] = known
        self._sync_cycle_state(refill_if_empty=False)
        self._sync_withdrawal_cycle_state(refill_if_empty=False)
        self._save_state()
        return {
            "filename": dest_path.name,
            "relPath": new_rel,
            "tag": file_tag(new_rel),
            "category": norm_cat,
            "categoryCounts": self.category_counts(),
        }

    def _ensure_quota_progress(self, cur: datetime) -> dict[str, Any]:
        today_str = cur.strftime("%Y-%m-%d")
        prog = self.state.get("quotaProgress")
        if not isinstance(prog, dict) or prog.get("date") != today_str:
            midnight = cur.replace(hour=0, minute=0, second=0, microsecond=0)
            prog = {
                "date": today_str,
                "sentByTime": {},
                "lastSentByRule": {},
                "anchorIso": midnight.isoformat(timespec="seconds"),
            }
            self.state["quotaProgress"] = prog
        if not isinstance(prog.get("sentByTime"), dict):
            prog["sentByTime"] = {}
        if not isinstance(prog.get("lastSentByRule"), dict):
            prog["lastSentByRule"] = {}
        return prog

    def _compute_window_trigger_dt(
        self,
        start_dt: datetime,
        end_dt: datetime,
        target_count: int,
        sent: int,
        last_sent_dt: datetime | None,
        cur: datetime,
    ) -> datetime:
        """Compute next evenly-divided trigger inside [start_dt, end_dt)."""
        rem = max(0, target_count - sent)
        if rem <= 0 or cur >= end_dt:
            return end_dt
        if cur < start_dt:
            return start_dt
        window_secs = max(60.0, (end_dt - start_dt).total_seconds())
        nominal_step = window_secs / float(max(1, target_count))
        if sent == 0 or last_sent_dt is None or last_sent_dt < start_dt:
            return start_dt
        remaining_secs = max(0.0, (end_dt - last_sent_dt).total_seconds())
        step_secs = max(5.0, min(nominal_step, remaining_secs / float(rem)))
        planned = last_sent_dt + timedelta(seconds=step_secs)
        max_allowed = end_dt - timedelta(seconds=1)
        if planned > max_allowed:
            planned = max_allowed
        return planned

    def compute_quota_plan(self, now: datetime | None = None) -> dict[str, Any]:
        """Return today's Daily Schedule progress per time window plus the active next trigger timestamp."""
        cur = now or datetime.now()
        rules = normalize_quota_rules(self.config.get("quotaRules") or [])
        prog = self._ensure_quota_progress(cur)
        sent_map: dict[str, int] = prog.get("sentByTime") or {}
        last_sent_map: dict[str, str] = prog.get("lastSentByRule") or {}
        midnight = cur.replace(hour=0, minute=0, second=0, microsecond=0)

        items: list[dict[str, Any]] = []
        active_rule_key: str | None = None
        next_trigger_dt: datetime | None = None

        for rule in rules:
            st_str = rule["startTime"]
            et_str = rule["endTime"]
            r_key = _rule_key(st_str, et_str)
            target_count = int(rule["count"])
            enabled = bool(rule.get("enabled", True))
            sh, sm = (int(x) for x in st_str.split(":"))
            eh, em = (int(x) for x in et_str.split(":"))
            start_dt = cur.replace(hour=sh, minute=sm, second=0, microsecond=0)
            end_dt = cur.replace(hour=eh, minute=em, second=0, microsecond=0)
            window_mins = max(1, int(round((end_dt - start_dt).total_seconds() / 60.0)))
            interval_mins = round(window_mins / float(max(1, target_count)), 1)

            raw_sent = sent_map.get(r_key, sent_map.get(et_str, 0))
            sent = min(target_count, max(0, int(raw_sent)))
            rem = max(0, target_count - sent)

            last_sent_dt: datetime | None = None
            raw_last_iso = last_sent_map.get(r_key)
            if raw_last_iso:
                try:
                    last_sent_dt = datetime.fromisoformat(str(raw_last_iso))
                except ValueError:
                    last_sent_dt = None

            slot_next_iso: str | None = None
            if not enabled:
                status = "disabled"
            elif rem == 0:
                status = "done"
            elif cur >= end_dt:
                status = "passed"
            elif cur >= start_dt:
                trigger_dt = self._compute_window_trigger_dt(
                    start_dt, end_dt, target_count, sent, last_sent_dt, cur
                )
                if cur >= trigger_dt:
                    trigger_dt = cur
                status = "active"
                if next_trigger_dt is None or trigger_dt < next_trigger_dt:
                    next_trigger_dt = trigger_dt
                    active_rule_key = r_key
                slot_next_iso = trigger_dt.strftime("%Y-%m-%d %H:%M:%S")
            else:
                status = "queued"
                slot_next_iso = start_dt.strftime("%Y-%m-%d %H:%M:%S")
                if next_trigger_dt is None or start_dt < next_trigger_dt:
                    next_trigger_dt = start_dt

            items.append(
                {
                    "ruleKey": r_key,
                    "startTime": st_str,
                    "endTime": et_str,
                    "time": et_str,
                    "count": target_count,
                    "enabled": enabled,
                    "appFile": str(rule.get("appFile") or "").strip(),
                    "intervalMinutes": interval_mins,
                    "sent": sent,
                    "remaining": rem,
                    "status": status,
                    "nextTriggerAt": slot_next_iso,
                }
            )

        # If all enabled today's windows completed or passed, show tomorrow's first enabled window start
        enabled_rules = [r for r in rules if bool(r.get("enabled", True))]
        if next_trigger_dt is None and enabled_rules:
            tomorrow_midnight = midnight + timedelta(days=1)
            r0 = enabled_rules[0]
            sh0, sm0 = (int(x) for x in r0["startTime"].split(":"))
            next_trigger_dt = tomorrow_midnight.replace(hour=sh0, minute=sm0, second=0, microsecond=0)

        return {
            "date": prog["date"],
            "activeRuleTime": active_rule_key,
            "rules": items,
            "nextTriggerDt": next_trigger_dt,
        }

    def compute_next_trigger(self, now: datetime | None = None) -> str | None:
        if not self.config.get("enabled"):
            return None
        cur = now or datetime.now()
        mode = self.config.get("scheduleMode", "quota")

        if mode == "quota":
            plan = self.compute_quota_plan(cur)
            dt = plan.get("nextTriggerDt")
            return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None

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
        now_dt = datetime.now()
        queued = self.list_queued_files()
        remaining = self._sync_cycle_state(refill_if_empty=False)
        w_remaining = self._sync_withdrawal_cycle_state(refill_if_empty=False)
        app_files = self.list_queued_files(category=APP_PAYMENT_CATEGORY)
        withd_files = self.list_queued_files(category=WITHDRAWAL_PAYMENT_CATEGORY)
        fixed_app = self.resolve_fixed_application_file()
        token = self.effective_bot_token()
        target_uid, target_uname = self.effective_target_recipient()
        recipient_slots = self._resolved_recipient_slots(only_enabled=False)
        p_mode = str(self.config.get("processingMode") or "dual")
        if p_mode not in ("single", "dual"):
            p_mode = "dual"
        quota_plan = self.compute_quota_plan(now_dt)
        app_rels = [self.pool_rel_name(p) for p in app_files]
        withd_rels = [self.pool_rel_name(p) for p in withd_files]
        rem_set = set(remaining)
        w_rem_set = set(w_remaining)
        app_items = [
            {
                "id": idx + 1,
                "relPath": rel,
                "filename": Path(rel).name,
                "tag": file_tag(rel),
                "usedInLoop": rel not in rem_set,
            }
            for idx, rel in enumerate(app_rels)
        ]
        withd_items = [
            {
                "id": idx + 1,
                "relPath": rel,
                "filename": Path(rel).name,
                "tag": file_tag(rel),
                "usedInLoop": rel not in w_rem_set,
            }
            for idx, rel in enumerate(withd_rels)
        ]
        normalized_rules = normalize_quota_rules(self.config.get("quotaRules") or [])
        return {
            "config": {
                "enabled": bool(self.config.get("enabled")),
                "scheduleMode": self.config.get("scheduleMode", "quota"),
                "processingMode": p_mode,
                "fixedApplicationFile": self.config.get("fixedApplicationFile", ""),
                "resolvedFixedAppFile": self.pool_rel_name(fixed_app) if fixed_app else None,
                "triggerTimes": self.config.get("triggerTimes", ["09:00"]),
                "intervalMinutes": int(self.config.get("intervalMinutes", 60)),
                "runAt": self.config.get("runAt", ""),
                "quotaRules": normalized_rules,
                "inboxDir": self.config["inboxDir"],
                "backupDir": self.config["backupDir"],
                "telegramChatId": target_uid,
                "targetUserId": target_uid,
                "targetUsername": target_uname,
                "recipients": recipient_slots,
                "adminUserIds": [str(x) for x in (self.config.get("adminUserIds") or [])],
                "hasBotToken": bool(token),
                "botTokenMasked": _mask_token(token),
                "autoLoadInUi": bool(self.config.get("autoLoadInUi", True)),
            },
            "quotaPlan": {
                "date": quota_plan["date"],
                "activeRuleTime": quota_plan["activeRuleTime"],
                "rules": quota_plan["rules"],
            },
            "queue": {
                "count": len(queued),
                "categories": self.category_counts(),
                "applicationFiles": app_rels,
                "withdrawalFiles": withd_rels,
                "applicationItems": app_items,
                "withdrawalItems": withd_items,
                "nextFiles": [self.pool_rel_name(p) for p in queued[:10]],
                "cycleRemainingCount": len(remaining),
                "cycleNumber": int(self.state.get("cycleNumber") or 0),
                "nextPick": remaining[0]
                if remaining
                else (self.pool_rel_name(queued[0]) if queued else None),
                "withdrawalCycleRemainingCount": len(w_remaining),
                "withdrawalCycleNumber": int(self.state.get("withdrawalCycleNumber") or 0),
                "nextWithdrawalPick": w_remaining[0]
                if w_remaining
                else (self.pool_rel_name(withd_files[0]) if withd_files else None),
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
        if mode not in ("quota", "daily", "interval", "once"):
            raise ValueError("scheduleMode must be 'quota', 'daily', 'interval', or 'once'")

        inbox_dir = str(payload.get("inboxDir", self.config["inboxDir"]))
        backup_dir = str(payload.get("backupDir", self.config["backupDir"]))
        inbox_path, backup_path = _validate_and_prepare_dirs(inbox_dir, backup_dir)

        raw_times = payload.get("triggerTimes", self.config["triggerTimes"])
        times = normalize_trigger_times(raw_times)
        if mode == "daily" and not times:
            raise ValueError("Provide at least one HH:MM trigger time for Daily mode.")

        raw_quota = payload.get("quotaRules", self.config.get("quotaRules") or [])
        quota_rules = normalize_quota_rules(raw_quota) if raw_quota else []
        if mode == "quota" and not quota_rules:
            raise ValueError("Add at least one Deadline Quota rule (e.g. 10:00 -> 5).")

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

        known_users = self.state.get("knownUsersByUsername") or {}
        if "recipients" in payload:
            self.config["recipients"] = normalize_recipients(
                payload.get("recipients"), known_users=known_users
            )
            self._sync_legacy_target_from_recipients()
        elif "targetUserId" in payload or "telegramChatId" in payload or "targetUsername" in payload:
            slots = normalize_recipients(
                list(self.config.get("recipients") or []), known_users=known_users
            )
            slot0 = dict(slots[0]) if slots else {"userId": "", "username": "", "enabled": True}

            if "targetUserId" in payload or "telegramChatId" in payload:
                raw_uid = payload.get("targetUserId", payload.get("telegramChatId"))
                uid_str = str(raw_uid or "").strip()
                if uid_str and not _TARGET_UID_RE.match(uid_str):
                    raise ValueError("Target User ID must be a numeric Chat ID or @channel handle.")
                slot0["userId"] = uid_str

            if "targetUsername" in payload:
                uname = normalize_username(str(payload.get("targetUsername") or ""))
                old_uname = str(slot0.get("username") or "").lstrip("@").lower()
                slot0["username"] = uname
                if (
                    "targetUserId" not in payload
                    and "telegramChatId" not in payload
                    and uname.lstrip("@").lower() != old_uname
                ):
                    slot0["userId"] = ""
                if uname and not slot0.get("userId"):
                    mapped = known_users.get(uname.lstrip("@").lower())
                    if mapped:
                        slot0["userId"] = str(mapped)

            slot0["enabled"] = True
            tail = slots[1:] if slots else []
            merged = ([slot0] + tail) if (slot0["userId"] or slot0["username"]) else tail
            self.config["recipients"] = normalize_recipients(merged, known_users=known_users)
            self._sync_legacy_target_from_recipients()

        if "adminUserIds" in payload:
            self.config["adminUserIds"] = parse_admin_ids(payload.get("adminUserIds"))

        if "processingMode" in payload:
            p_mode = str(payload.get("processingMode") or "").strip().lower()
            if p_mode not in ("single", "dual"):
                raise ValueError("processingMode must be 'single' or 'dual'")
            self.config["processingMode"] = p_mode

        if "fixedApplicationFile" in payload:
            self.config["fixedApplicationFile"] = str(payload.get("fixedApplicationFile") or "").strip()

        prev_mode = self.config.get("scheduleMode")
        self.config["enabled"] = bool(payload.get("enabled", self.config["enabled"]))
        self.config["scheduleMode"] = mode
        self.config["triggerTimes"] = times
        self.config["quotaRules"] = quota_rules
        self.config["intervalMinutes"] = interval_mins
        self.config["runAt"] = run_at
        self.config["inboxDir"] = str(inbox_path)
        self.config["backupDir"] = str(backup_path)
        if "autoLoadInUi" in payload:
            self.config["autoLoadInUi"] = bool(payload["autoLoadInUi"])

        now_dt = datetime.now()
        prog = self._ensure_quota_progress(now_dt)
        if payload.get("resetQuotaProgress"):
            prog["sentByTime"] = {}
            prog["lastSentByRule"] = {}
            prog["anchorIso"] = now_dt.isoformat(timespec="seconds")
        elif "quotaRules" in payload or (mode == "quota" and prev_mode != "quota"):
            # Anchor at now when configuring new rules mid-day so remaining items pace cleanly ahead of deadlines
            prog["anchorIso"] = now_dt.isoformat(timespec="seconds")
        self._save_state()
        self._save_config()
        return self.get_public_status()

    def save_local_reference_image(
        self,
        raw_bytes: bytes,
        filename: str,
        category: str | None = None,
    ) -> dict[str, Any]:
        """Validate, classify (unless category forced), and store a local reference image."""
        decode_image_bytes(raw_bytes)
        chosen_cat = normalize_payment_category(category) or classify_reference_bytes(raw_bytes)
        inbox = Path(self.config["inboxDir"]).resolve()
        dest_dir = inbox / chosen_cat
        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(filename).name
        if Path(safe_name).suffix.lower() not in IMAGE_EXTENSIONS:
            safe_name = f"{Path(safe_name).stem or 'reference'}.jpg"
        dest_path = dest_dir / safe_name
        dest_path.write_bytes(raw_bytes)
        remaining = self._sync_cycle_state(refill_if_empty=False)
        self._sync_withdrawal_cycle_state(refill_if_empty=False)
        self._save_state()
        rel_name = self.pool_rel_name(dest_path)
        return {
            "filename": dest_path.name,
            "relPath": rel_name,
            "tag": file_tag(rel_name),
            "category": chosen_cat,
            "categoryCounts": self.category_counts(),
            "poolCount": len(self.list_queued_files()),
            "cycleRemainingCount": len(remaining),
        }

    async def ingest_telegram_file(
        self,
        file_id: str,
        file_unique_id: str,
        preferred_ext: str = ".jpg",
        category: str | None = None,
    ) -> dict[str, Any]:
        """Download an image sent in Telegram via getFile, auto-classify (or route to chosen folder), and store persistently."""
        token = self.effective_bot_token()
        if not token:
            raise ValueError("Telegram bot token is not configured.")

        safe_uid = re.sub(r"[^A-Za-z0-9_-]", "", file_unique_id) or re.sub(
            r"[^A-Za-z0-9_-]", "", file_id[:16]
        )
        inbox = Path(self.config["inboxDir"]).resolve()
        inbox.mkdir(parents=True, exist_ok=True)
        for cat in IMAGE_CATEGORIES:
            (inbox / cat).mkdir(parents=True, exist_ok=True)

        existing = list(inbox.rglob(f"*_{safe_uid}.*"))
        if existing:
            self._sync_cycle_state(refill_if_empty=False)
            self._save_state()
            rel_existing = self.pool_rel_name(existing[0])
            return {
                "added": False,
                "duplicate": True,
                "filename": existing[0].name,
                "relPath": rel_existing,
                "tag": file_tag(rel_existing),
                "category": self.pool_category_of(existing[0]),
                "categoryCounts": self.category_counts(),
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

        # Validate decoded raster & auto-identify folder before persisting
        decode_image_bytes(raw_bytes)
        forced_cat = normalize_payment_category(category)
        chosen_cat = forced_cat or await asyncio.to_thread(classify_reference_bytes, raw_bytes)

        async with self._lock:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dest_name = f"tg_{stamp}_{safe_uid}{ext}"
            dest_path = inbox / chosen_cat / dest_name
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(raw_bytes)
            remaining = self._sync_cycle_state(refill_if_empty=False)
            self._save_state()
            rel_name = self.pool_rel_name(dest_path)
            return {
                "added": True,
                "duplicate": False,
                "filename": dest_name,
                "relPath": rel_name,
                "tag": file_tag(rel_name),
                "category": chosen_cat,
                "categoryCounts": self.category_counts(),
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

        mime_type = _mime_for_filename(filename)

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

    async def send_media_group_bytes(
        self,
        chat_id: int | str,
        media_items: list[tuple[bytes, str]],
        caption: str = "",
    ) -> dict[str, Any]:
        """Send 2+ photos attached together as a single grouped Telegram media album."""
        if not media_items:
            raise ValueError("At least one image is required.")
        if len(media_items) == 1:
            return await self.send_photo_bytes(
                chat_id, media_items[0][0], media_items[0][1], caption=caption
            )

        token = self.effective_bot_token()
        if not token or not str(chat_id).strip():
            return {
                "status": "skipped",
                "message": "Bot token or chat ID missing.",
                "messageId": None,
            }

        media_payload: list[dict[str, Any]] = []
        files_payload: dict[str, tuple[str, bytes, str]] = {}
        for idx, (img_bytes, fname) in enumerate(media_items):
            key = f"photo{idx}"
            entry: dict[str, Any] = {"type": "photo", "media": f"attach://{key}"}
            if idx == 0 and caption:
                entry["caption"] = caption[:1024]
            media_payload.append(entry)
            files_payload[key] = (fname, img_bytes, _mime_for_filename(fname))

        url = f"https://api.telegram.org/bot{token}/sendMediaGroup"
        try:
            async with self.make_http_client(timeout=45.0) as client:
                resp = await client.post(
                    url,
                    data={"chat_id": str(chat_id), "media": json.dumps(media_payload)},
                    files=files_payload,
                )
            data = resp.json()
            if resp.status_code >= 400 or not data.get("ok"):
                desc = _scrub_secret(str(data.get("description") or resp.text[:200]), token)
                return {
                    "status": "error",
                    "message": f"Telegram API error ({resp.status_code}): {desc}",
                    "messageId": None,
                }
            res_list = data.get("result") or []
            msg_id = res_list[0].get("message_id") if isinstance(res_list, list) and res_list else None
            return {"status": "sent", "message": "Delivered", "messageId": msg_id}
        except Exception as exc:
            safe_err = _scrub_secret(str(exc), token)
            return {"status": "error", "message": safe_err, "messageId": None}

    async def _send_telegram_photo(
        self,
        png_bytes: bytes,
        filename: str,
        caption: str,
        extra_photos: list[tuple[bytes, str]] | None = None,
    ) -> dict[str, Any]:
        token = self.effective_bot_token()
        targets = self.effective_target_recipients()
        ready = [(uid, uname) for uid, uname in targets if uid]
        pending = [uname for uid, uname in targets if not uid and uname]

        if not token or not ready:
            if not token:
                hint = " Set Telegram Bot Token first."
            elif pending:
                hint = f" Ask {', '.join(pending)} to press /start on the bot first."
            else:
                hint = " Add an active recipient User ID or @username in Telegram tab."
            return {
                "status": "skipped",
                "message": f"Bot token or Target User ID not configured.{hint}",
                "messageId": None,
            }

        delivered: list[str] = []
        failed: list[str] = []
        first_msg_id: int | None = None
        for uid, uname in ready:
            who = f"{uname} ({uid})" if uname else uid
            if extra_photos:
                res = await self.send_media_group_bytes(
                    uid, [(png_bytes, filename), *extra_photos], caption=caption
                )
            else:
                res = await self.send_photo_bytes(uid, png_bytes, filename, caption=caption)
            if res["status"] == "sent":
                delivered.append(who)
                if first_msg_id is None:
                    first_msg_id = res.get("messageId")
            else:
                failed.append(f"{who}: {res.get('message') or 'send failed'}")

        if delivered:
            if len(delivered) == 1 and not failed and not pending:
                msg = f"Delivered to {delivered[0]}"
            else:
                msg = f"Delivered to {len(delivered)}/{len(targets)} recipients ({', '.join(delivered)})"
                if pending:
                    msg += f" · pending /start: {', '.join(pending)}"
                if failed:
                    msg += f" · failed: {'; '.join(failed)}"
            return {"status": "sent", "message": msg, "messageId": first_msg_id}

        return {"status": "error", "message": "; ".join(failed), "messageId": None}

    async def push_current_output(
        self,
        left_bytes: bytes,
        left_name: str,
        right_bytes: bytes | None = None,
        right_name: str | None = None,
        caption: str = "",
    ) -> dict[str, Any]:
        """Manually push currently edited canvas image(s) directly to Telegram."""
        decode_image_bytes(left_bytes)
        if right_bytes is not None:
            decode_image_bytes(right_bytes)
            note = caption or f"PhoText Manual Dual Push · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            tg_res = await self._send_telegram_photo(
                left_bytes,
                left_name or "application-proof.png",
                note,
                extra_photos=[(right_bytes, right_name or "withdrawal-proof.png")],
            )
        else:
            note = caption or f"PhoText Manual Push · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            tg_res = await self._send_telegram_photo(
                left_bytes, left_name or "edited-proof.png", note
            )
        return {
            "ok": tg_res["status"] == "sent",
            "telegramStatus": tg_res["status"],
            "telegramMessage": tg_res["message"],
            "telegramMessageId": tg_res["messageId"],
        }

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

                targets = self.effective_target_recipients()
                ready = [(uid, uname) for uid, uname in targets if uid]
                pending = [uname for uid, uname in targets if not uid and uname]
                if not ready:
                    if pending:
                        raise ValueError(
                            f"Bot @{bot_user} connected! Waiting for {', '.join(pending)} to open https://t.me/{bot_user} and send /start once (or enter numeric Recipient User ID)."
                        )
                    raise ValueError(
                        f"Bot @{bot_user} connected! Add a Recipient User ID or @username first."
                    )

                delivered: list[str] = []
                failed: list[str] = []
                first_msg_id: int | None = None
                for uid, uname in ready:
                    who = f"{uname} ({uid})" if uname else uid
                    msg_resp = await client.post(
                        f"{base}/sendMessage",
                        json={
                            "chat_id": uid,
                            "text": f"PhoText Local bot connected (@{bot_user}) at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}.",
                        },
                    )
                    msg_json = msg_resp.json()
                    if msg_resp.status_code >= 400 or not msg_json.get("ok"):
                        desc = _scrub_secret(str(msg_json.get("description") or msg_resp.text[:200]), token)
                        failed.append(f"{who}: {desc}")
                    else:
                        delivered.append(who)
                        if first_msg_id is None:
                            first_msg_id = msg_json["result"].get("message_id")

                if not delivered:
                    raise ValueError(f"Bot cannot message recipient(s): {'; '.join(failed)}")

            if len(delivered) == 1 and not pending and not failed:
                detail = f"Test message delivered via @{bot_user} to {delivered[0]}"
            else:
                detail = f"Test message delivered via @{bot_user} to {len(delivered)}/{len(targets)} recipients ({', '.join(delivered)})"
                if pending:
                    detail += f" · pending /start: {', '.join(pending)}"
                if failed:
                    detail += f" · failed: {'; '.join(failed)}"
            return {
                "ok": True,
                "botUsername": bot_user,
                "messageId": first_msg_id,
                "detail": detail,
            }
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(_scrub_secret(str(exc), token)) from exc

    async def run_next_queued_image(
        self,
        now: datetime | None = None,
        mode_override: str | None = None,
        app_file_override: str | None = None,
    ) -> dict[str, Any]:
        """Run either Single or Dual (selected App Proof -> Credited -> looped Withdrawal Proof) pipeline and send to Telegram."""
        async with self._lock:
            current_dt = now or datetime.now()
            inbox_dir, backup_dir = _validate_and_prepare_dirs(
                self.config["inboxDir"], self.config["backupDir"]
            )
            active_mode = mode_override or str(self.config.get("processingMode") or "single")
            if active_mode == "dual":
                app_path = self.resolve_fixed_application_file(preferred_override=app_file_override)
                if not app_path or not app_path.exists():
                    return {
                        "ok": False,
                        "detail": "Dual mode requires at least 1 reference image in 'Application Payment'.",
                        "status": self.get_public_status(),
                    }
                w_remaining = self._sync_withdrawal_cycle_state(refill_if_empty=True)
                if not w_remaining:
                    return {
                        "ok": False,
                        "detail": "Dual mode requires at least 1 reference image in 'Withdrawal Payment'.",
                        "status": self.get_public_status(),
                    }

                w_rel = w_remaining.pop(0)
                self.state["withdrawalCycleRemainingFiles"] = w_remaining
                withd_path = inbox_dir / w_rel
                app_rel = self.pool_rel_name(app_path)

                stamp = current_dt.strftime("%Y%m%d_%H%M%S")
                self.state["runCounter"] = int(self.state.get("runCounter") or 0) + 1
                run_seq = self.state["runCounter"]
                run_id = f"run_{stamp}_{run_seq}"

                dual_out = await asyncio.to_thread(
                    process_dual_images_headless,
                    app_path.read_bytes(),
                    withd_path.read_bytes(),
                    current_dt,
                )
                png_bytes: bytes = dual_out["pngBytes"]
                left_png_bytes: bytes = dual_out["leftPngBytes"]
                right_png_bytes: bytes = dual_out["rightPngBytes"]
                app_plan: dict[str, Any] = dual_out["appPlan"]
                withd_plan: dict[str, Any] = dual_out["withdrawalPlan"]

                edited_name = f"dual-{app_path.stem}-{withd_path.stem}-edited-{stamp}_{run_seq}.png"
                edited_path = backup_dir / "edited" / edited_name
                edited_path.write_bytes(png_bytes)

                date_summary = ", ".join(d["current"] for d in app_plan.get("dates", [])) or "unchanged"
                time_summary = ", ".join(t["current"] for t in app_plan.get("times", [])) or "unchanged"
                cred_disp = dual_out.get("creditedDisplay") or "auto"
                amt_summary = f"Credited: {cred_disp}"
                w_cycle = int(self.state.get("withdrawalCycleNumber") or 1)
                w_all_rels = [self.pool_rel_name(p) for p in self.list_queued_files(category=WITHDRAWAL_PAYMENT_CATEGORY)]
                w_total = len(w_all_rels)
                w_image_id = (w_all_rels.index(w_rel) + 1) if w_rel in w_all_rels else None
                app_all_rels = [self.pool_rel_name(p) for p in self.list_queued_files(category=APP_PAYMENT_CATEGORY)]
                app_image_id = (app_all_rels.index(app_rel) + 1) if app_rel in app_all_rels else None
                caption = (
                    "Payment Proof\n"
                    f"Date: {date_summary} · Time: {time_summary}\n"
                    f"{amt_summary}"
                )

                tg_res = await self._send_telegram_photo(
                    left_png_bytes,
                    f"app-{app_path.stem}-{stamp}.png",
                    caption,
                    extra_photos=[(right_png_bytes, f"withdrawal-{withd_path.stem}-{stamp}.png")],
                )

                record = {
                    "id": run_id,
                    "mode": "dual",
                    "timestamp": current_dt.strftime("%Y-%m-%d %H:%M:%S"),
                    "sourceFile": app_path.name,
                    "sourceRelPath": app_rel,
                    "sourceImageId": app_image_id,
                    "sourceCategory": APP_PAYMENT_CATEGORY,
                    "sourcePath": str(app_path),
                    "backupOriginalPath": str(app_path),
                    "secondarySourceFile": withd_path.name,
                    "secondarySourceRelPath": w_rel,
                    "secondaryImageId": w_image_id,
                    "secondarySourceCategory": WITHDRAWAL_PAYMENT_CATEGORY,
                    "secondarySourcePath": str(withd_path),
                    "editedPath": str(edited_path),
                    "editedFile": edited_name,
                    "updatedCount": int(dual_out["updatedCount"]),
                    "cycleNumber": w_cycle,
                    "cycleRemaining": len(w_remaining),
                    "poolTotal": w_total,
                    "dateSummary": date_summary,
                    "timeSummary": time_summary,
                    "amountSummary": amt_summary,
                    "creditedCents": dual_out.get("creditedCents"),
                    "regionOverrides": app_plan.get("updates", {}),
                    "appOverrides": app_plan.get("updates", {}),
                    "withdrawalOverrides": withd_plan.get("updates", {}),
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
            source_cat = self.pool_category_of(source_path)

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
            cat_line = f"[{source_cat}] " if source_cat in IMAGE_CATEGORIES else ""
            caption = (
                f"PhoText Auto Proof · {cat_line}Cycle #{cycle_num} ({used_in_cycle}/{total_pool})\n"
                f"Date: {date_summary}\n"
                f"Time: {time_summary}\n"
                f"Amount: {amt_summary}"
            )

            tg_res = await self._send_telegram_photo(png_bytes, edited_name, caption)

            record = {
                "id": run_id,
                "mode": "single",
                "timestamp": current_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "sourceFile": source_path.name,
                "sourceRelPath": chosen_name,
                "sourceCategory": source_cat,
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
                if kind == "source":
                    keys = ("sourcePath", "backupOriginalPath")
                elif kind == "secondary_source":
                    keys = ("secondarySourcePath",)
                else:
                    keys = ("editedPath",)
                for k in keys:
                    p = Path(str(r.get(k) or ""))
                    if p.exists() and p.is_file():
                        return p
        return None

    async def scheduler_tick(self, now: datetime | None = None) -> bool:
        """Check whether configured trigger time/duration has arrived; returns True if run executed."""
        if not self.config.get("enabled"):
            return False
        if self.config.get("processingMode") == "dual":
            if not self.resolve_fixed_application_file() or not self.list_queued_files(
                category=WITHDRAWAL_PAYMENT_CATEGORY
            ):
                return False
        elif not self.list_queued_files():
            return False

        cur = now or datetime.now()
        mode = self.config.get("scheduleMode", "quota")
        should_fire = False
        slot_marker = ""
        quota_rule_hit: str | None = None
        quota_app_override: str | None = None

        if mode == "quota":
            plan = self.compute_quota_plan(cur)
            next_dt = plan.get("nextTriggerDt")
            active_time = plan.get("activeRuleTime")
            if active_time and next_dt and cur >= next_dt:
                should_fire = True
                quota_rule_hit = active_time
                for pr in plan.get("rules") or []:
                    if pr.get("ruleKey") == active_time and pr.get("appFile"):
                        quota_app_override = str(pr["appFile"])
                        break

        elif mode == "daily":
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

        if quota_rule_hit:
            prog = self._ensure_quota_progress(cur)
            sent_map = prog["sentByTime"]
            sent_map[quota_rule_hit] = int(sent_map.get(quota_rule_hit, 0)) + 1
            last_sent_map = prog.setdefault("lastSentByRule", {})
            last_sent_map[quota_rule_hit] = cur.isoformat(timespec="seconds")
            prog["anchorIso"] = cur.isoformat(timespec="seconds")
        if slot_marker:
            self.state["lastTriggeredSlot"] = slot_marker
        if mode == "once":
            self.config["enabled"] = False
            self._save_config()
        self._save_state()

        await self.run_next_queued_image(now=cur, app_file_override=quota_app_override)
        return True


_MANAGER: AutomationManager | None = None


def get_automation_manager() -> AutomationManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = AutomationManager()
    return _MANAGER
