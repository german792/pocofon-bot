"""
POCO AI Studio & Bot — User Access Whitelist Manager
Controls which Telegram users are authorized to use the bot in PM and groups.
Persists whitelist in data/allowed_users.json.
"""

import os
import json
import time
import hmac
import logging
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Callable, Awaitable

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import Message, CallbackQuery, TelegramObject, User, InlineKeyboardMarkup, InlineKeyboardButton
import config

logger = logging.getLogger(__name__)

DATA_DIR = config.BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_USERS_FILE = DATA_DIR / "allowed_users.json"

# Permanent super-admins (always allowed, cannot be revoked)
DEFAULT_ADMIN_USERNAMES = ["germanustinf", "german792", "german_ustinf"]

GITHUB_SYNC_TOKEN = os.getenv("GH_PAT") or os.getenv("GITHUB_TOKEN") or ""
GITHUB_REPO = os.getenv("GITHUB_REPOSITORY") or "german792/pocofon-bot2"
_github_file_sha: Optional[str] = None
_gh_synced_initially = False

# In-memory cached state
_access_cache: Optional[Dict[str, Any]] = None


def _fetch_from_github_sync():
    """Fetch allowed_users.json from GitHub repo on startup if available."""
    global _access_cache, _github_file_sha, _gh_synced_initially
    if _gh_synced_initially:
        return
    _gh_synced_initially = True
    if not GITHUB_SYNC_TOKEN or not GITHUB_REPO:
        return
    try:
        import urllib.request
        import base64
        url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/data/allowed_users.json"
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {GITHUB_SYNC_TOKEN}",
                "User-Agent": "poco-bot-access-sync",
                "Accept": "application/vnd.github.v3+json",
            }
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            _github_file_sha = res.get("sha")
            raw_bytes = base64.b64decode(res.get("content", ""))
            gh_data = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(gh_data, dict):
                if _access_cache is None:
                    _access_cache = gh_data
                else:
                    for adm in gh_data.get("admins", {}).get("usernames", []):
                        if adm.lower() not in [u.lower() for u in _access_cache["admins"]["usernames"]]:
                            _access_cache["admins"]["usernames"].append(adm)
                    for u in gh_data.get("allowed_usernames", []):
                        if u.lower() not in [x.lower() for x in _access_cache.get("allowed_usernames", [])]:
                            _access_cache["allowed_usernames"].append(u)
                    for uid in gh_data.get("allowed_user_ids", []):
                        if uid not in _access_cache.get("allowed_user_ids", []):
                            _access_cache["allowed_user_ids"].append(uid)
                    for u in gh_data.get("dm_usernames", []):
                        if u.lower() not in [x.lower() for x in _access_cache.setdefault("dm_usernames", [])]:
                            _access_cache["dm_usernames"].append(u)
                    for uid in gh_data.get("dm_user_ids", []):
                        if uid not in _access_cache.setdefault("dm_user_ids", []):
                            _access_cache["dm_user_ids"].append(uid)
                    for gid, ginfo in gh_data.get("allowed_groups", {}).items():
                        if gid not in _access_cache.get("allowed_groups", {}):
                            _access_cache["allowed_groups"][gid] = ginfo
                    for k, v in gh_data.get("details", {}).items():
                        if k not in _access_cache.get("details", {}):
                            _access_cache["details"][k] = v
                logger.info(f"Loaded allowed_users.json from GitHub ({GITHUB_REPO})")
    except Exception as e:
        logger.debug(f"GitHub access fetch note: {e}")


def _sync_to_github_async():
    """Background thread to push updated allowed_users.json to GitHub with [skip ci]."""
    import threading
    t = threading.Thread(target=_sync_to_github_worker, daemon=True)
    t.start()


def _sync_to_github_worker():
    global _github_file_sha, _access_cache
    if not GITHUB_SYNC_TOKEN or not GITHUB_REPO or _access_cache is None:
        return
    try:
        import urllib.request
        import base64
        url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/data/allowed_users.json"

        # If sha is not known, fetch current sha
        if not _github_file_sha:
            try:
                chk_req = urllib.request.Request(
                    url,
                    headers={
                        "Authorization": f"Bearer {GITHUB_SYNC_TOKEN}",
                        "User-Agent": "poco-bot-access-sync",
                    }
                )
                with urllib.request.urlopen(chk_req, timeout=5.0) as chk_resp:
                    chk_data = json.loads(chk_resp.read().decode("utf-8"))
                    _github_file_sha = chk_data.get("sha")
            except Exception:
                pass

        content_bytes = json.dumps(_access_cache, indent=2, ensure_ascii=False).encode("utf-8")
        payload = {
            "message": "Update allowed_users.json [skip ci]",
            "content": base64.b64encode(content_bytes).decode("ascii"),
        }
        if _github_file_sha:
            payload["sha"] = _github_file_sha

        put_req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {GITHUB_SYNC_TOKEN}",
                "User-Agent": "poco-bot-access-sync",
                "Content-Type": "application/json",
            },
            method="PUT"
        )
        with urllib.request.urlopen(put_req, timeout=7.0) as resp:
            resp_data = json.loads(resp.read().decode("utf-8"))
            _github_file_sha = resp_data.get("content", {}).get("sha")
            logger.info(f"Successfully synced allowed_users.json to GitHub ({GITHUB_REPO})")
    except Exception as e:
        logger.warning(f"Failed to sync allowed_users.json to GitHub: {e}")


