import asyncio
import hashlib
import json
import logging
import os
import re
import ssl
import subprocess
import tempfile
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiohttp

try:
    import certifi
except Exception:
    certifi = None  # type: ignore

logger = logging.getLogger(__name__)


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
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", "gif"
    return "image/jpeg", "jpg"


def _ensure_mp3_audio_sync(data: bytes) -> Tuple[bytes, str, str]:
    """Ensure audio bytes are MP3 or WAV (convert Telegram OGG/Opus voice notes to MP3)."""
    if not data:
        return data, "audio/mpeg", "mp3"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return data, "audio/wav", "wav"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return data, "audio/mpeg", "mp3"
    with tempfile.TemporaryDirectory() as td:
        in_path = os.path.join(td, "in_audio")
        out_path = os.path.join(td, "out_audio.mp3")
        with open(in_path, "wb") as f:
            f.write(data)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", in_path, "-vn", "-c:a", "libmp3lame", "-b:a", "128k", out_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=45,
            )
            if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                with open(out_path, "rb") as f:
                    return f.read(), "audio/mpeg", "mp3"
        except Exception as e:
            logger.warning(f"[studio] audio ffmpeg conversion failed: {e}")
    return data, "audio/mpeg", "mp3"


def _probe_video_sync(data: bytes) -> Dict[str, Any]:
    """Return {width, height, duration} for video bytes using ffprobe."""
    info: Dict[str, Any] = {}
    if not data:
        return info
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "probe.mp4")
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
    max_side: int = 1920,
    max_duration: float = 15.0,
) -> Tuple[bytes, Dict[str, Any]]:
    """Normalize reference video (MP4 H.264/AAC, min/max resolution, max duration)."""
    if not data:
        return data, {}
    meta = _probe_video_sync(data)
    w = int(meta.get("width") or 0)
    h = int(meta.get("height") or 0)
    dur = float(meta.get("duration") or 0.0)

    needs_scale = False
    target_w, target_h = w, h
    if w > 0 and h > 0:
        short_side = min(w, h)
        long_side = max(w, h)
        if short_side < min_side:
            scale = min_side / float(short_side)
            target_w = int(round(w * scale))
            target_h = int(round(h * scale))
            needs_scale = True
        if max(target_w, target_h) > max_side:
            scale = max_side / float(max(target_w, target_h))
            target_w = int(round(target_w * scale))
            target_h = int(round(target_h * scale))
            needs_scale = True
        # Ensure even dimensions for libx264
        target_w = max(2, (target_w // 2) * 2)
        target_h = max(2, (target_h // 2) * 2)
        if min(target_w, target_h) < min_side:
            if target_w <= target_h:
                target_w = min_side + (min_side % 2)
            else:
                target_h = min_side + (min_side % 2)

    needs_trim = dur > max_duration + 0.2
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
                cmd,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=90,
            )
            if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                with open(out_p, "rb") as f:
                    out_bytes = f.read()
                out_meta = _probe_video_sync(out_bytes)
                return out_bytes, (out_meta or meta)
        except Exception as e:
            logger.warning(f"[studio] video ref ffmpeg normalization failed: {e}")
    return data, meta


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if "not authenticated" in low or "unauthorized" in low or "session_invalidated" in low or "need to be signed in" in low:
        return "Сессия сервера генерации истекла. Попробуйте повторить через пару секунд."
    if "no_credits" in low or "not enough credits" in low or "insufficient" in low or "余额" in s:
        return "На аккаунте сервера закончились кредиты. Сообщите администратору."
    if "concurrent_limit" in low or "too many in-flight" in low:
        return "На сервере сейчас выполняется максимум одновременных генераций. Попробуйте через 30 секунд."
    if "library_refused" in low or "provider_refused" in low or any(
        k in low for k in ("moderation", "safety", "policy", "nsfw", "sensitive", "prohibited", "blocked", "content filter")
    ):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    if "four_k_not_in_plan" in low:
        return "Разрешение 4K недоступно для этой модели на текущем тарифе. Выберите 1080p или 720p."
    if "source_video_resolution" in low:
        return "Видео-референс имеет неподходящее разрешение. Попробуйте другое видео."
    if "source_video_duration" in low:
        return "Длительность видео-референса не подходит для этой модели (нужно 3–15 сек)."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(7art|stage\.7art\.ai|genescape|byteplus|volcano|volces|kieai|kie|fal\.ai|fal|cloudfront|amazonaws|supabase|redpandaai|nereo|beginstudio)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


class SevenArtClient:
    """Async client for multi-model video, image, and music generation with full video-reference support."""

    def __init__(
        self,
        email: Optional[str] = None,
        password: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.base_url = (base_url or os.getenv("SEVENART_BASE_URL") or "https://stage.7art.ai").rstrip("/")
        self.email = (email or os.getenv("SEVENART_EMAIL") or "").strip()
        self.password = (password or os.getenv("SEVENART_PASSWORD") or "").strip()
        self._session: Optional[aiohttp.ClientSession] = None
        self._upload_session: Optional[aiohttp.ClientSession] = None
        self._logged_in: bool = False
        self._login_lock = asyncio.Lock()
        self._task_meta: Dict[str, Dict[str, Any]] = {}
        self._upload_cache: Dict[str, str] = {}

    def update_credentials(self, email: str, password: str) -> None:
        self.email = (email or "").strip()
        self.password = (password or "").strip()
        self._logged_in = False
        self._upload_cache.clear()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit=24, ssl=_make_ssl_context())
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                },
            )
            self._logged_in = False
        return self._session

    async def _get_upload_session(self) -> aiohttp.ClientSession:
        """Persistent keep-alive session (no cookies) for fast parallel S3 uploads and CDN downloads."""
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
        self._logged_in = False

    async def _ensure_login(self, force: bool = False) -> None:
        if self._logged_in and not force:
            return
        async with self._login_lock:
            if self._logged_in and not force:
                return
            if not self.email or not self.password:
                raise RuntimeError("Учётные данные сервера генерации не настроены.")
            sess = await self._get_session()
            last_err = ""
            for attempt in range(1, 6):
                try:
                    async with sess.post(
                        f"{self.base_url}/api/auth/login",
                        json={"email": self.email, "password": self.password},
                        headers={
                            "Accept": "application/json",
                            "Content-Type": "application/json",
                            "Origin": self.base_url,
                            "Referer": f"{self.base_url}/login",
                        },
                        timeout=aiohttp.ClientTimeout(total=25),
                    ) as r:
                        txt = await r.text()
                        if r.status in (429, 500, 502, 503, 504):
                            last_err = f"HTTP {r.status}"
                            logger.warning(f"[studio] login HTTP {r.status} (attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            continue
                        try:
                            data = json.loads(txt)
                        except Exception:
                            last_err = f"non-JSON login (HTTP {r.status})"
                            await asyncio.sleep(2 * attempt)
                            continue
                        if r.status == 200 and isinstance(data, dict) and (data.get("user") or {}).get("id"):
                            self._logged_in = True
                            logger.info("[studio] authenticated successfully")
                            return
                        last_err = str((data or {}).get("error") or f"HTTP {r.status}")
                        if r.status in (400, 401, 403):
                            break
                        await asyncio.sleep(2 * attempt)
                except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                    last_err = str(net_err)
                    logger.warning(f"[studio] login network error (attempt {attempt}/5): {net_err}")
                    await asyncio.sleep(2 * attempt)
            logger.error(f"[studio] login failed: {last_err}")
            raise RuntimeError(_sanitize_error(last_err or "Ошибка авторизации на сервере генерации."))

    async def _api_json_raw(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 60,
    ) -> Tuple[int, Dict[str, Any], Dict[str, str]]:
        """Execute authenticated JSON request with retries on 401/5xx/network errors. Returns (status, data, headers)."""
        await self._ensure_login()
        sess = await self._get_session()
        last_status = 0
        for attempt in range(1, 6):
            headers = {
                "Accept": "application/json",
                "Origin": self.base_url,
                "Referer": f"{self.base_url}/app/video",
            }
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
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    if resp.status == 401 and attempt < 5:
                        await self._ensure_login(force=True)
                        continue
                    if resp.status in (500, 502, 503, 504) and attempt < 5:
                        logger.warning(f"[studio] {method} {path} HTTP {resp.status} (attempt {attempt}/5), retrying...")
                        await asyncio.sleep(2 * attempt)
                        continue
                    try:
                        data = json.loads(txt) if txt.strip() else {}
                    except Exception:
                        if attempt < 5:
                            logger.warning(f"[studio] {method} {path} non-JSON (HTTP {resp.status}, attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            if resp.status in (302, 307, 401, 403):
                                await self._ensure_login(force=True)
                            continue
                        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {resp.status}). Попробуйте ещё раз.")
                    if not isinstance(data, dict):
                        data = {"data": data}
                    if resp.status == 403 and data.get("code") == "SESSION_INVALIDATED" and attempt < 5:
                        await self._ensure_login(force=True)
                        continue
                    return resp.status, data, resp_headers
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[studio] {method} {path} network error (attempt {attempt}/5): {net_err}")
                if attempt < 5:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить через пару секунд.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}). Попробуйте повторить.")

    async def _api_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 60,
    ) -> Dict[str, Any]:
        status, data, _ = await self._api_json_raw(method, path, payload, timeout_sec=timeout_sec)
        if status >= 400:
            err_msg = str(data.get("error") or data.get("message") or data.get("code") or f"HTTP {status}")
            raise RuntimeError(_sanitize_error(err_msg))
        return data

    async def upload_media(
        self,
        data: bytes,
        filename: str,
        content_type: str,
    ) -> str:
        """Upload image, video, or audio via keep-alive S3 presigned POST with SHA-256 deduplication cache."""
        cache_key = f"{content_type}:{hashlib.sha256(data).hexdigest()}"
        cached = self._upload_cache.get(cache_key)
        if cached:
            return cached

        final_uploaded: str = ""
        try:
            presign = await self._api_json(
                "POST",
                "/api/upload/presign",
                {"contentType": content_type, "fileName": filename},
                timeout_sec=35,
            )
            s3_url = str(presign.get("url") or "")
            fields = presign.get("fields") or {}
            final_url = str(presign.get("finalUrl") or "")
            if s3_url and final_url:
                fd = aiohttp.FormData()
                for k, v in fields.items():
                    fd.add_field(str(k), str(v))
                fd.add_field("file", data, filename=filename, content_type=content_type)
                up_sess = await self._get_upload_session()
                async with up_sess.post(s3_url, data=fd, timeout=aiohttp.ClientTimeout(total=120)) as ur:
                    if ur.status in (200, 201, 204):
                        final_uploaded = final_url
                    else:
                        logger.warning(f"[studio] S3 presign upload HTTP {ur.status}, trying fallback...")
        except Exception as e:
            logger.warning(f"[studio] presign upload failed ({e}), trying stream fallback...")

        if not final_uploaded:
            # Fallback: /api/upload-stream (up to 15 MB)
            await self._ensure_login()
            sess = await self._get_session()
            fd = aiohttp.FormData()
            fd.add_field("file", data, filename=filename, content_type=content_type)
            async with sess.post(
                f"{self.base_url}/api/upload-stream",
                data=fd,
                headers={"Origin": self.base_url, "Referer": f"{self.base_url}/app/video"},
                timeout=aiohttp.ClientTimeout(total=120),
            ) as resp:
                txt = await resp.text()
                try:
                    j = json.loads(txt)
                except Exception:
                    raise RuntimeError(f"Ошибка загрузки файла-референса (HTTP {resp.status}).")
                if resp.status >= 400 or not j.get("url"):
                    raise RuntimeError(_sanitize_error(str(j.get("error") or f"HTTP {resp.status}")))
                final_uploaded = str(j["url"])

        if len(self._upload_cache) >= 300:
            self._upload_cache.pop(next(iter(self._upload_cache)))
        self._upload_cache[cache_key] = final_uploaded
        return final_uploaded

    async def upload_images_parallel(
        self,
        images: List[bytes],
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
        max_concurrency: int = 8,
    ) -> List[str]:
        """Upload multiple reference images concurrently while preserving exact order and reporting live progress."""
        total = len(images)
        if total == 0:
            return []
        await self._ensure_login()

        if status_cb:
            await status_cb(f"Загружаю фото-референсы (0/{total})..." if total > 1 else "Загружаю фото-референс...")

        sem = asyncio.Semaphore(max(1, min(max_concurrency, total)))
        done_count = 0
        last_cb_ts = time.monotonic()

        async def _one(idx: int, img_b: bytes) -> str:
            nonlocal done_count, last_cb_ts
            mime, ext = _detect_image_mime(img_b)
            async with sem:
                url = await self.upload_media(img_b, f"ref_{idx + 1}.{ext}", mime)
            done_count += 1
            if status_cb and total > 1:
                now = time.monotonic()
                if done_count == total or (now - last_cb_ts) >= 0.9:
                    last_cb_ts = now
                    try:
                        await status_cb(f"Загружаю фото-референсы ({done_count}/{total})...")
                    except Exception:
                        pass
            return url

        return list(await asyncio.gather(*(_one(i, b) for i, b in enumerate(images))))

    async def _register_byteplus_library(
        self,
        model_id: str,
        items: List[Dict[str, str]],
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        """Register Seedance media references in server library and wait briefly if any are still checking."""
        if not items:
            return
        total = len(items)
        for poll_i in range(16):
            status, data, _ = await self._api_json_raw(
                "POST",
                "/api/byteplus/library/register",
                {"model": model_id, "items": items},
                timeout_sec=45,
            )
            if status >= 400:
                logger.warning(f"[studio] library/register HTTP {status}: {data}")
                return
            res_items = data.get("items") or []
            refused = [it for it in res_items if str(it.get("status") or "").lower() == "refused"]
            if refused:
                msg = str(refused[0].get("message") or "Референс отклонён фильтром контента.")
                raise RuntimeError(_sanitize_error(msg))
            checking = [it for it in res_items if str(it.get("status") or "").lower() == "checking"]
            if not checking:
                return
            ready = max(0, total - len(checking))
            if status_cb and (poll_i == 0 or poll_i % 2 == 1):
                await status_cb(f"Проверяю референсы на сервере ({ready}/{total})...")
            await asyncio.sleep(1.5)

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "2K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        raw_imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 0)
        img_urls: List[str] = []

        if raw_imgs and max_refs > 0:
            use_imgs = raw_imgs[:max_refs]
            img_urls = await self.upload_images_parallel(use_imgs, status_cb=status_cb)

        allowed_ratios = list(model_info.get("ratios") or ["1:1", "9:16", "16:9"])
        req_ar = str(ratio or "").strip()
        if req_ar.lower() in ("auto", "adaptive"):
            req_ar = "auto"
        ar = next(
            (r for r in allowed_ratios if r.lower() == req_ar.lower()),
            str(model_info.get("default_ratio") or allowed_ratios[0]),
        )
        if ar.lower() == "auto":
            ar = "auto"

        allowed_res = list(model_info.get("resolutions") or ["2K"])
        req_res = str(resolution or "").strip().upper()
        res_val = next(
            (r for r in allowed_res if r.upper() == req_res),
            str(model_info.get("default_resolution") or allowed_res[0]),
        )

        image_model = str(model_info.get("api_id") or "nano-banana-3")
        is_flagship = bool(model_info.get("sevenart_flagship"))

        body: Dict[str, Any] = {
            "prompt": (prompt or "").strip() or "High quality detailed image",
            "aspectRatio": ar,
            "resolution": res_val,
            "batchCount": 1,
            "imageModel": image_model,
            "flagship": is_flagship,
        }
        if img_urls:
            body["referenceImages"] = img_urls

        if status_cb:
            await status_cb("Запускаю генерацию изображения...")
        res = await self._api_json("POST", "/api/image/generate", body, timeout_sec=60)
        tid = str(res.get("taskId") or "")
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        self._task_meta[tid] = {"media": "image", "created_at": time.time()}
        return tid

    async def create_music_task(
        self,
        model_info: dict,
        prompt: str,
        instrumental: bool = False,
        lyrics: str = "",
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        model_id = str(model_info.get("api_id") or "V5_5")
        body: Dict[str, Any] = {
            "prompt": (lyrics or prompt or "Upbeat cinematic electronic track").strip()[:5000],
            "customMode": False,
            "instrumental": bool(instrumental),
            "model": model_id,
        }
        if status_cb:
            await status_cb(f"Запускаю генерацию музыки ({model_info.get('name', 'Suno')})...")
        res = await self._api_json("POST", "/api/music/generate", body, timeout_sec=60)
        tid = str(res.get("taskId") or "")
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации музыки.")
        self._task_meta[tid] = {"media": "music", "created_at": time.time()}
        return tid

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
        model_id = str(model_info.get("api_id") or "seedance-2.5")
        vref_style = str(model_info.get("sevenart_vref_style") or "")  # "seedance", "kling_omni", "ref_list", "gemini_list", ""
        res_style = str(model_info.get("sevenart_res_style") or "mode")  # "mode", "seedance", "gemini", "minimax_max"
        supports_start = bool(model_info.get("sevenart_start_frame", True))
        supports_end = bool(model_info.get("sevenart_end_frame", True))
        supports_ref_imgs = int(model_info.get("ref_limit") or 0) > 0
        raw_imgs = [b for b in (ref_images or []) if b]
        max_img_refs = int(model_info.get("ref_limit") or 0)

        has_vid = bool(ref_video and model_info.get("video_ref") and vref_style)
        has_aud = bool(audio_bytes and model_info.get("audio_ref"))

        # Allowed duration
        allowed_durs = list(model_info.get("durations") or [5])
        req_dur = int(duration or model_info.get("default_duration") or allowed_durs[0])
        dur = min(allowed_durs, key=lambda x: abs(x - req_dur))

        # Allowed resolution & mapping to mode / seedanceResolution / geminiResolution
        allowed_res = list(model_info.get("resolutions") or ["720p"])
        req_r = str(resolution or "").strip().lower()
        matched_r = next(
            (r for r in allowed_res if r.lower() == req_r),
            str(model_info.get("default_resolution") or allowed_res[0]),
        ).lower()

        mode_val = "std"
        if res_style == "mode":
            if matched_r == "4k":
                mode_val = "4K"
            elif matched_r in ("1080p", "pro"):
                mode_val = "pro"
            else:
                mode_val = "std"
        elif res_style == "minimax_max":
            if matched_r == "1080p":
                mode_val = "1080p"
            elif matched_r in ("768p", "720p", "pro"):
                mode_val = "pro"
            else:
                mode_val = "std"

        # Allowed aspect ratio (with smart auto-match from reference video dimensions)
        allowed_ratios = list(model_info.get("ratios") or ["9:16", "16:9", "1:1"])
        req_ar = str(ratio or "").strip()
        if req_ar.lower() in ("auto", "adaptive"):
            req_ar = "auto"

        # Upload all media (images, video, audio) CONCURRENTLY for fast multi-ref startup
        img_urls: List[str] = []
        vid_url: str = ""
        aud_url: str = ""
        video_input_duration: int = 0
        vmeta: Dict[str, Any] = {}
        quoted_credits: Optional[int] = None
        library_items: List[Dict[str, str]] = []

        async def _upload_imgs_coro() -> List[str]:
            if raw_imgs and max_img_refs > 0:
                return await self.upload_images_parallel(raw_imgs[:max_img_refs], status_cb=status_cb)
            return []

        async def _upload_vid_coro() -> Tuple[str, Dict[str, Any]]:
            if not (has_vid and ref_video):
                return "", {}
            min_side = 720 if vref_style == "kling_omni" else 480
            if status_cb and not raw_imgs:
                await status_cb("Подготавливаю и загружаю видео-референс...")
            norm_vid, vm = await asyncio.to_thread(
                _prepare_video_ref_sync, ref_video, min_side, 1920, 15.0
            )
            vu = await self.upload_media(norm_vid, "ref_video.mp4", "video/mp4")
            return vu, vm

        async def _upload_aud_coro() -> str:
            if not (has_aud and audio_bytes):
                return ""
            if status_cb and not raw_imgs and not has_vid:
                await status_cb("Подготавливаю и загружаю аудио-референс...")
            aud_b, aud_mime, aud_ext = await asyncio.to_thread(_ensure_mp3_audio_sync, audio_bytes)
            return await self.upload_media(aud_b, f"ref_audio.{aud_ext}", aud_mime)

        if (raw_imgs and max_img_refs > 0) or (has_vid and ref_video) or (has_aud and audio_bytes):
            await self._ensure_login()
            img_urls, (vid_url, vmeta), aud_url = await asyncio.gather(
                _upload_imgs_coro(),
                _upload_vid_coro(),
                _upload_aud_coro(),
            )
            for u in img_urls:
                library_items.append({"url": u, "kind": "image"})
            if vid_url:
                library_items.append({"url": vid_url, "kind": "video"})
                video_input_duration = max(1, int(round(float(vmeta.get("duration") or 4.0))))
            if aud_url:
                library_items.append({"url": aud_url, "kind": "audio"})

        ar = next(
            (r for r in allowed_ratios if r.lower() == req_ar.lower()),
            "",
        )
        if not ar:
            if req_ar == "auto" and vmeta.get("width") and vmeta.get("height"):
                v_asp = float(vmeta["width"]) / max(1.0, float(vmeta["height"]))
                best_r = ""
                best_diff = 999.0
                for cand in allowed_ratios:
                    if ":" in cand:
                        try:
                            rw, rh = cand.split(":", 1)
                            diff = abs((float(rw) / float(rh)) - v_asp)
                            if diff < best_diff:
                                best_diff = diff
                                best_r = cand
                        except Exception:
                            pass
                ar = best_r or str(model_info.get("default_ratio") or allowed_ratios[0])
            else:
                ar = str(model_info.get("default_ratio") or allowed_ratios[0])
        if ar.lower() == "auto":
            ar = "auto"

        # Run provider-specific video-reference source checks & library registration
        if vref_style == "seedance" and library_items:
            if status_cb:
                await status_cb("Регистрирую референсы на сервере...")
            if vid_url:
                sc_st, sc_data, _ = await self._api_json_raw(
                    "POST",
                    "/api/video/source-check",
                    {"model": model_id, "videoUrls": [vid_url]},
                    timeout_sec=45,
                )
                if sc_st == 200 and isinstance(sc_data, dict):
                    if sc_data.get("ok") is False:
                        raise RuntimeError(_sanitize_error(str(sc_data.get("error") or sc_data.get("code") or "Видео-референс не прошёл проверку.")))
                    if sc_data.get("billedSeconds"):
                        video_input_duration = int(sc_data["billedSeconds"])
            await self._register_byteplus_library(model_id, library_items, status_cb=status_cb)

        elif vref_style == "kling_omni" and vid_url:
            if status_cb:
                await status_cb("Проверяю видео-референс на сервере...")
            sc_st, sc_data, _ = await self._api_json_raw(
                "POST",
                "/api/video/source-check",
                {"model": model_id, "videoUrl": vid_url},
                timeout_sec=45,
            )
            if sc_st == 200 and isinstance(sc_data, dict):
                if sc_data.get("ok") is False:
                    raise RuntimeError(_sanitize_error(str(sc_data.get("error") or sc_data.get("code") or "Видео-референс не прошёл проверку.")))
                if sc_data.get("billedSeconds"):
                    video_input_duration = int(sc_data["billedSeconds"])
                credits_map = sc_data.get("credits") or {}
                if isinstance(credits_map, dict) and credits_map.get(mode_val):
                    quoted_credits = int(credits_map[mode_val])

        # Build /api/video/generate payload
        audio_mode = str(model_info.get("sevenart_audio_mode") or "user")  # "always", "user", "none"
        sound_flag = True if audio_mode == "always" else (bool(generate_audio) if audio_mode == "user" else False)

        body: Dict[str, Any] = {
            "prompt": (prompt or "").strip() or "Cinematic smooth motion, high quality",
            "model": model_id,
            "duration": dur,
            "aspectRatio": ar,
            "mode": mode_val,
            "flagship": False,
            "sound": sound_flag,
            "generateAudio": sound_flag,
            "enablePromptExpansion": False,
            "idempotencyKey": f"tg-{uuid.uuid4().hex[:16]}",
        }

        if res_style == "seedance":
            body["seedanceResolution"] = matched_r
            body["videoInputDuration"] = video_input_duration
        elif res_style == "gemini":
            body["geminiResolution"] = matched_r

        # Attach references (respecting strict mutual exclusivity between start/end frames and multi-ref / video-ref!)
        if vid_url:
            if vref_style == "kling_omni":
                body["videoReferenceUrl"] = vid_url
                body["klingOmniVideoMode"] = "edit"
                body["keepAudio"] = bool(generate_audio)
                body["multiShots"] = False
                body["multiPrompt"] = []
                body["aspectRatio"] = "auto"
                if quoted_credits:
                    body["quotedCredits"] = quoted_credits
                if img_urls:
                    body["referenceImageUrls"] = img_urls[:7]
            elif vref_style == "gemini_list":
                body["geminiVideoList"] = [{"url": vid_url}]
                if img_urls:
                    body["referenceImageUrls"] = img_urls
            else:
                # seedance / wan-3 / minimax-h3-max / gemini-omni-flash-1.2
                body["referenceVideoUrls"] = [vid_url]
                if img_urls:
                    body["referenceImageUrls"] = img_urls
                if aud_url:
                    body["referenceAudioUrls"] = [aud_url]
        elif aud_url:
            body["referenceAudioUrls"] = [aud_url]
            if img_urls:
                body["referenceImageUrls"] = img_urls
        elif img_urls:
            # Frame mode vs reference mode
            use_frame_mode = (
                supports_start
                and (ref_mode == "frame" or not supports_ref_imgs)
                and len(img_urls) <= (2 if supports_end else 1)
            )
            if use_frame_mode:
                body["referenceImageUrl"] = img_urls[0]
                if len(img_urls) >= 2 and supports_end:
                    body["endFrameUrl"] = img_urls[1]
            else:
                body["referenceImageUrls"] = img_urls

        if status_cb:
            await status_cb("Запускаю генерацию видео...")

        # Submit with automatic retry on LIBRARY_PENDING / RATE_LIMITED / GENERATION_IN_FLIGHT
        last_err = ""
        for attempt in range(1, 21):
            st, res, resp_headers = await self._api_json_raw("POST", "/api/video/generate", body, timeout_sec=60)
            if st == 200 and res.get("taskId"):
                tid = str(res["taskId"])
                self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur}
                return tid

            code = str(res.get("code") or "")
            reason = str(res.get("reason") or "")
            err_msg = str(res.get("error") or res.get("message") or code or f"HTTP {st}")
            last_err = err_msg

            if code in ("RATE_LIMITED", "GENERATION_IN_FLIGHT"):
                wait_s = 4.0
                ra = resp_headers.get("retry-after")
                if ra and ra.isdigit():
                    wait_s = min(15.0, max(2.0, float(ra)))
                if reason == "LIBRARY_PENDING" and status_cb:
                    await status_cb("Сервер проверяет видео-референс, ожидаю запуск...")
                elif status_cb and attempt == 1:
                    await status_cb("Ожидаю свободный слот на сервере...")
                logger.info(f"[studio] video/generate {code} ({reason}) attempt {attempt}/20, waiting {wait_s}s...")
                await asyncio.sleep(wait_s)
                continue

            if code == "CONCURRENT_LIMIT" and attempt <= 12:
                if status_cb and attempt == 1:
                    await status_cb("Очередь на сервере заполнена, ожидаю слот...")
                await asyncio.sleep(6.0)
                continue

            if code == "SOURCE_PRICE_CHANGED" and isinstance(res.get("credits"), (int, float)):
                body["quotedCredits"] = int(res["credits"])
                continue

            raise RuntimeError(_sanitize_error(err_msg))

        raise RuntimeError(_sanitize_error(last_err or "Сервер не освободил слот для запуска. Попробуйте повторить."))

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {"media": "video", "created_at": time.time(), "duration": 5}
        media = meta.get("media", "video")
        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))

        if media == "music":
            d = await self._api_json("GET", f"/api/music/status?taskId={task_id}", timeout_sec=30)
            st = str(d.get("status") or "").lower()
            if st in ("completed", "succeeded", "done"):
                songs = d.get("songs") or []
                url = ""
                if isinstance(songs, list) and songs:
                    first = songs[0] if isinstance(songs[0], dict) else {}
                    url = str(first.get("audio_url") or first.get("audioUrl") or first.get("url") or "")
                if not url:
                    out = d.get("output") or {}
                    if isinstance(out, dict):
                        url = str(out.get("audioUrl") or out.get("audio_url") or "")
                self._task_meta.pop(task_id, None)
                if not url:
                    return {"status": "failed", "error": "Генерация музыки завершилась без аудиофайла."}
                return {"status": "succeeded", "progress": 100, "audio_url": url, "audioUrl": url, "url": url}
            if st in ("failed", "error", "cancelled", "canceled"):
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": _sanitize_error(str(d.get("error") or "Генерация музыки не удалась."))}
            est = min(94, 12 + int((elapsed / 55.0) * 80))
            return {"status": "queued" if st == "pending" else "running", "progress": est}

        if media == "image":
            d = await self._api_json("GET", f"/api/image/status?taskId={task_id}", timeout_sec=30)
            st = str(d.get("status") or "").lower()
            if st in ("completed", "succeeded", "done"):
                out = d.get("output") or {}
                urls = out.get("imageUrls") if isinstance(out, dict) else []
                url = str(
                    (urls[0] if isinstance(urls, list) and urls else "")
                    or (out.get("imageUrl") if isinstance(out, dict) else "")
                    or d.get("imageUrl")
                    or ""
                )
                self._task_meta.pop(task_id, None)
                if not url:
                    return {"status": "failed", "error": "Генерация завершилась без изображения."}
                return {"status": "succeeded", "progress": 100, "image_url": url, "imageUrl": url, "url": url}
            if st in ("failed", "error", "cancelled", "canceled"):
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": _sanitize_error(str(d.get("error") or "Генерация изображения не удалась."))}
            est = min(94, 15 + int((elapsed / 18.0) * 78))
            return {"status": "queued" if st == "pending" else "running", "progress": est}

        # Video
        d = await self._api_json("GET", f"/api/video/status?taskId={task_id}", timeout_sec=30)
        st = str(d.get("status") or "").lower()
        if st in ("completed", "succeeded", "done"):
            out = d.get("output") or {}
            url = str(
                (out.get("videoUrl") if isinstance(out, dict) else "")
                or d.get("videoUrl")
                or d.get("url")
                or ""
            )
            self._task_meta.pop(task_id, None)
            if not url:
                return {"status": "failed", "error": "Генерация видео завершилась без итогового файла."}
            return {"status": "succeeded", "progress": 100, "video_url": url, "videoUrl": url, "url": url}
        if st in ("failed", "error", "cancelled", "canceled"):
            self._task_meta.pop(task_id, None)
            return {"status": "failed", "error": _sanitize_error(str(d.get("error") or "Генерация видео не удалась."))}

        dur = float(meta.get("duration") or 5)
        est = min(95, 8 + int((elapsed / max(75.0, dur * 12.0)) * 85))
        return {
            "status": "queued" if st == "pending" else "running",
            "progress": est,
        }

    def get_full_url(self, url: str) -> str:
        u = str(url or "").strip()
        if not u:
            return ""
        if u.startswith("http://") or u.startswith("https://"):
            return u
        return f"{self.base_url}/{u.lstrip('/')}"

    async def download_video(self, url: str) -> bytes:
        s = await self._get_upload_session()
        async with s.get(self.get_full_url(url), timeout=aiohttp.ClientTimeout(total=240)) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Ошибка скачивания видео (HTTP {resp.status}).")
            return await resp.read()

    async def download_image(self, url: str) -> bytes:
        s = await self._get_upload_session()
        async with s.get(self.get_full_url(url), timeout=aiohttp.ClientTimeout(total=120)) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Ошибка скачивания изображения (HTTP {resp.status}).")
            return await resp.read()

    async def download_audio(self, url: str) -> bytes:
        return await self.download_video(url)

    async def download_media(self, url: str) -> bytes:
        return await self.download_video(url)
