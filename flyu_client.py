import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import ssl
import subprocess
import tempfile
import time
import urllib.parse
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiohttp

try:
    import certifi
except Exception:
    certifi = None  # type: ignore

logger = logging.getLogger(__name__)

DEFAULT_SUPABASE_URL = "https://auth-flyu.tools518.cn"
DEFAULT_SUPABASE_ANON_KEY = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJyb2xlIjoiYW5vbiIsImlzcyI6InN1cGFiYXNlIiwiaWF0IjoxNzcwMjIwODAwLCJleHAiOjE5Mjc5ODcyMDB9."
    "hnvNFSHXIm-HHihx-hVaJuKq-FQPmPtla5CPtIWNjJg"
)


def _make_ssl_context() -> Any:
    if certifi is not None:
        try:
            return ssl.create_default_context(cafile=certifi.where())
        except Exception:
            pass
    return False


def _detect_image_mime(data: bytes) -> Tuple[str, str]:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return "image/jpeg", "jpg"


def _probe_media_sync(data: bytes, ext: str = "mp4") -> Dict[str, Any]:
    info: Dict[str, Any] = {}
    if not data:
        return info
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, f"probe.{ext}")
        with open(p, "wb") as f:
            f.write(data)
        try:
            out = subprocess.check_output(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration:stream=width,height,codec_type",
                    "-of", "json", p,
                ],
                stderr=subprocess.DEVNULL,
                timeout=15,
            ).decode("utf-8", errors="ignore")
            j = json.loads(out)
            dur_s = (j.get("format") or {}).get("duration")
            if dur_s is not None:
                info["duration"] = float(dur_s)
            for st in (j.get("streams") or []):
                if st.get("codec_type") == "video" and st.get("width") and st.get("height"):
                    info["width"] = int(st["width"])
                    info["height"] = int(st["height"])
                    break
        except Exception:
            pass
    return info