def _load_access_data() -> Dict[str, Any]:
    global _access_cache
    if _access_cache is not None:
        return _access_cache

    # First attempt to fetch from GitHub repository
    _fetch_from_github_sync()
    if _access_cache is not None:
        return _access_cache

    default_data = {
        "admins": {
            "usernames": list(DEFAULT_ADMIN_USERNAMES),
            "user_ids": []
        },
        "allowed_usernames": list(DEFAULT_ADMIN_USERNAMES),
        "allowed_user_ids": [],
        "allowed_groups": {},
        "details": {
            "germanustinf": {
                "username": "GermanUstinf",
                "added_at": time.time(),
                "added_by": "system",
                "role": "superadmin"
            }
        }
    }

    if not ALLOWED_USERS_FILE.exists():
        _access_cache = default_data
        _save_access_data()
        return _access_cache

    try:
        content = ALLOWED_USERS_FILE.read_text(encoding="utf-8")
        data = json.loads(content)
        if isinstance(data, dict):
            # Ensure required structures exist
            if "admins" not in data or not isinstance(data["admins"], dict):
                data["admins"] = {"usernames": list(DEFAULT_ADMIN_USERNAMES), "user_ids": []}
            if "allowed_usernames" not in data or not isinstance(data["allowed_usernames"], list):
                data["allowed_usernames"] = list(DEFAULT_ADMIN_USERNAMES)
            if "allowed_user_ids" not in data or not isinstance(data["allowed_user_ids"], list):
                data["allowed_user_ids"] = []
            if "allowed_groups" not in data or not isinstance(data["allowed_groups"], dict):
                data["allowed_groups"] = {}
            if "details" not in data or not isinstance(data["details"], dict):
                data["details"] = {}

            # Always ensure GermanUstinf is in admins and allowed
            for adm in DEFAULT_ADMIN_USERNAMES:
                if adm not in [u.lower() for u in data["admins"]["usernames"]]:
                    data["admins"]["usernames"].append(adm)
                if adm not in [u.lower() for u in data["allowed_usernames"]]:
                    data["allowed_usernames"].append(adm)

            _access_cache = data
        else:
            _access_cache = default_data
    except Exception as e:
        logger.error(f"Error loading allowed_users.json: {e}")
        _access_cache = default_data

    return _access_cache