def _prepare_video_ref_sync(
    data: bytes,
    min_side: int = 480,
    max_side: int = 1280,
    max_duration: float = 15.0,
) -> Tuple[bytes, Dict[str, Any]]:
    """Normalize reference video (MP4 H.264/AAC, 2..max_duration s)."""
    if not data:
        return data, {}
    meta = _probe_media_sync(data, "mp4")
    w = int(meta.get("width") or 0)
    h = int(meta.get("height") or 0)
    dur = float(meta.get("duration") or 0.0)

    needs_scale = False
    target_w, target_h = w, h
    if w > 0 and h > 0:
        if min(w, h) < min_side:
            scale = min_side / float(min(w, h))
            target_w = int(round(w * scale))
            target_h = int(round(h * scale))
            needs_scale = True
        if max(target_w, target_h) > max_side:
            scale = max_side / float(max(target_w, target_h))
            target_w = int(round(target_w * scale))
            target_h = int(round(target_h * scale))
            needs_scale = True
        target_w = max(2, (target_w // 2) * 2)
        target_h = max(2, (target_h // 2) * 2)

    needs_trim = dur > max_duration + 0.05
    if not needs_scale and not needs_trim and w > 0 and h > 0:
        return data, meta

    with tempfile.TemporaryDirectory() as td:
        in_p = os.path.join(td, "in.mp4")
        out_p = os.path.join(td, "out.mp4")
        with open(in_p, "wb") as f:
            f.write(data)
        cmd = ["ffmpeg", "-y", "-i", in_p]
        if needs_trim:
            cmd += ["-t", f"{max_duration:.2f}"]
        if needs_scale and target_w > 0 and target_h > 0:
            cmd += ["-vf", f"scale={target_w}:{target_h}:flags=lanczos"]
        cmd += [
            "-c:v", "libx264", "-preset", "fast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            out_p,
        ]
        try:
            subprocess.run(
                cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90
            )
            if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                out_bytes = open(out_p, "rb").read()
                out_meta = _probe_media_sync(out_bytes, "mp4")
                return out_bytes, (out_meta or meta)
        except Exception as e:
            logger.warning(f"[studio] video ref normalization failed: {e}")
    return data, meta


def _prepare_audio_ref_sync(data: bytes, max_duration: float = 30.0) -> Tuple[bytes, float]:
    """Convert audio bytes to clean MP3 within max_duration."""
    if not data:
        return data, 0.0
    with tempfile.TemporaryDirectory() as td:
        in_p = os.path.join(td, "in_audio")
        out_p = os.path.join(td, "out.mp3")
        with open(in_p, "wb") as f:
            f.write(data)
        cmd = ["ffmpeg", "-y", "-i", in_p]
        if max_duration > 0:
            cmd += ["-t", f"{max_duration:.2f}"]
        cmd += ["-vn", "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", out_p]
        try:
            subprocess.run(
                cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60
            )
            if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                out_bytes = open(out_p, "rb").read()
                meta = _probe_media_sync(out_bytes, "mp3")
                return out_bytes, max(2.0, float(meta.get("duration") or 5.0))
        except Exception as e:
            logger.warning(f"[studio] audio ref conversion failed: {e}")
    meta = _probe_media_sync(data, "mp3")
    return data, max(2.0, float(meta.get("duration") or 5.0))


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if any(k in low for k in ("authentication required", "not authenticated", "jwt expired", "invalid refresh token", "session expired")):
        return "Сессия на сервере истекла. Администратору нужно обновить токен (/settoken)."
    if any(k in low for k in ("unauthorized", "401", "authentication failed", "token is unusable", "not active")):
        return "Этот канал на сервере временно недоступен. Попробуйте выбрать другую модель."
    if any(k in low for k in ("insufficient", "not enough credit", "balance", "credit")):
        return "На аккаунте сервера недостаточно кредитов. Сообщите администратору."
    if any(k in low for k in ("nsfw", "moderation", "safety", "policy", "sensitive", "prohibited", "blocked", "violation")):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    if "access_denied" in low or "ip" in low and "403" in low:
        return "Этот канал временно ограничен на сервере. Выберите Seedance 2.5 или Seedance 2.0."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(flyu(?:\.ai)?|tools518(?:\.cn)?|test-flyu|auth-flyu|cdn-test\.flyu\.ai|\[kie\]|kie|doubao|byteplus|腾讯VOD|supabase)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


def _parse_supabase_cookie(raw_cookie: str) -> Dict[str, Any]:
    """Decode Supabase SSR base64-... cookie (single or chunked .0/.1) into session dict."""
    s = (raw_cookie or "").strip().strip("'\"")
    if not s:
        return {}
    # Combine chunked sb-auth-flyu-auth-token.0 / .1 if present
    parts = [p.strip() for p in s.split(";") if "=" in p]
    chunks: Dict[int, str] = {}
    single_val = ""
    for p in parts:
        k, v = p.split("=", 1)
        k = k.strip()
        v = v.strip()
        m = re.search(r"auth-token\.(\d+)$", k)
        if m:
            chunks[int(m.group(1))] = v
        elif "auth-token" in k:
            single_val = v
    val = "".join(chunks[i] for i in sorted(chunks)) if chunks else (single_val or s)
    if val.startswith("base64-"):
        b64 = val[7:]
        pad = "=" * ((4 - len(b64) % 4) % 4)
        try:
            return json.loads(base64.urlsafe_b64decode(b64 + pad).decode("utf-8"))
        except Exception:
            try:
                return json.loads(base64.b64decode(b64 + pad).decode("utf-8"))
            except Exception:
                return {}
    try:
        return json.loads(val)
    except Exception:
        return {}


def _encode_supabase_cookie(session_obj: Dict[str, Any], cookie_name: str = "sb-auth-flyu-auth-token") -> str:
    """Encode session dict back into @supabase/ssr base64url cookie string (chunked if > 3180 chars)."""
    raw = json.dumps(session_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = "base64-" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    if len(b64) <= 3180:
        return f"{cookie_name}={b64}"
    chunk_size = 3180
    parts = [f"{cookie_name}.{i}={b64[i * chunk_size:(i + 1) * chunk_size]}" for i in range((len(b64) + chunk_size - 1) // chunk_size)]
    return "; ".join(parts)


SESSION_CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".flyu_session.json")


class FlyUClient:
    """Async multi-model client with 24/7 automatic Supabase JWT refresh, GitHub Secrets sync, R2 presigned uploads, and polling."""

    def __init__(
        self,
        cookie: Optional[str] = None,
        base_url: Optional[str] = None,
        cdn_url: Optional[str] = None,
        supabase_url: Optional[str] = None,
        supabase_anon_key: Optional[str] = None,
    ):
        self.base_url = (base_url or os.getenv("FLYU_BASE_URL") or "https://test-flyu.tools518.cn").rstrip("/")
        self.cdn_url = (cdn_url or os.getenv("FLYU_CDN_URL") or "https://cdn-test.flyu.ai").rstrip("/")
        self.supabase_url = (supabase_url or os.getenv("FLYU_SUPABASE_URL") or DEFAULT_SUPABASE_URL).rstrip("/")
        self.supabase_anon_key = (supabase_anon_key or os.getenv("FLYU_SUPABASE_ANON_KEY") or DEFAULT_SUPABASE_ANON_KEY).strip()
        self._cookie_header: str = ""
        self._session_obj: Dict[str, Any] = {}
        self._expires_at: float = 0.0
        self._refresh_token: str = ""
        self._auth_lock = asyncio.Lock()
        self._session: Optional[aiohttp.ClientSession] = None
        self._upload_session: Optional[aiohttp.ClientSession] = None
        self._upload_cache: Dict[str, Tuple[str, str]] = {}
        self._task_meta: Dict[str, Dict[str, Any]] = {}

        raw_init = (cookie or os.getenv("FLYU_COOKIE") or "").strip().strip("'\"")
        cached_cookie = self._load_cached_cookie()
        chosen = raw_init
        if cached_cookie:
            p_env = _parse_supabase_cookie(raw_init) if raw_init else {}
            p_cache = _parse_supabase_cookie(cached_cookie)
            if float(p_cache.get("expires_at") or 0) > float(p_env.get("expires_at") or 0):
                chosen = cached_cookie
        if chosen:
            self.update_token(chosen, persist=False)

    def _load_cached_cookie(self) -> str:
        try:
            if os.path.exists(SESSION_CACHE_FILE):
                with open(SESSION_CACHE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("cookie"):
                    return str(data["cookie"]).strip()
        except Exception:
            pass
        return ""

    def _persist_session(self) -> None:
        """Save rotated Supabase cookie locally and sync to GitHub Actions Secrets so 24/7 restarts never reuse an old RT."""
        if not self._cookie_header:
            return
        try:
            with open(SESSION_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "cookie": self._cookie_header,
                        "expires_at": self._expires_at,
                        "updated_at": int(time.time()),
                    },
                    f,
                    indent=2,
                )
        except Exception:
            pass
        self._sync_cookie_to_github_async(self._cookie_header)

    def _sync_cookie_to_github_async(self, cookie_val: str) -> None:
        gh_pat = (os.getenv("GH_PAT") or "").strip()
        if not gh_pat or not cookie_val:
            return
        repos: List[str] = []
        primary = (os.getenv("GITHUB_REPOSITORY") or "german792/pocofon-bot2").strip()
        for r in (primary, "german792/pocofon-bot2", "german792/pocofon-bot"):
            if r and r not in repos:
                repos.append(r)

        import threading

        def _worker() -> None:
            try:
                import urllib.request
                from nacl import encoding as nacl_encoding, public as nacl_public

                headers = {
                    "Authorization": f"Bearer {gh_pat}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "poco-bot-session-sync",
                }
                for gh_repo in repos:
                    try:
                        pk_req = urllib.request.Request(
                            f"https://api.github.com/repos/{gh_repo}/actions/secrets/public-key",
                            headers=headers,
                        )
                        with urllib.request.urlopen(pk_req, timeout=10) as r:
                            pk = json.loads(r.read().decode("utf-8"))
                        pub_key = nacl_public.PublicKey(pk["key"].encode("utf-8"), nacl_encoding.Base64Encoder())
                        sealed = nacl_public.SealedBox(pub_key).encrypt(cookie_val.encode("utf-8"))
                        payload = json.dumps({
                            "encrypted_value": base64.b64encode(sealed).decode("utf-8"),
                            "key_id": pk["key_id"],
                        }).encode("utf-8")
                        put_req = urllib.request.Request(
                            f"https://api.github.com/repos/{gh_repo}/actions/secrets/FLYU_COOKIE",
                            data=payload,
                            method="PUT",
                            headers={**headers, "Content-Type": "application/json"},
                        )
                        with urllib.request.urlopen(put_req, timeout=10):
                            pass
                        logger.info(f"[studio] synced rotated session cookie to GitHub Secrets ({gh_repo}).")
                    except Exception as repo_err:
                        logger.debug(f"[studio] GitHub Secrets sync skipped for {gh_repo}: {repo_err}")
            except Exception as e:
                logger.warning(f"[studio] GitHub Secrets sync failed: {e}")

        threading.Thread(target=_worker, daemon=True).start()

    def update_token(self, raw_cookie: str, persist: bool = True) -> None:
        s = (raw_cookie or "").strip().strip("'\"")
        if not s:
            return
        parsed = _parse_supabase_cookie(s)
        if parsed and parsed.get("access_token"):
            self._session_obj = parsed
            self._expires_at = float(parsed.get("expires_at") or (time.time() + 3000))
            self._refresh_token = str(parsed.get("refresh_token") or "")
            self._cookie_header = _encode_supabase_cookie(parsed)
        else:
            self._cookie_header = s
        self._upload_cache.clear()
        if persist:
            self._persist_session()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit=32, ssl=_make_ssl_context())
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
            )
        return self._session

    async def _get_upload_session(self) -> aiohttp.ClientSession:
        if self._upload_session is None or self._upload_session.closed:
            connector = aiohttp.TCPConnector(limit=24, ssl=_make_ssl_context())
            self._upload_session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
            )
        return self._upload_session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
        if self._upload_session and not self._upload_session.closed:
            await self._upload_session.close()
            self._upload_session = None

    async def _ensure_fresh_session(self, force: bool = False) -> None:
        if not self._refresh_token:
            return
        # Refresh 5 minutes before expiry (or when forced on HTTP 401)
        if not force and self._expires_at and time.time() < (self._expires_at - 300):
            return
        async with self._auth_lock:
            if not force and self._expires_at and time.time() < (self._expires_at - 300):
                return
            if not self._refresh_token:
                return
            sess = await self._get_session()
            try:
                async with sess.post(
                    f"{self.supabase_url}/auth/v1/token?grant_type=refresh_token",
                    json={"refresh_token": self._refresh_token},
                    headers={
                        "apikey": self.supabase_anon_key,
                        "Authorization": f"Bearer {self.supabase_anon_key}",
                        "Content-Type": "application/json",
                        "User-Agent": "Mozilla/5.0",
                    },
                    timeout=aiohttp.ClientTimeout(total=25),
                ) as resp:
                    if resp.status == 200:
                        new_sess = await resp.json()
                        if isinstance(new_sess, dict) and new_sess.get("access_token"):
                            self._session_obj = new_sess
                            self._refresh_token = str(new_sess.get("refresh_token") or self._refresh_token)
                            self._expires_at = float(new_sess.get("expires_at") or (time.time() + int(new_sess.get("expires_in") or 3600)))
                            self._cookie_header = _encode_supabase_cookie(new_sess)
                            self._persist_session()
                            logger.info("[studio] auto-refreshed Supabase session token and synced to secrets.")
                            return
                    logger.warning(f"[studio] Supabase refresh returned HTTP {resp.status}")
            except Exception as e:
                logger.warning(f"[studio] Supabase refresh error: {e}")

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdr = {
            "Cookie": self._cookie_header,
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        }
        if extra:
            hdr.update(extra)
        return hdr

    async def _api_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 60,
    ) -> Dict[str, Any]:
        if not self._cookie_header:
            raise RuntimeError("Сессия на сервере генерации не настроена.")
        await self._ensure_fresh_session()
        sess = await self._get_session()
        last_status = 0
        for attempt in range(1, 5):
            headers = self._headers()
            kwargs: Dict[str, Any] = {
                "headers": headers,
                "timeout": aiohttp.ClientTimeout(total=timeout_sec),
            }
            if payload is not None:
                kwargs["json"] = payload
                headers["Content-Type"] = "application/json"
            try:
                async with sess.request(method, f"{self.base_url}{path}", **kwargs) as resp:
                    last_status = resp.status
                    txt = await resp.text()
                    if resp.status == 401 and attempt == 1 and self._refresh_token:
                        await self._ensure_fresh_session(force=True)
                        continue
                    if resp.status in (429, 500, 502, 503, 504) and attempt < 4:
                        logger.warning(f"[studio] {method} {path} HTTP {resp.status} (attempt {attempt}/4), retrying...")
                        await asyncio.sleep(2 * attempt)
                        continue
                    try:
                        data = json.loads(txt) if txt.strip() else {}
                    except Exception:
                        if attempt < 4:
                            await asyncio.sleep(2 * attempt)
                            continue
                        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {resp.status}).")
                    if resp.status >= 400 or (isinstance(data, dict) and int(data.get("status") or 200) >= 400):
                        msg = (data.get("message") or data.get("error") or f"HTTP {resp.status}") if isinstance(data, dict) else str(data)
                        low_msg = str(msg).lower()
                        if any(k in low_msg for k in ("unauthorized", "authentication required", "not authenticated", "jwt expired")) and attempt == 1 and self._refresh_token:
                            await self._ensure_fresh_session(force=True)
                            continue
                        raise RuntimeError(_sanitize_error(str(msg)))
                    return data if isinstance(data, dict) else {"data": data}
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[studio] {method} {path} network error (attempt {attempt}/4): {net_err}")
                if attempt < 4:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}).")

    async def upload_media(
        self,
        data: bytes,
        filename: str,
        content_type: str,
        media_type: str,
    ) -> Tuple[str, str]:
        """Presigned PUT -> register via /api/user-uploads -> return (cdn_url, upload_id)."""
        cache_key = f"{media_type}:{hashlib.sha256(data).hexdigest()}"
        cached = self._upload_cache.get(cache_key)
        if cached:
            return cached

        pu = await self._api_json(
            "POST",
            "/api/presigned-url",
            {"originalFileName": filename, "contentType": content_type, "category": "tmp"},
            timeout_sec=35,
        )
        d = pu.get("data") or {}
        put_url = str(d.get("url") or "")
        file_name = str(d.get("fileName") or "").lstrip("/")
        if not put_url or not file_name:
            raise RuntimeError("Сервер не выдал ссылку для загрузки файла.")
        cdn_url = f"{self.cdn_url}/{file_name}"

        up_sess = await self._get_upload_session()
        async with up_sess.put(
            put_url,
            data=data,
            headers={"Content-Type": content_type},
            timeout=aiohttp.ClientTimeout(total=150),
        ) as pr:
            if pr.status not in (200, 201, 204):
                raise RuntimeError(f"Ошибка загрузки файла-референса (HTTP {pr.status}).")

        reg = await self._api_json(
            "POST",
            "/api/user-uploads",
            {"url": cdn_url, "media_type": media_type, "title": filename, "metadata": {"task_input": True}},
            timeout_sec=35,
        )
        reg_d = reg.get("data") or {}
        upload_id = str(reg_d.get("id") or "")
        final_url = str(reg_d.get("url") or cdn_url)
        if len(self._upload_cache) >= 250:
            self._upload_cache.pop(next(iter(self._upload_cache)))
        self._upload_cache[cache_key] = (final_url, upload_id)
        return final_url, upload_id

    async def upload_images_parallel(
        self,
        images: List[bytes],
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
        max_concurrency: int = 8,
    ) -> List[Tuple[str, str]]:
        total = len(images)
        if total == 0:
            return []
        if status_cb:
            await status_cb(f"Загружаю фото-референсы (0/{total})..." if total > 1 else "Загружаю фото-референс...")
        sem = asyncio.Semaphore(max(1, min(max_concurrency, total)))
        done = 0
        last_ts = time.monotonic()

        async def _one(idx: int, img_b: bytes) -> Tuple[str, str]:
            nonlocal done, last_ts
            mime, ext = _detect_image_mime(img_b)
            async with sem:
                res = await self.upload_media(img_b, f"ref_{idx + 1}.{ext}", mime, "image")
            done += 1
            if status_cb and total > 1:
                now = time.monotonic()
                if done == total or (now - last_ts) >= 0.9:
                    last_ts = now
                    try:
                        await status_cb(f"Загружаю фото-референсы ({done}/{total})...")
                    except Exception:
                        pass
            return res

        return list(await asyncio.gather(*(_one(i, b) for i, b in enumerate(images))))

    async def create_video_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 5,
        resolution: str = "720p",
        ratio: str = "9:16",
        generate_audio: bool = True,
        ref_images: Optional[List[bytes]] = None,
        ref_video: Optional[bytes] = None,
        audio_bytes: Optional[bytes] = None,
        ref_mode: str = "ref",
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_id = str(model_info.get("api_id") or "seedance2.5")
        prompt_clean = (prompt or "").strip() or "Cinematic smooth motion, high quality"
        raw_imgs = [b for b in (ref_images or []) if b]
        flyu_tool = str(model_info.get("flyu_tool") or "")

        # --- SPECIALIZED TOOL 1: AI AVATAR (Kling Avatar / OmniHuman 1.5) ---
        if flyu_tool == "avatar":
            if not raw_imgs or not audio_bytes:
                raise RuntimeError(f"Для {model_info.get('name', 'AI Avatar')} прикрепите фото персонажа и аудиодорожку.")
            if status_cb:
                await status_cb("Загружаю фото и аудио для аватара...")
            mp3_b, _ = await asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, 60.0)
            (_, img_uid), (_, aud_uid) = await asyncio.gather(
                self.upload_media(raw_imgs[0], "avatar.jpg", _detect_image_mime(raw_imgs[0])[0], "image"),
                self.upload_media(mp3_b, "avatar_audio.mp3", "audio/mpeg", "audio"),
            )
            res_low = "1080p" if str(resolution or "").lower() == "1080p" else "720p"
            body = {
                "model": api_id,
                "image_upload_id": img_uid,
                "audio_upload_id": aud_uid,
                "resolution": res_low,
                "prompt": prompt_clean[:300],
            }
            if status_cb:
                await status_cb(f"Запускаю {model_info.get('name', 'AI Avatar')}...")
            res = await self._api_json("POST", "/api/avatar-tasks", body, timeout_sec=60)
            d = res.get("data") or {}
            tid = str((d[0] if isinstance(d, list) and d else d).get("id") or "").strip()
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи AI Avatar.")
            key = f"vid:{tid}"
            self._task_meta[key] = {"task_type": "GEN_AVATAR"}
            return key

        # --- SPECIALIZED TOOL 2: LIP SYNC ---
        if flyu_tool == "lip_sync":
            if not ref_video or not audio_bytes:
                raise RuntimeError("Для Lip Sync прикрепите исходное видео и аудиодорожку.")
            if status_cb:
                await status_cb("Загружаю видео и аудио для Lip Sync...")
            (nv, _), (mp3_b, adur) = await asyncio.gather(
                asyncio.to_thread(_prepare_video_ref_sync, ref_video, 480, 1280, 60.0),
                asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, 60.0),
            )
            (_, vid_uid), (_, aud_uid) = await asyncio.gather(
                self.upload_media(nv, "lipsync_vid.mp4", "video/mp4", "video"),
                self.upload_media(mp3_b, "lipsync_aud.mp3", "audio/mpeg", "audio"),
            )
            body = {
                "model": "lip-sync",
                "mode": "lite",
                "video_upload_id": vid_uid,
                "audio_upload_id": aud_uid,
                "audio_start_s": 0,
                "audio_end_s": max(2, int(round(adur))),
                "video_volume": 40,
                "audio_volume": 80,
                "resolution": "720p",
            }
            if status_cb:
                await status_cb("Запускаю Lip Sync...")
            res = await self._api_json("POST", "/api/lip-sync-tasks", body, timeout_sec=60)
            d = res.get("data") or {}
            tid = str((d[0] if isinstance(d, list) and d else d).get("id") or "").strip()
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи Lip Sync.")
            key = f"vid:{tid}"
            self._task_meta[key] = {"task_type": "GEN_LIP_SYNC"}
            return key

        # --- SPECIALIZED TOOL 3: MOTION CONTROL (Kling 3.0 / 2.6) ---
        if flyu_tool == "motion_control":
            if not raw_imgs or not ref_video:
                raise RuntimeError(f"Для {model_info.get('name', 'Motion Control')} прикрепите фото персонажа и видео движения.")
            if status_cb:
                await status_cb("Загружаю фото и видео движения...")
            nv, _ = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 480, 1280, 30.0)
            (_, img_uid), (_, vid_uid) = await asyncio.gather(
                self.upload_media(raw_imgs[0], "mc_char.jpg", _detect_image_mime(raw_imgs[0])[0], "image"),
                self.upload_media(nv, "mc_motion.mp4", "video/mp4", "video"),
            )
            res_low = "1080p" if str(resolution or "").lower() == "1080p" else "720p"
            body = {
                "model": api_id,
                "image_upload_id": img_uid,
                "video_upload_id": vid_uid,
                "prompt": prompt_clean[:2500],
                "direction": "video",
                "resolution": res_low,
            }
            if status_cb:
                await status_cb(f"Запускаю {model_info.get('name', 'Motion Control')}...")
            res = await self._api_json("POST", "/api/motion-control-tasks", body, timeout_sec=60)
            d = res.get("data") or {}
            tid = str((d[0] if isinstance(d, list) and d else d).get("id") or "").strip()
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи Motion Control.")
            key = f"vid:{tid}"
            self._task_meta[key] = {"task_type": "GEN_MOTION_CONTROL"}
            return key

        ref_limit = int(model_info.get("ref_limit") or 30)
        supports_vid = bool(model_info.get("video_ref"))
        supports_aud = bool(model_info.get("audio_ref"))
        supports_flf = bool(model_info.get("support_flf", True))
        max_vid_sec = float(model_info.get("max_ref_video_sec") or 15.0)

        has_vid = bool(ref_video and supports_vid)
        has_aud = bool(audio_bytes and supports_aud)

        # Pick gen_type: Reference2Video | StartEnd2Video | Image2Video | Text2Video
        if has_vid or has_aud or (len(raw_imgs) >= 2 and (ref_mode == "ref" or not supports_flf or len(raw_imgs) > 2)):
            gen_type = "Reference2Video"
            use_imgs = raw_imgs[:ref_limit]
        elif len(raw_imgs) == 2 and supports_flf:
            gen_type = "StartEnd2Video"
            use_imgs = raw_imgs[:2]
        elif len(raw_imgs) >= 1:
            gen_type = "Image2Video"
            use_imgs = raw_imgs[:1]
        else:
            gen_type = "Text2Video"
            use_imgs = []

        async def _up_imgs() -> List[Tuple[str, str]]:
            return await self.upload_images_parallel(use_imgs, status_cb=status_cb) if use_imgs else []

        async def _up_vid() -> Optional[Tuple[str, str, Dict[str, Any]]]:
            if not has_vid or not ref_video:
                return None
            if status_cb and not use_imgs:
                await status_cb("Подготавливаю и загружаю видео-референс...")
            nv, vm = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 480, 1280, max_vid_sec)
            u, uid = await self.upload_media(nv, "ref_video.mp4", "video/mp4", "video")
            return u, uid, vm

        async def _up_aud() -> Optional[Tuple[str, str, float]]:
            if not has_aud or not audio_bytes:
                return None
            if status_cb and not use_imgs and not has_vid:
                await status_cb("Подготавливаю и загружаю аудио-референс...")
            mp3_b, ad = await asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, max_vid_sec)
            u, uid = await self.upload_media(mp3_b, "ref_audio.mp3", "audio/mpeg", "audio")
            return u, uid, ad

        img_ups, vid_up, aud_up = await asyncio.gather(_up_imgs(), _up_vid(), _up_aud())

        resources: List[Dict[str, Any]] = []
        for idx, (iurl, iuid) in enumerate(img_ups):
            entry: Dict[str, Any] = {"type": "image", "source": "upload", "upload_id": iuid, "url": iurl}
            if gen_type == "StartEnd2Video":
                entry["option"] = "first_frame" if idx == 0 else "last_frame"
            resources.append(entry)
        if vid_up:
            vurl, vuid, vmeta = vid_up
            resources.append({
                "type": "video",
                "source": "upload",
                "upload_id": vuid,
                "url": vurl,
                "duration": max(2, int(round(float(vmeta.get("duration") or 5.0)))),
                "width": int(vmeta.get("width") or 720),
                "height": int(vmeta.get("height") or 1280),
                "mime_type": "video/mp4",
            })
        if aud_up:
            aurl, auid, adur = aud_up
            resources.append({
                "type": "audio",
                "source": "upload",
                "upload_id": auid,
                "url": aurl,
                "duration": max(2, int(round(adur))),
                "mime_type": "audio/mpeg",
            })

        allowed_durs = sorted(model_info.get("durations") or [5])
        dur_val = min(allowed_durs, key=lambda x: (abs(x - int(duration or allowed_durs[0])), x))
        res_low = str(resolution or model_info.get("default_resolution") or "720p").strip().lower()
        req_ar = str(ratio or model_info.get("default_ratio") or "9:16").strip()

        body: Dict[str, Any] = {
            "model": api_id,
            "gen_type": gen_type,
            "resources": resources,
            "prompt": prompt_clean[:3000],
            "duration_seconds": dur_val,
            "resolution": res_low,
            "generate_audio": bool(generate_audio),
        }
        if not (gen_type == "Image2Video" and model_info.get("omit_i2v_ratio")) and req_ar.lower() not in ("auto", "adaptive", ""):
            body["aspect_ratio"] = req_ar
        if model_info.get("omit_resolution"):
            body.pop("resolution", None)
        if not model_info.get("has_audio"):
            body.pop("generate_audio", None)

        if status_cb:
            await status_cb(f"Запускаю генерацию ({model_info.get('name', 'видео')})...")
        res = await self._api_json("POST", "/api/gen-video-tasks", body, timeout_sec=60)
        d = res.get("data") or {}
        if isinstance(d, list):
            d = d[0] if d else {}
        tid = str(d.get("id") or "").strip()
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        key = f"vid:{tid}"
        self._task_meta[key] = {"task_type": "GEN_VIDEO"}
        return key

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_id = str(model_info.get("api_id") or "GPT Image2.5")
        prompt_clean = (prompt or "").strip() or "High quality detailed image"
        raw_imgs = [b for b in (ref_images or []) if b]
        ref_limit = int(model_info.get("ref_limit") or 0)
        img_urls: List[str] = []
        if raw_imgs and ref_limit > 0:
            ups = await self.upload_images_parallel(raw_imgs[:ref_limit], status_cb=status_cb)
            img_urls = [u for u, _ in ups]

        gen_type = "i2i" if img_urls else "t2i"
        req_ar = str(ratio or "1:1").strip()
        ar_val = "auto" if req_ar.lower() in ("auto", "adaptive", "") else req_ar
        qual = str(resolution or model_info.get("default_resolution") or "1K").strip().upper()
        body: Dict[str, Any] = {
            "gen_type": gen_type,
            "model_name": api_id,
            "aspect_ratio": ar_val,
            "quality": qual,
            "pic_count": 1,
            "images": img_urls,
            "prompt": prompt_clean[:3000],
            "metadata": {},
        }
        if status_cb:
            await status_cb(f"Запускаю генерацию ({model_info.get('name', 'фото')})...")
        res = await self._api_json("POST", "/api/generate-image", body, timeout_sec=60)
        d = res.get("data") or {}
        if isinstance(d, list):
            d = d[0] if d else {}
        tid = str(d.get("id") or "").strip()
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации изображения.")
        return f"img:{tid}"

    async def create_voice_task(
        self,
        model_info: dict,
        prompt: str,
        audio_bytes: Optional[bytes] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_id = str(model_info.get("api_id") or "minimax speech 2.8 turbo")
        prompt_clean = (prompt or "").strip()
        if not prompt_clean:
            raise RuntimeError("Введите текст для озвучки.")

        input_refs: List[Dict[str, Any]] = []
        if audio_bytes:
            if status_cb:
                await status_cb("Загружаю образец голоса...")
            mp3_b, _ = await asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, 30.0)
            aurl, _ = await self.upload_media(mp3_b, "voice_ref.mp3", "audio/mpeg", "audio")
            input_refs.append({"audio_url": aurl, "title": "voice_ref.mp3"})
        else:
            # Use default system preset voice reference
            default_ref_url = str(
                model_info.get("default_voice_ref_url")
                or f"{self.cdn_url}/preset/voice/seed-tts-2.0/de/de_male_sven_uranus_bigtts.mp3"
            )
            input_refs.append({"audio_url": default_ref_url, "title": "studio_voice"})

        body: Dict[str, Any] = {
            "text": prompt_clean[:3000],
            "input_references": input_refs,
            "model_name": api_id,
            "speed": 1,
            "volume": 5,
            "pitch": 0,
        }
        if model_info.get("default_speaker"):
            body["speaker"] = model_info["default_speaker"]

        if status_cb:
            await status_cb(f"Запускаю озвучку ({model_info.get('name', 'Voice')})...")
        res = await self._api_json("POST", "/api/tts/generate", body, timeout_sec=60)
        d = res.get("data") or {}
        if isinstance(d, list):
            d = d[0] if d else {}
        tid = str(d.get("id") or "").strip()
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи озвучки.")
        return f"tts:{tid}"

    async def create_music_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 0,
        instrumental: bool = False,
        lyrics: str = "",
        style: str = "",
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_id = str(model_info.get("api_id") or "suno v6")
        prompt_clean = (prompt or "").strip() or "Upbeat cinematic electronic track"
        body: Dict[str, Any] = {
            "instrumental": bool(instrumental),
            "model": api_id,
            "prompt": prompt_clean[:2000],
            "title": prompt_clean[:60],
            "style": (style or "")[:200],
            "lyrics": (lyrics or "")[:3000],
        }
        if duration and int(duration) >= 10:
            body["advance"] = {"duration": min(360, int(duration))}
        if status_cb:
            await status_cb(f"Запускаю генерацию трека ({model_info.get('name', 'Suno')})...")
        res = await self._api_json("POST", "/api/generate-music", body, timeout_sec=60)
        d = res.get("data") or {}
        items = d.get("items") or []
        item_id = str((items[0] if items and isinstance(items[0], dict) else {}).get("id") or d.get("task_id") or "").strip()
        if not item_id:
            raise RuntimeError("Сервер не вернул ID задачи генерации музыки.")
        return f"mus:{item_id}"

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        tid = str(task_id or "").strip()
        if tid.startswith("img:"):
            iid = tid[4:]
            res = await self._api_json("GET", "/api/ai-images?page=1&page_size=15", timeout_sec=30)
            items = res.get("data") or []
            item = next((x for x in items if isinstance(x, dict) and str(x.get("id")) == iid), None)
            if not item:
                return {"status": "queued", "progress": 10}
            st = str(item.get("task_status") or item.get("status") or item.get("provider_status") or "").strip().lower()
            outs = item.get("output_images") or []
            if st in ("success", "succeeded", "complete", "completed") and outs:
                return {"status": "succeeded", "imageUrl": str(outs[0]), "progress": 100}
            if st in ("failed", "failure", "error", "cancelled", "canceled"):
                return {"status": "failed", "error": _sanitize_error(str(item.get("error_message") or "Ошибка генерации изображения."))}
            return {"status": "processing", "progress": 40}

        if tid.startswith("tts:"):
            aid = tid[4:]
            res = await self._api_json("GET", "/api/tts/tasks?page=1&page_size=15&selected_status=all", timeout_sec=30)
            items = res.get("data") or []
            item = next((x for x in items if isinstance(x, dict) and str(x.get("id")) == aid), None)
            if not item:
                return {"status": "queued", "progress": 10}
            st = str(item.get("task_status") or item.get("status") or item.get("provider_status") or "").strip().lower()
            aurl = str(item.get("audio_url") or "").strip()
            if st in ("success", "succeeded", "complete", "completed") and aurl:
                return {"status": "succeeded", "audioUrl": aurl, "progress": 100}
            if st in ("failed", "failure", "error", "cancelled", "canceled"):
                return {"status": "failed", "error": _sanitize_error(str(item.get("error_message") or "Ошибка синтеза речи."))}
            return {"status": "processing", "progress": 40}

        if tid.startswith("mus:"):
            mid = tid[4:]
            res = await self._api_json("GET", "/api/music-tasks?current=1&page_size=15", timeout_sec=30)
            items = res.get("data") or []
            item = next((x for x in items if isinstance(x, dict) and str(x.get("id")) == mid), None)
            if not item:
                return {"status": "queued", "progress": 10}
            st = str(item.get("suno_music_status") or item.get("task_status") or item.get("status") or "").strip().lower()
            audio_url = str(item.get("audio_url") or "").strip()
            if st in ("success", "succeeded", "complete", "completed") or (audio_url and st not in ("failed", "error")):
                if audio_url:
                    return {"status": "succeeded", "audioUrl": audio_url, "progress": 100}
            if st in ("failed", "failure", "error", "cancelled", "canceled"):
                return {"status": "failed", "error": _sanitize_error(str(item.get("msg") or item.get("error_message") or "Ошибка генерации музыки."))}
            return {"status": "processing", "progress": 40}

        vid = tid[4:] if tid.startswith("vid:") else tid
        ttype = (self._task_meta.get(tid) or {}).get("task_type") or "GEN_VIDEO"
        res = await self._api_json("GET", f"/api/vid-tasks?page=1&page_size=20&task_type={ttype}", timeout_sec=30)
        items = res.get("data") or []
        item = next((x for x in items if isinstance(x, dict) and str(x.get("id")) == vid), None)
        if not item:
            return {"status": "queued", "progress": 5}

        st = str(item.get("task_status") or item.get("status") or item.get("provider_status") or "").strip().lower()
        prog = item.get("progress")
        if st in ("success", "succeeded", "complete", "completed"):
            vurl = str(item.get("video_url") or "").strip()
            if vurl:
                return {"status": "succeeded", "videoUrl": vurl, "progress": 100}
            return {"status": "failed", "error": "Сервер завершил генерацию, но не вернул ссылку на видео."}
        if st in ("failed", "failure", "error", "cancelled", "canceled"):
            return {"status": "failed", "error": _sanitize_error(str(item.get("error_message") or "Ошибка генерации видео."))}
        if st in ("processing", "proccessing", "running", "generating"):
            return {"status": "processing", "progress": int(prog) if isinstance(prog, (int, float)) and prog > 0 else 30}
        return {"status": "queued", "progress": 10}

    def get_full_url(self, url: str) -> str:
        s = str(url or "").strip()
        if s.startswith("http://") or s.startswith("https://") or s.startswith("file://"):
            return s
        return f"{self.cdn_url}/{s.lstrip('/')}"

    async def download_media(self, url: str) -> bytes:
        full_url = self.get_full_url(url)
        sess = await self._get_upload_session()
        last_err = ""
        for attempt in range(1, 5):
            try:
                async with sess.get(
                    full_url,
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=aiohttp.ClientTimeout(total=180),
                ) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if data:
                            return data
                    last_err = f"HTTP {resp.status}"
            except Exception as e:
                last_err = str(e)
            if attempt < 4:
                await asyncio.sleep(2 * attempt)
        raise RuntimeError(_sanitize_error(f"Не удалось скачать файл с сервера ({last_err})."))

    async def download_video(self, url: str) -> bytes:
        return await self.download_media(url)

    async def download_image(self, url: str) -> bytes:
        return await self.download_media(url)

    async def download_audio(self, url: str) -> bytes:
        return await self.download_media(url)