def _save_access_data():
    global _access_cache
    if _access_cache is None:
        return
    try:
        tmp_file = ALLOWED_USERS_FILE.with_suffix(".tmp")
        tmp_file.write_text(json.dumps(_access_cache, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp_file.replace(ALLOWED_USERS_FILE)
    except Exception as e:
        logger.error(f"Error saving allowed_users.json: {e}")

    # Asynchronously persist to GitHub repository
    _sync_to_github_async()


def is_admin(user: Optional[User]) -> bool:
    """Check if the user is an admin / owner, and auto-learn their numeric user ID."""
    if not user:
        return False

    data = _load_access_data()
    is_adm = False

    # Check username
    if user.username:
        u_lower = user.username.strip().lower()
        if (
            u_lower in [adm.lower() for adm in data["admins"].get("usernames", [])]
            or u_lower in DEFAULT_ADMIN_USERNAMES
            or u_lower in [adm.lower() for adm in getattr(config, "ADMIN_TELEGRAM_USERNAMES", [])]
        ):
            is_adm = True

    # Check user ID
    if user.id:
        if (
            user.id in data["admins"].get("user_ids", [])
            or user.id in getattr(config, "ADMIN_TELEGRAM_IDS", [])
        ):
            is_adm = True
        env_admin_ids = [
            int(x.strip()) for x in os.getenv("ADMIN_USER_IDS", "").split(",") if x.strip().isdigit()
        ]
        if user.id in env_admin_ids:
            is_adm = True

    if is_adm and user.id:
        changed = False
        if user.id not in data["admins"].get("user_ids", []):
            data["admins"]["user_ids"].append(user.id)
            changed = True
        if user.id not in data.get("allowed_user_ids", []):
            data["allowed_user_ids"].append(user.id)
            changed = True
        if user.username:
            u_lower = user.username.strip().lower()
            if u_lower in data.get("details", {}) and not data["details"][u_lower].get("user_id"):
                data["details"][u_lower]["user_id"] = user.id
                changed = True
        if changed:
            _save_access_data()

    return is_adm


def get_admin_user_ids() -> List[int]:
    """Get list of known admin Telegram user IDs."""
    data = _load_access_data()
    ids = list(data.get("admins", {}).get("user_ids", []))
    for adm_id in getattr(config, "ADMIN_TELEGRAM_IDS", []):
        if adm_id not in ids:
            ids.append(adm_id)
    return ids


def _clean_identifier(identifier: str) -> str:
    return (
        (identifier or "")
        .replace("https://t.me/", "")
        .replace("http://t.me/", "")
        .replace("t.me/", "")
        .lstrip("@")
        .strip()
    )


def grant_admin(
    identifier: str = "",
    user_id: Optional[int] = None,
    username: Optional[str] = None,
    added_by: str = "admin",
) -> Tuple[bool, str]:
    """Grant admin privileges to a user by @username, numeric Telegram ID, or User fields."""
    data = _load_access_data()
    admins = data.setdefault("admins", {"usernames": list(DEFAULT_ADMIN_USERNAMES), "user_ids": []})
    adm_unames: List[str] = admins.setdefault("usernames", [])
    adm_ids: List[int] = admins.setdefault("user_ids", [])

    clean = _clean_identifier(identifier)
    uid = user_id
    uname = (username or "").lstrip("@").strip().lower()

    if clean:
        if clean.isdigit():
            uid = uid or int(clean)
        else:
            uname = uname or clean.lower()

    if not uid and not uname:
        return False, "❌ Укажите @username, Telegram ID или ответьте на сообщение пользователя."

    added_any = False
    if uname:
        if uname not in [u.lower() for u in adm_unames]:
            adm_unames.append(uname)
            added_any = True
        if uname not in [u.lower() for u in data.get("allowed_usernames", [])]:
            data["allowed_usernames"].append(uname)
    if uid:
        if uid not in adm_ids:
            adm_ids.append(int(uid))
            added_any = True
        if uid not in data.get("allowed_user_ids", []):
            data["allowed_user_ids"].append(int(uid))
        if int(uid) not in config.ADMIN_TELEGRAM_IDS:
            config.ADMIN_TELEGRAM_IDS.append(int(uid))

    _save_access_data()
    label = f"@{uname}" if uname else f"ID <code>{uid}</code>"
    if uname and uid:
        label = f"@{uname} (ID <code>{uid}</code>)"
    if added_any:
        return True, f"👑 Пользователю {label} <b>выданы права администратора</b>."
    return True, f"👑 Пользователь {label} уже является администратором."


def revoke_admin(
    identifier: str = "",
    user_id: Optional[int] = None,
    username: Optional[str] = None,
) -> Tuple[bool, str]:
    """Revoke admin privileges from a user (permanent super-admins are protected)."""
    data = _load_access_data()
    admins = data.setdefault("admins", {"usernames": list(DEFAULT_ADMIN_USERNAMES), "user_ids": []})
    adm_unames: List[str] = admins.setdefault("usernames", [])
    adm_ids: List[int] = admins.setdefault("user_ids", [])

    clean = _clean_identifier(identifier)
    uid = user_id
    uname = (username or "").lstrip("@").strip().lower()

    if clean:
        if clean.isdigit():
            uid = uid or int(clean)
        else:
            uname = uname or clean.lower()

    if not uid and not uname:
        return False, "❌ Укажите @username, Telegram ID или ответьте на сообщение пользователя."

    if uname and uname in [u.lower() for u in DEFAULT_ADMIN_USERNAMES]:
        return False, f"🔒 Нельзя забрать права у главного создателя (@{uname})."

    removed = False
    if uname:
        new_unames = [u for u in adm_unames if u.lower() != uname]
        if len(new_unames) != len(adm_unames):
            admins["usernames"] = new_unames
            removed = True
        known_uid = lookup_user_id(uname)
        if known_uid and known_uid in adm_ids:
            admins["user_ids"] = [x for x in adm_ids if x != known_uid]
            removed = True
            if known_uid in config.ADMIN_TELEGRAM_IDS:
                config.ADMIN_TELEGRAM_IDS.remove(known_uid)
    if uid:
        if int(uid) in adm_ids:
            admins["user_ids"] = [x for x in admins.get("user_ids", []) if x != int(uid)]
            removed = True
        if int(uid) in config.ADMIN_TELEGRAM_IDS:
            config.ADMIN_TELEGRAM_IDS.remove(int(uid))

    if removed:
        _save_access_data()
        label = f"@{uname}" if uname else f"ID <code>{uid}</code>"
        return True, f"✅ У пользователя {label} <b>забраны права администратора</b>."
    label = f"@{uname}" if uname else f"ID <code>{uid}</code>"
    return False, f"ℹ️ Пользователь {label} не найден в списке администраторов."


def list_admins() -> Dict[str, List[Any]]:
    """Return current list of admin usernames and numeric IDs."""
    data = _load_access_data()
    admins = data.get("admins", {})
    unames = list(dict.fromkeys([u.lower() for u in admins.get("usernames", [])] + list(DEFAULT_ADMIN_USERNAMES)))
    uids = list(dict.fromkeys([int(x) for x in admins.get("user_ids", [])] + [int(x) for x in getattr(config, "ADMIN_TELEGRAM_IDS", [])]))
    return {"usernames": unames, "user_ids": uids}


def is_dm_allowed(user: Optional[User]) -> bool:
    """Strict DM (private chat / ЛС) check: ONLY admins or explicitly granted /addls users."""
    if not user:
        return False
    if is_admin(user):
        return True
    data = _load_access_data()
    dm_ids = {int(x) for x in data.get("dm_user_ids", []) if str(x).lstrip("-").isdigit()}
    if user.id and user.id in dm_ids:
        return True
    uname = (user.username or "").strip().lower()
    dm_unames = {str(u).lstrip("@").strip().lower() for u in data.get("dm_usernames", [])}
    if uname and uname in dm_unames:
        if user.id and user.id not in dm_ids:
            data.setdefault("dm_user_ids", []).append(int(user.id))
            _save_access_data()
        return True
    return False


def grant_dm_access(
    identifier: str = "",
    user_id: Optional[int] = None,
    username: Optional[str] = None,
    added_by: str = "admin",
) -> Tuple[bool, str]:
    """Grant a user permission to message and generate in bot DM (ЛС)."""
    data = _load_access_data()
    dm_ids: List[int] = data.setdefault("dm_user_ids", [])
    dm_unames: List[str] = data.setdefault("dm_usernames", [])

    clean = _clean_identifier(identifier)
    uid = user_id
    uname = (username or "").lstrip("@").strip().lower()
    if clean:
        if clean.isdigit():
            uid = uid or int(clean)
        else:
            uname = uname or clean.lower()

    if not uid and not uname:
        return False, "❌ Укажите @username, Telegram ID или ответьте на сообщение пользователя."

    added = False
    if uname and uname not in [u.lower() for u in dm_unames]:
        dm_unames.append(uname)
        added = True
    if uid and int(uid) not in dm_ids:
        dm_ids.append(int(uid))
        added = True
    # Also ensure allowed_usernames/ids includes them so callbacks/features work seamlessly
    if uname and uname not in [u.lower() for u in data.get("allowed_usernames", [])]:
        data.setdefault("allowed_usernames", []).append(uname)
    if uid and int(uid) not in data.get("allowed_user_ids", []):
        data.setdefault("allowed_user_ids", []).append(int(uid))

    _save_access_data()
    label = f"@{uname}" if uname else f"ID <code>{uid}</code>"
    if uname and uid:
        label = f"@{uname} (ID <code>{uid}</code>)"
    if added:
        return True, f"✅ Пользователю {label} <b>открыт доступ в ЛС бота</b>."
    return True, f"ℹ️ У пользователя {label} уже открыт доступ в ЛС бота."


def revoke_dm_access(
    identifier: str = "",
    user_id: Optional[int] = None,
    username: Optional[str] = None,
) -> Tuple[bool, str]:
    """Revoke a user's DM (ЛС) access."""
    data = _load_access_data()
    dm_ids: List[int] = data.setdefault("dm_user_ids", [])
    dm_unames: List[str] = data.setdefault("dm_usernames", [])

    clean = _clean_identifier(identifier)
    uid = user_id
    uname = (username or "").lstrip("@").strip().lower()
    if clean:
        if clean.isdigit():
            uid = uid or int(clean)
        else:
            uname = uname or clean.lower()

    if not uid and not uname:
        return False, "❌ Укажите @username, Telegram ID или ответьте на сообщение пользователя."

    removed = False
    if uname:
        new_u = [u for u in dm_unames if u.lower() != uname]
        if len(new_u) != len(dm_unames):
            data["dm_usernames"] = new_u
            removed = True
        known = lookup_user_id(uname)
        if known and known in dm_ids:
            data["dm_user_ids"] = [x for x in dm_ids if x != known]
            removed = True
    if uid and int(uid) in data.get("dm_user_ids", []):
        data["dm_user_ids"] = [x for x in data["dm_user_ids"] if x != int(uid)]
        removed = True

    label = f"@{uname}" if uname else f"ID <code>{uid}</code>"
    if removed:
        _save_access_data()
        return True, f"🚫 У пользователя {label} <b>закрыт доступ в ЛС бота</b>."
    return False, f"ℹ️ Пользователь {label} не найден в списке доступа в ЛС."


def revoke_all_dm_access() -> Tuple[int, str]:
    """Revoke DM (ЛС) access from ALL non-admin users at once."""
    data = _load_access_data()
    old_unames = list(dict.fromkeys([str(u).lstrip("@").strip().lower() for u in data.get("dm_usernames", []) if str(u).strip()]))
    old_ids = list(dict.fromkeys([int(x) for x in data.get("dm_user_ids", []) if str(x).lstrip("-").isdigit()]))
    removed_count = max(len(old_unames), len(old_ids))

    data["dm_usernames"] = []
    data["dm_user_ids"] = []
    _save_access_data()

    if removed_count > 0:
        return removed_count, (
            f"🚫 <b>Доступ в ЛС бота закрыт у всех пользователей!</b>\n"
            f"Удалено из списка ЛС: <b>{removed_count}</b> чел.\n\n"
            f"<i>Теперь писать и генерировать в ЛС бота могут только администраторы.</i>"
        )
    return 0, (
        "🚫 <b>Список доступа в ЛС уже пуст.</b>\n"
        "<i>Доступ в ЛС бота закрыт для всех, кроме администраторов.</i>"
    )


def list_dm_users() -> Dict[str, List[Any]]:
    """Return all users explicitly granted DM (ЛС) access."""
    data = _load_access_data()
    return {
        "usernames": list(dict.fromkeys([u.lower() for u in data.get("dm_usernames", [])])),
        "user_ids": list(dict.fromkeys([int(x) for x in data.get("dm_user_ids", []) if str(x).lstrip("-").isdigit()])),
    }


def lookup_user_id(identifier: str) -> Optional[int]:
    """Look up numeric user ID by username or ID string if known."""
    data = _load_access_data()
    clean = (
        (identifier or "")
        .replace("https://t.me/", "")
        .replace("http://t.me/", "")
        .replace("t.me/", "")
        .lstrip("@")
        .strip()
        .lower()
    )
    if not clean:
        return None
    if clean.isdigit():
        return int(clean)
    if clean in data.get("details", {}):
        return data["details"][clean].get("user_id")
    for val in data.get("details", {}).values():
        if (val.get("username") or "").lower() == clean:
            return val.get("user_id")
    return None


def is_user_allowed(user: Optional[User]) -> bool:
    """Check if the user is authorized to use the bot."""
    if not user:
        return False

    if is_admin(user):
        return True

    data = _load_access_data()
    uid = user.id
    uname = (user.username or "").strip().lower()

    # 1. Check user ID (support int and string representations)
    allowed_uids = {int(x) for x in data.get("allowed_user_ids", []) if str(x).lstrip("-").isdigit()}
    if uid and uid in allowed_uids:
        # Bind username if user now has one
        allowed_unames = {str(u).lstrip("@").strip().lower() for u in data.get("allowed_usernames", [])}
        if uname and uname not in allowed_unames:
            data["allowed_usernames"].append(uname)
            if str(uid) in data.get("details", {}):
                data["details"][str(uid)]["username"] = user.username or ""
            _save_access_data()
        return True

    # 2. Check username (case-insensitive and leading @ stripped)
    allowed_unames = {str(u).lstrip("@").strip().lower() for u in data.get("allowed_usernames", [])}
    if uname and uname in allowed_unames:
        # Auto-learn user ID for future requests
        if uid and uid not in allowed_uids:
            data["allowed_user_ids"].append(uid)
            if uname in data.get("details", {}):
                data["details"][uname]["user_id"] = uid
            _save_access_data()
        return True

    # 3. Check details dictionary directly
    if uid and str(uid) in data.get("details", {}):
        return True
    if uname and uname in data.get("details", {}):
        return True

    return False


def is_group_allowed(chat_id: Optional[int]) -> bool:
    """Check if full group access (/allow all) is enabled for this chat."""
    if not chat_id:
        return False
    data = _load_access_data()
    groups = data.get("allowed_groups", {})
    if isinstance(groups, dict):
        return str(chat_id) in groups or chat_id in groups
    elif isinstance(groups, list):
        return chat_id in groups or str(chat_id) in groups
    return False


def allow_group(chat_id: int, chat_title: str = "", added_by: str = "") -> Tuple[bool, str]:
    """Enable bot access for all users in this group."""
    data = _load_access_data()
    if not isinstance(data.get("allowed_groups"), dict):
        data["allowed_groups"] = {}

    key = str(chat_id)
    title = chat_title or f"Group {chat_id}"
    data["allowed_groups"][key] = {
        "chat_id": chat_id,
        "title": title,
        "added_at": time.time(),
        "added_by": added_by or "admin"
    }
    _save_access_data()
    return True, (
        f"🎉 <b>Доступ открыт для всех участников группы «{title}»!</b>\n\n"
        f"Теперь любой участник этой группы может свободно генерировать видео, пользоваться командами и кнопками бота <b>Poco AI</b>."
    )


def revoke_group(chat_id: int) -> Tuple[bool, str]:
    """Disable full group access (/allow all)."""
    data = _load_access_data()
    groups = data.get("allowed_groups", {})
    key = str(chat_id)
    if key in groups or chat_id in groups:
        groups.pop(key, None)
        groups.pop(chat_id, None)
        _save_access_data()
        return True, "🔒 <b>Общий доступ для этой группы закрыт!</b>\nТеперь бот отвечает только пользователям из белого списка."
    return False, "⚠️ Для этой группы общий доступ не был активирован."


def get_allowed_groups_list() -> List[Dict[str, Any]]:
    """Return list of groups with full access (/allow all)."""
    data = _load_access_data()
    groups = data.get("allowed_groups", {})
    if isinstance(groups, dict):
        return list(groups.values())
    return []


def auto_allow_group_member(user: Optional[User], chat_id: int):
    """Automatically record a group member from an allowed group so they gain seamless access."""
    if not user or not user.id:
        return
    data = _load_access_data()
    uid = user.id
    uname = (user.username or "").strip().lower()
    changed = False
    if uid not in data.get("allowed_user_ids", []):
        data["allowed_user_ids"].append(uid)
        changed = True
    if uname and uname not in data.get("allowed_usernames", []):
        data["allowed_usernames"].append(uname)
        changed = True
    key = uname if uname else str(uid)
    if key not in data.get("details", {}):
        data["details"][key] = {
            "user_id": uid,
            "username": user.username or "",
            "name": user.full_name or f"User {uid}",
            "added_at": time.time(),
            "added_by": f"group_{chat_id}",
            "role": "user"
        }
        changed = True
    if changed:
        _save_access_data()


def allow_user(
    identifier: str,
    added_by: str = "",
    target_user: Optional[User] = None
) -> Tuple[bool, str]:
    """Grant bot access to a user by username or numeric Telegram user ID (for PM and groups)."""
    data = _load_access_data()
    raw_id = (identifier or "").strip()
    clean_id = (
        raw_id.replace("https://t.me/", "")
        .replace("http://t.me/", "")
        .replace("t.me/", "")
        .lstrip("@")
        .strip()
    )

    # Only use target_user if no explicit identifier was typed (e.g. pure /allow as reply)
    if not clean_id and target_user:
        uid = target_user.id
        uname = (target_user.username or "").strip().lower()
        disp_name = target_user.full_name or f"User {uid}"

        if uid not in data["allowed_user_ids"]:
            data["allowed_user_ids"].append(uid)
        if uname and uname not in data["allowed_usernames"]:
            data["allowed_usernames"].append(uname)

        key = uname if uname else str(uid)
        data["details"][key] = {
            "user_id": uid,
            "username": target_user.username or "",
            "name": disp_name,
            "added_at": time.time(),
            "added_by": added_by or "admin",
            "role": "user"
        }
        _save_access_data()
        u_label = f"@{target_user.username}" if target_user.username else disp_name
        return True, (
            f"✅ Доступ успешно выдан для <b>{u_label}</b> (ID: <code>{uid}</code>)!\n\n"
            f"✨ Пользователь теперь может пользоваться ботом как в группах, так и <b>вне группы (в личных сообщениях с ботом)</b>."
        )

    if not clean_id:
        return False, "⚠️ Укажите @username или числовой ID пользователя. Например: <code>/allow @GermanUstinf</code>"

    # If it's a numeric ID
    if clean_id.lstrip("-").isdigit():
        uid = int(clean_id)
        if uid not in data["allowed_user_ids"]:
            data["allowed_user_ids"].append(uid)
        data["details"][str(uid)] = {
            "user_id": uid,
            "username": "",
            "name": f"User {uid}",
            "added_at": time.time(),
            "added_by": added_by or "admin",
            "role": "user"
        }
        _save_access_data()
        return True, (
            f"✅ Доступ успешно выдан для ID: <code>{uid}</code>!\n\n"
            f"✨ Пользователь теперь может пользоваться ботом как в группах, так и <b>вне группы (в личных сообщениях с ботом)</b>."
        )

    # It's a username
    clean_uname = clean_id.lower()
    if not clean_uname:
        return False, "⚠️ Некорректный username."

    if clean_uname not in data["allowed_usernames"]:
        data["allowed_usernames"].append(clean_uname)

    data["details"][clean_uname] = {
        "user_id": None,
        "username": clean_id,
        "name": f"@{clean_id}",
        "added_at": time.time(),
        "added_by": added_by or "admin",
        "role": "user"
    }
    _save_access_data()
    return True, (
        f"✅ Доступ успешно выдан для <b>@{clean_id}</b>!\n\n"
        f"✨ Пользователь теперь может пользоваться ботом как в группах, так и <b>вне группы (в личных сообщениях с ботом)</b>."
    )


def revoke_user(
    identifier: str,
    target_user: Optional[User] = None
) -> Tuple[bool, str]:
    """Revoke bot access from a user."""
    data = _load_access_data()
    raw_id = (identifier or "").strip()
    clean_id = (
        raw_id.replace("https://t.me/", "")
        .replace("http://t.me/", "")
        .replace("t.me/", "")
        .lstrip("@")
        .strip()
    )

    # Only use target_user if no explicit identifier was typed (e.g. pure /revoke as reply)
    if not clean_id and target_user:
        uid = target_user.id
        uname = (target_user.username or "").strip().lower()

        if uname in DEFAULT_ADMIN_USERNAMES:
            return False, "⚠️ Нельзя отозвать доступ у создателя @GermanUstinf!"

        changed = False
        if uid in data["allowed_user_ids"]:
            data["allowed_user_ids"].remove(uid)
            changed = True
        if uname and uname in data["allowed_usernames"]:
            data["allowed_usernames"].remove(uname)
            changed = True

        data["details"].pop(uname, None)
        data["details"].pop(str(uid), None)

        if changed:
            _save_access_data()
        u_label = f"@{target_user.username}" if target_user.username else target_user.full_name
        return True, f"🚫 Доступ для <b>{u_label}</b> закрыт."

    if not clean_id:
        return False, "⚠️ Укажите @username или ID пользователя. Например: <code>/revoke @username</code>"

    # If numeric ID
    if clean_id.lstrip("-").isdigit():
        uid = int(clean_id)
        if uid in [u.get("user_id") for u in data["details"].values() if u.get("role") in ("admin", "superadmin")]:
            return False, "⚠️ Нельзя отозвать доступ у администратора!"

        changed = False
        if uid in data["allowed_user_ids"]:
            data["allowed_user_ids"].remove(uid)
            changed = True

        entry = data["details"].pop(str(uid), None)
        if entry and entry.get("username"):
            bound_uname = entry["username"].lower()
            if bound_uname in data["allowed_usernames"]:
                data["allowed_usernames"].remove(bound_uname)
                data["details"].pop(bound_uname, None)
                changed = True

        # Also search details by user_id
        for key, val in list(data["details"].items()):
            if val.get("user_id") == uid:
                data["details"].pop(key, None)
                if val.get("username") and val["username"].lower() in data["allowed_usernames"]:
                    data["allowed_usernames"].remove(val["username"].lower())
                changed = True

        if changed:
            _save_access_data()
            return True, f"🚫 Доступ для ID: <code>{uid}</code> закрыт."
        return False, f"⚠️ Пользователь с ID <code>{uid}</code> не найден в списке доступа."

    # Username
    clean_uname = clean_id.lstrip("@").strip().lower()
    if clean_uname in DEFAULT_ADMIN_USERNAMES:
        return False, "⚠️ Нельзя отозвать доступ у создателя @GermanUstinf!"

    changed = False
    if clean_uname in data["allowed_usernames"]:
        data["allowed_usernames"].remove(clean_uname)
        changed = True

    entry = data["details"].pop(clean_uname, None)
    if entry and entry.get("user_id"):
        bound_uid = entry["user_id"]
        if bound_uid in data["allowed_user_ids"]:
            data["allowed_user_ids"].remove(bound_uid)
            changed = True
        data["details"].pop(str(bound_uid), None)

    # Search details by username match
    for key, val in list(data["details"].items()):
        if (val.get("username") or "").lower() == clean_uname:
            data["details"].pop(key, None)
            if val.get("user_id") and val["user_id"] in data["allowed_user_ids"]:
                data["allowed_user_ids"].remove(val["user_id"])
            changed = True

    if changed:
        _save_access_data()
        return True, f"🚫 Доступ для <b>@{clean_id.lstrip('@')}</b> закрыт."

    return False, f"⚠️ Пользователь <b>@{clean_id.lstrip('@')}</b> не найден в списке доступа."


def revoke_all_access(include_groups: bool = True) -> Tuple[int, str]:
    """Revoke bot access (whitelist, DM list, and optionally all groups) from ALL non-admin users."""
    data = _load_access_data()
    admins = data.get("admins", {})
    adm_unames = list(dict.fromkeys(
        [u.strip().lower() for u in admins.get("usernames", []) if str(u).strip()]
        + list(DEFAULT_ADMIN_USERNAMES)
    ))
    adm_ids = list(dict.fromkeys(
        [int(x) for x in admins.get("user_ids", []) if str(x).lstrip("-").isdigit()]
        + [int(x) for x in getattr(config, "ADMIN_TELEGRAM_IDS", [])]
    ))

    prev_users = max(
        len([u for u in data.get("allowed_usernames", []) if str(u).strip().lower() not in adm_unames]),
        len([uid for uid in data.get("allowed_user_ids", []) if str(uid).lstrip("-").isdigit() and int(uid) not in adm_ids]),
    )
    prev_groups = len(data.get("allowed_groups", {})) if isinstance(data.get("allowed_groups"), dict) else 0

    data["admins"] = {"usernames": adm_unames, "user_ids": adm_ids}
    data["allowed_usernames"] = list(adm_unames)
    data["allowed_user_ids"] = list(adm_ids)
    data["dm_usernames"] = []
    data["dm_user_ids"] = []
    if include_groups:
        data["allowed_groups"] = {}

    new_details: Dict[str, Any] = {}
    for k, v in (data.get("details") or {}).items():
        if not isinstance(v, dict):
            continue
        u_low = str(v.get("username") or "").strip().lower()
        uid = v.get("user_id")
        if k.lower() in adm_unames or u_low in adm_unames or (uid is not None and int(uid) in adm_ids):
            new_details[k] = v
    if "germanustinf" not in new_details:
        new_details["germanustinf"] = {
            "username": "GermanUstinf",
            "added_at": time.time(),
            "added_by": "system",
            "role": "superadmin",
        }
    data["details"] = new_details
    _save_access_data()

    grp_note = f"\nЗакрыто групп: <b>{prev_groups}</b>" if include_groups else ""
    return prev_users, (
        f"🚫 <b>Доступ полностью отозван у всех пользователей!</b>\n"
        f"Удалено пользователей: <b>{prev_users}</b>{grp_note}\n"
        f"Список ЛС очищен.\n\n"
        f"<i>Доступ остался только у администраторов.</i>"
    )


def get_allowed_users_list() -> List[Dict[str, Any]]:
    """Return list of allowed users with details."""
    data = _load_access_data()
    result = []
    seen = set()

    # Priority to details
    for key, info in data.get("details", {}).items():
        uname = info.get("username")
        uid = info.get("user_id")
        ident = f"@{uname.lower()}" if uname else str(uid)
        seen.add(ident)
        result.append(info)

    # Any remaining usernames
    for uname in data.get("allowed_usernames", []):
        ident = f"@{uname.lower()}"
        if ident not in seen:
            seen.add(ident)
            result.append({
                "username": uname,
                "user_id": None,
                "name": f"@{uname}",
                "role": "admin" if uname.lower() in DEFAULT_ADMIN_USERNAMES else "user",
                "added_by": "system"
            })

    # Any remaining user IDs
    for uid in data.get("allowed_user_ids", []):
        ident = str(uid)
        if ident not in seen:
            seen.add(ident)
            result.append({
                "username": "",
                "user_id": uid,
                "name": f"ID: {uid}",
                "role": "user",
                "added_by": "system"
            })

    return result


def authenticate_admin(user: User, password: str) -> bool:
    """Authenticate an admin using the secret admin password."""
    admin_pwd = (
        getattr(config, "ADMIN_PASSWORD", "")
        or os.getenv("ADMIN_PASSWORD", "")
        or os.getenv("TOKEN4", "")
        or getattr(config, "API_PASSWORD", "")
    ).strip()

    if not admin_pwd or not password:
        return False

    if hmac.compare_digest(password.strip(), admin_pwd):
        data = _load_access_data()
        uid = user.id
        uname = (user.username or "").strip().lower()

        if uid not in data["admins"]["user_ids"]:
            data["admins"]["user_ids"].append(uid)
        if uid not in data["allowed_user_ids"]:
            data["allowed_user_ids"].append(uid)

        if uname:
            if uname not in data["admins"]["usernames"]:
                data["admins"]["usernames"].append(uname)
            if uname not in data["allowed_usernames"]:
                data["allowed_usernames"].append(uname)

        _save_access_data()
        return True

    return False


class AccessControlMiddleware(BaseMiddleware):
    """
    Aiogram middleware that enforces whitelist access control.
    Blocks unauthorized users in both PM and groups from triggering commands,
    prompts, references, and callback buttons.
    Supports /allow all for whole group chats.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any]
    ) -> Any:
        # Handle CallbackQuery
        if isinstance(event, CallbackQuery):
            user = event.from_user
            chat = event.message.chat if event.message and event.message.chat else None
            chat_id = chat.id if chat else None
            chat_type = chat.type if chat else None
            cb_data = event.data or ""

            # Strict silent DM (ЛС) check for private chats: unauthorized users get ZERO response
            if chat_type == ChatType.PRIVATE:
                if user and is_dm_allowed(user):
                    return await handler(event, data)
                return None

            # Always let request and approval buttons through in non-private chats / for admins
            if cb_data.startswith("req_access:") or cb_data.startswith("allow_user_btn:") or cb_data.startswith("deny_user_btn:"):
                return await handler(event, data)

            # Group chats: allowed individually OR whole group has /allow all
            if (user and is_user_allowed(user)) or (chat_id and is_group_allowed(chat_id)):
                if user and chat_id and is_group_allowed(chat_id):
                    auto_allow_group_member(user, chat_id)
                return await handler(event, data)

            await event.answer(
                "⛔ У вас нет доступа к боту! Доступ выдается администратором @GermanUstinf.",
                show_alert=True
            )
            return None

        # Handle Message
        if isinstance(event, Message):
            user = event.from_user
            if not user:
                return await handler(event, data)

            text = (event.text or event.caption or "").strip()

            # Let /admin through for admins, or when a password argument is provided (/admin <password>)
            if text.startswith("/admin") and (is_admin(user) or len(text.split(maxsplit=1)) > 1):
                return await handler(event, data)

            # Check if current group chat has /allow all active
            chat_id = event.chat.id
            if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
                if is_group_allowed(chat_id):
                    auto_allow_group_member(user, chat_id)
                    return await handler(event, data)
                if is_user_allowed(user):
                    return await handler(event, data)

            # Strict silent DM (ЛС) enforcement: ONLY admins or /addls users; everyone else gets ZERO response
            if event.chat.type == ChatType.PRIVATE:
                if is_dm_allowed(user):
                    return await handler(event, data)
                return None

            if event.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
                # In groups, only answer if the unauthorized user explicitly addressed the bot
                is_command = text.startswith("/")
                is_reply_to_bot = False
                reply_msg = getattr(event, "reply_to_message", None)
                if reply_msg and getattr(reply_msg, "from_user", None):
                    is_reply_to_bot = bool(reply_msg.from_user.is_bot)

                bot_username = ""
                try:
                    bot_info = await event.bot.get_me()
                    bot_username = (bot_info.username or "").lower()
                except Exception:
                    pass

                is_mention = (f"@{bot_username}" in text.lower()) if bot_username else False

                if is_command or is_reply_to_bot or is_mention:
                    user_tag = user.mention_html(user.full_name)
                    await event.reply(
                        f"⛔ {user_tag}, у вас нет доступа к боту <b>Poco AI</b>!\n"
                        f"Доступ выдается администратором: @GermanUstinf",
                        parse_mode="HTML"
                    )
                return None

        return await handler(event, data)
