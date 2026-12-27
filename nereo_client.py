import asyncio
import json
import logging
import os
import re
import ssl
import subprocess
import tempfile
import time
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
            logger.warning(f"[nereo] audio ffmpeg conversion failed: {e}")
    return data, "audio/mpeg", "mp3"


def _probe_media_info_sync(data: bytes, ext: str = "mp4") -> Dict[str, Any]:
    """Probe duration/width/height via ffprobe for media_items metadata."""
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
                    "-show_entries", "format=duration:stream=width,height",
                    "-of", "json", p,
                ],
                stderr=subprocess.DEVNULL,
                timeout=15,
            ).decode("utf-8", errors="ignore")
            j = json.loads(out)
            dur_s = (j.get("format") or {}).get("duration")
            if dur_s is not None:
                info["durationSeconds"] = round(float(dur_s), 2)
            for st in (j.get("streams") or []):
                if st.get("width") and st.get("height"):
                    info["width"] = int(st["width"])
                    info["height"] = int(st["height"])
                    break
        except Exception:
            pass
    return info


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if "not authenticated" in low or "unauthorized" in low or "login" in low:
        return "Сессия сервера генерации истекла. Попробуйте повторить через пару секунд."
    if "insufficient" in low or "credit" in low or "余额" in s:
        return "На аккаунте сервера закончились кредиты. Сообщите администратору."
    if any(k in low for k in ("moderation", "safety", "policy", "nsfw", "sensitive", "prohibited", "blocked")):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    if "no longer available" in low or "disabled" in low:
        return "Эта модель временно отключена на сервере. Выберите другую модель."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(nereo|byteplus|volcano|volces|kieai|kie|fal\.ai|fal|evolink|higgsfield|r2\.nereo\.io|cloudflarestorage)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


class NereoClient:
    """Async client for the primary multi-model studio (video, image, music, avatar, upscale)."""

    def __init__(
        self,
        email: Optional[str] = None,
        password: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.base_url = (base_url or os.getenv("NEREO_BASE_URL") or "https://preview.nereo.io").rstrip("/")
        self.email = (email or os.getenv("NEREO_EMAIL") or "").strip()
        self.password = (password or os.getenv("NEREO_PASSWORD") or "").strip()
        self._session: Optional[aiohttp.ClientSession] = None
        self._logged_in: bool = False
        self._login_lock = asyncio.Lock()
        self._task_meta: Dict[str, Dict[str, Any]] = {}

    def update_credentials(self, email: str, password: str) -> None:
        self.email = (email or "").strip()
        self.password = (password or "").strip()
        self._logged_in = False

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(ssl=_make_ssl_context())
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                },
            )
            self._logged_in = False
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None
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
                    async with sess.get(f"{self.base_url}/api/auth/csrf", timeout=aiohttp.ClientTimeout(total=25)) as r:
                        txt = await r.text()
                        if r.status in (500, 502, 503, 504):
                            last_err = f"HTTP {r.status}"
                            logger.warning(f"[nereo] /api/auth/csrf HTTP {r.status} (attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            continue
                        try:
                            cdata = json.loads(txt)
                        except Exception:
                            last_err = f"non-JSON csrf (HTTP {r.status})"
                            logger.warning(f"[nereo] /api/auth/csrf non-JSON (HTTP {r.status}, attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            continue
                        csrf = str((cdata or {}).get("csrfToken") or "")
                        if not csrf:
                            last_err = "empty csrfToken"
                            await asyncio.sleep(2 * attempt)
                            continue

                    async with sess.post(
                        f"{self.base_url}/api/auth/callback/email",
                        data={
                            "email": self.email,
                            "password": self.password,
                            "csrfToken": csrf,
                            "callbackUrl": f"{self.base_url}/ru",
                            "json": "true",
                        },
                        headers={"Origin": self.base_url, "Referer": f"{self.base_url}/ru"},
                        timeout=aiohttp.ClientTimeout(total=25),
                    ) as r:
                        await r.read()
                        if r.status in (500, 502, 503, 504):
                            last_err = f"login HTTP {r.status}"
                            logger.warning(f"[nereo] login callback HTTP {r.status} (attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            continue

                    async with sess.get(f"{self.base_url}/api/auth/session", timeout=aiohttp.ClientTimeout(total=25)) as sr:
                        stxt = await sr.text()
                        if sr.status in (500, 502, 503, 504):
                            last_err = f"session HTTP {sr.status}"
                            logger.warning(f"[nereo] /api/auth/session HTTP {sr.status} (attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            continue
                        try:
                            sdata = json.loads(stxt)
                        except Exception:
                            last_err = f"non-JSON session (HTTP {sr.status})"
                            await asyncio.sleep(2 * attempt)
                            continue
                        if isinstance(sdata, dict) and (sdata.get("user") or {}).get("uuid"):
                            self._logged_in = True
                            logger.info("[nereo] authenticated successfully")
                            return
                        last_err = "session user missing"
                        await asyncio.sleep(2 * attempt)
                except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                    last_err = str(net_err)
                    logger.warning(f"[nereo] login network error (attempt {attempt}/5): {net_err}")
                    await asyncio.sleep(2 * attempt)
            logger.error(f"[nereo] login failed after 5 attempts: {last_err}")
            raise RuntimeError("Сервер генерации временно перегружен (502). Повторите запрос через 10 секунд.")

    async def _api_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 60,
    ) -> Dict[str, Any]:
        await self._ensure_login()
        sess = await self._get_session()
        last_status = 0
        for attempt in range(1, 6):
            kwargs: Dict[str, Any] = {
                "headers": {
                    "Accept": "application/json",
                    "Origin": self.base_url,
                    "Referer": f"{self.base_url}/ru",
                },
                "timeout": aiohttp.ClientTimeout(total=timeout_sec),
            }
            if payload is not None:
                kwargs["json"] = payload
                kwargs["headers"]["Content-Type"] = "application/json"
            try:
                async with sess.request(method, f"{self.base_url}{path}", **kwargs) as resp:
                    last_status = resp.status
                    txt = await resp.text()
                    if resp.status == 401 and attempt < 5:
                        await self._ensure_login(force=True)
                        continue
                    if resp.status in (429, 500, 502, 503, 504) and attempt < 5:
                        logger.warning(f"[nereo] {method} {path} HTTP {resp.status} (attempt {attempt}/5), retrying...")
                        await asyncio.sleep(2 * attempt)
                        continue
                    try:
                        data = json.loads(txt)
                    except Exception:
                        if attempt < 5:
                            logger.warning(f"[nereo] {method} {path} non-JSON (HTTP {resp.status}, attempt {attempt}/5), retrying...")
                            await asyncio.sleep(2 * attempt)
                            if resp.status in (302, 307, 401, 403):
                                await self._ensure_login(force=True)
                            continue
                        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {resp.status}). Попробуйте ещё раз.")
                    if not isinstance(data, dict):
                        raise RuntimeError("Некорректный формат ответа сервера.")
                    code = data.get("code")
                    if code == 401 or (code != 0 and "not authenticated" in str(data.get("message") or "").lower()):
                        if attempt < 5:
                            await self._ensure_login(force=True)
                            continue
                    if resp.status >= 400 or (code is not None and code != 0):
                        raise RuntimeError(_sanitize_error(str(data.get("message") or data.get("error") or f"HTTP {resp.status}")))
                    return data
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[nereo] {method} {path} network error (attempt {attempt}/5): {net_err}")
                if attempt < 5:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить через пару секунд.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}). Попробуйте повторить.")

    async def upload_media(
        self,
        data: bytes,
        filename: str,
        content_type: str,
        kind: str = "image",
    ) -> str:
        """Upload image, video, or audio to R2 storage and return publicUrl."""
        if kind == "audio":
            ep = "/api/upload/audio"
        elif kind == "video":
            ep = "/api/upload/media"
        else:
            ep = "/api/upload/presign"

        res = await self._api_json(
            "POST",
            ep,
            {"filename": filename, "contentType": content_type, "fileSize": len(data)},
            timeout_sec=45,
        )
        udata = res.get("data") or {}
        presigned = str(udata.get("presignedUrl") or "")
        public_url = str(udata.get("publicUrl") or "")
        if not presigned or not public_url:
            raise RuntimeError("Сервер не вернул ссылку для загрузки файла.")

        connector = aiohttp.TCPConnector(ssl=_make_ssl_context())
        async with aiohttp.ClientSession(connector=connector) as put_sess:
            async with put_sess.put(
                presigned,
                data=data,
                headers={"Content-Type": content_type},
                timeout=aiohttp.ClientTimeout(total=180),
            ) as pr:
                if pr.status not in (200, 201, 204):
                    raise RuntimeError(f"Ошибка загрузки файла-референса (HTTP {pr.status}).")
        return public_url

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
            if status_cb:
                await status_cb(f"Загружаю референс-фото ({len(use_imgs)})...")
            for idx, img_b in enumerate(use_imgs):
                mime, ext = _detect_image_mime(img_b)
                u = await self.upload_media(img_b, f"ref_{idx + 1}.{ext}", mime, kind="image")
                img_urls.append(u)

        if model_info.get("min_ref_images", 0) > 0 and not img_urls:
            raise RuntimeError("Для этой модели необходимо прикрепить хотя бы одно фото-референс.")

        use_edit = bool(img_urls) and bool(model_info.get("nereo_i2i_id") or model_info.get("nereo_supports_i2i"))
        route_id = str(model_info.get("nereo_i2i_id") if (use_edit and model_info.get("nereo_i2i_id")) else model_info.get("api_id") or "")
        mode = "image-edit" if use_edit else "text-to-image"

        allowed_ratios = list(model_info.get("ratios") or [])
        ar = ""
        if allowed_ratios:
            req_ar = "Auto" if str(ratio or "").lower() in ("auto", "adaptive") else str(ratio or "")
            ar = next((r for r in allowed_ratios if r.lower() == req_ar.lower()), str(model_info.get("default_ratio") or allowed_ratios[0]))

        allowed_res = list(model_info.get("resolutions") or [])
        res_val = ""
        if allowed_res:
            req_res = str(resolution or "").strip().upper()
            res_val = next((r for r in allowed_res if r.upper() == req_res), str(model_info.get("default_resolution") or allowed_res[0]))

        body: Dict[str, Any] = {
            "model": route_id,
            "prompt": (prompt or "").strip() or "High quality detailed image",
            "mode": mode,
            "enable_prompt_enhancement": False,
        }
        if img_urls:
            body["image_urls"] = img_urls

        if route_id in ("nano-banana", "nano-banana-edit"):
            body["image_size"] = (ar or "auto").lower()
        else:
            if ar:
                body["aspect_ratio"] = ar
            if res_val:
                body["resolution"] = res_val
            body["image_input"] = img_urls

        if status_cb:
            await status_cb("Запускаю генерацию изображения...")
        res = await self._api_json("POST", "/api/image-generation/submit", body, timeout_sec=60)
        tid = str((res.get("data") or {}).get("id") or "")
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
        model_id = str(model_info.get("api_id") or "suno-v6-1")
        body: Dict[str, Any] = {
            "generationType": "direct",
            "prompt": (lyrics or prompt or "Upbeat cinematic electronic track").strip(),
            "instrumental": bool(instrumental),
            "customMode": False,
            "modelId": model_id,
        }
        if status_cb:
            await status_cb(f"Запускаю генерацию музыки ({model_info.get('name', 'Suno')})...")
        res = await self._api_json("POST", "/api/music-generation/submit", body, timeout_sec=60)
        tid = str((res.get("data") or {}).get("id") or "")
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
        special = str(model_info.get("nereo_special") or "")
        raw_imgs = [b for b in (ref_images or []) if b]
        max_img_refs = int(model_info.get("ref_limit") or 0)

        # --- SPECIAL 1: LIP SYNC / AI AVATAR (OmniHuman 2.0 / 1.5 / Kling Avatar) ---
        if special == "lipsync":
            if not raw_imgs:
                raise RuntimeError("Для этой модели нужно прикрепить фото персонажа и аудио (голосовое/MP3/WAV) или видео со звуком.")
            if not audio_bytes:
                raise RuntimeError("Для этой модели нужно прикрепить аудио (голосовое сообщение или MP3/WAV) вместе с фото.")
            if status_cb:
                await status_cb("Загружаю фото персонажа...")
            mime, ext = _detect_image_mime(raw_imgs[0])
            img_url = await self.upload_media(raw_imgs[0], f"avatar.{ext}", mime, kind="image")

            if status_cb:
                await status_cb("Подготавливаю и загружаю аудио...")
            aud_b, aud_mime, aud_ext = await asyncio.to_thread(_ensure_mp3_audio_sync, audio_bytes)
            aud_url = await self.upload_media(aud_b, f"voice.{aud_ext}", aud_mime, kind="audio")
            aud_meta = await asyncio.to_thread(_probe_media_info_sync, aud_b, aud_ext)

            body: Dict[str, Any] = {
                "model": str(model_info["api_id"]),
                "prompt": (prompt or "").strip(),
                "image_url": img_url,
                "image_urls": [img_url],
                "audio_url": aud_url,
                "generationType": "IMAGE_LIP_SYNC",
                "resolution": str(model_info.get("default_resolution") or "720p"),
                "enable_prompt_enhancement": False,
            }
            if aud_meta.get("durationSeconds"):
                body["audio_seconds"] = aud_meta["durationSeconds"]
            if status_cb:
                await status_cb("Запускаю генерацию аватара...")
            res = await self._api_json("POST", "/api/video-generation/submit", body, timeout_sec=60)
            tid = str((res.get("data") or {}).get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": 10}
            return tid

        # --- SPECIAL 2: VIDEO UPSCALE (Topaz / Starlight) ---
        if special == "upscale":
            if not ref_video:
                raise RuntimeError("Для апскейла видео необходимо прикрепить исходное видео.")
            if status_cb:
                await status_cb("Загружаю видео для апскейла...")
            vid_url = await self.upload_media(ref_video, "upscale_src.mp4", "video/mp4", kind="video")
            vid_meta = await asyncio.to_thread(_probe_media_info_sync, ref_video, "mp4")
            body = {
                "model": str(model_info["api_id"]),
                "prompt": (prompt or "").strip(),
                "video_url": vid_url,
                "media_urls": [vid_url],
                "media_items": [{"url": vid_url, "type": "video", "name": "upscale_src.mp4", **vid_meta}],
                "generationType": "VIDEO_UPSCALE",
                "resolution": str(resolution or model_info.get("default_resolution") or "1080p"),
                "enable_prompt_enhancement": False,
            }
            if status_cb:
                await status_cb("Запускаю апскейл видео...")
            res = await self._api_json("POST", "/api/video-generation/submit", body, timeout_sec=60)
            tid = str((res.get("data") or {}).get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи апскейла.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": 10}
            return tid

        # --- SPECIAL 3: MOTION CONTROL (Genjutsu / Genjutsu Light) ---
        if special == "motion":
            if not raw_imgs or not ref_video:
                raise RuntimeError("Для Motion Control (Genjutsu) нужно прикрепить 1 фото персонажа и 1 видео с движением.")
            if status_cb:
                await status_cb("Загружаю фото персонажа...")
            mime, ext = _detect_image_mime(raw_imgs[0])
            img_url = await self.upload_media(raw_imgs[0], f"char.{ext}", mime, kind="image")
            if status_cb:
                await status_cb("Загружаю видео с движением...")
            vid_url = await self.upload_media(ref_video, "motion.mp4", "video/mp4", kind="video")
            vid_meta = await asyncio.to_thread(_probe_media_info_sync, ref_video, "mp4")
            allowed_res = list(model_info.get("resolutions") or ["720p"])
            req_r = str(resolution or "").strip().lower()
            matched_r = next((r for r in allowed_res if r.lower() == req_r), str(model_info.get("default_resolution") or "720p"))
            body = {
                "model": str(model_info["api_id"]),
                "prompt": (prompt or "").strip() or "Transfer motion smoothly",
                "image_url": img_url,
                "image_urls": [img_url],
                "media_urls": [vid_url],
                "media_items": [{"url": vid_url, "type": "video", "name": "motion.mp4", **vid_meta}],
                "generationType": "MOTION_CONTROL",
                "character_orientation": "video",
                "resolution": matched_r,
                "aspect_ratio": "Auto",
                "duration": str(int(vid_meta.get("durationSeconds") or duration or 5)),
                "enable_prompt_enhancement": False,
            }
            if status_cb:
                await status_cb("Запускаю перенос движения...")
            res = await self._api_json("POST", "/api/video-generation/submit", body, timeout_sec=60)
            tid = str((res.get("data") or {}).get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": int(duration or 8)}
            return tid

        # --- STANDARD VIDEO: T2V / I2V (1-2 frames) / R2V (Multi-Ref: photos + videos + audio) ---
        t2v_id = str(model_info.get("nereo_t2v_id") or model_info.get("api_id") or "")
        i2v_id = str(model_info.get("nereo_i2v_id") or "")
        r2v_id = str(model_info.get("nereo_r2v_id") or "")
        r2v_media_mode = str(model_info.get("nereo_r2v_mode") or "media")  # "media" or "images"

        has_vid = bool(ref_video and model_info.get("video_ref") and r2v_id)
        has_aud = bool(audio_bytes and model_info.get("audio_ref") and r2v_id)

        # Decide mode: reference (R2V) vs image (I2V first/last frame) vs text (T2V)
        use_r2v = False
        use_i2v = False
        if has_vid or has_aud:
            use_r2v = True
        elif raw_imgs:
            if r2v_id and (len(raw_imgs) > int(model_info.get("nereo_i2v_max_imgs") or 2) or (ref_mode == "ref" and not i2v_id)):
                use_r2v = True
            elif i2v_id:
                use_i2v = True
            elif r2v_id:
                use_r2v = True

        img_urls: List[str] = []
        media_items: List[Dict[str, Any]] = []
        media_urls: List[str] = []

        if use_r2v:
            route_id = r2v_id
            if raw_imgs and max_img_refs > 0:
                use_imgs = raw_imgs[:max_img_refs]
                if status_cb:
                    await status_cb(f"Загружаю фото-референсы ({len(use_imgs)})...")
                for idx, img_b in enumerate(use_imgs):
                    mime, ext = _detect_image_mime(img_b)
                    u = await self.upload_media(img_b, f"ref_{idx + 1}.{ext}", mime, kind="image")
                    img_urls.append(u)
                    media_urls.append(u)
                    media_items.append({"url": u, "type": "image", "name": f"ref_{idx + 1}.{ext}"})
            if has_vid and ref_video:
                if status_cb:
                    await status_cb("Загружаю видео-референс...")
                vu = await self.upload_media(ref_video, "ref_video.mp4", "video/mp4", kind="video")
                vmeta = await asyncio.to_thread(_probe_media_info_sync, ref_video, "mp4")
                media_urls.append(vu)
                media_items.append({"url": vu, "type": "video", "name": "ref_video.mp4", **vmeta})
            if has_aud and audio_bytes:
                if status_cb:
                    await status_cb("Подготавливаю и загружаю аудио-референс...")
                aud_b, aud_mime, aud_ext = await asyncio.to_thread(_ensure_mp3_audio_sync, audio_bytes)
                au = await self.upload_media(aud_b, f"ref_audio.{aud_ext}", aud_mime, kind="audio")
                ameta = await asyncio.to_thread(_probe_media_info_sync, aud_b, aud_ext)
                media_urls.append(au)
                media_items.append({"url": au, "type": "audio", "name": f"ref_audio.{aud_ext}", **ameta})
        elif use_i2v:
            route_id = i2v_id
            i2v_lim = int(model_info.get("nereo_i2v_max_imgs") or 2)
            use_imgs = raw_imgs[:i2v_lim]
            if status_cb:
                await status_cb(f"Загружаю кадр-референс ({len(use_imgs)})...")
            for idx, img_b in enumerate(use_imgs):
                mime, ext = _detect_image_mime(img_b)
                u = await self.upload_media(img_b, f"frame_{idx + 1}.{ext}", mime, kind="image")
                img_urls.append(u)
        else:
            route_id = t2v_id

        allowed_durs = list(model_info.get("durations") or [5])
        req_dur = int(duration or model_info.get("default_duration") or allowed_durs[0])
        dur = min(allowed_durs, key=lambda x: abs(x - req_dur))

        allowed_res = list(model_info.get("resolutions") or [])
        res_val = ""
        if allowed_res:
            req_r = str(resolution or "").strip().lower()
            res_val = next((r for r in allowed_res if r.lower() == req_r), str(model_info.get("default_resolution") or allowed_res[0]))

        allowed_ratios = list(model_info.get("ratios") or ["9:16", "16:9", "1:1"])
        req_ar = "Auto" if str(ratio or "").lower() in ("auto", "adaptive") else str(ratio or "")
        ar = next((r for r in allowed_ratios if r.lower() == req_ar.lower()), str(model_info.get("default_ratio") or allowed_ratios[0]))
        if use_i2v and model_info.get("nereo_i2v_auto_ratio"):
            ar = "Auto"

        body = {
            "model": route_id,
            "prompt": (prompt or "").strip() or "Cinematic smooth motion, high quality",
            "duration": str(dur),
            "aspect_ratio": ar,
            "generate_audio": bool(generate_audio) if model_info.get("has_audio", True) else False,
            "enable_prompt_enhancement": False,
        }
        if res_val:
            body["resolution"] = res_val

        if use_r2v:
            body["generationType"] = "REFERENCE_2_VIDEO"
            if r2v_media_mode == "media":
                body["media_urls"] = media_urls
                body["media_items"] = media_items
            else:
                body["image_urls"] = img_urls
        elif use_i2v:
            body["image_urls"] = img_urls
            if img_urls:
                body["image_url"] = img_urls[0]

        if status_cb:
            await status_cb("Запускаю генерацию видео...")
        res = await self._api_json("POST", "/api/video-generation/submit", body, timeout_sec=60)
        tid = str((res.get("data") or {}).get("id") or "")
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur}
        return tid

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {"media": "video", "created_at": time.time(), "duration": 5}
        media = meta.get("media", "video")
        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))

        if media == "music":
            res = await self._api_json("GET", f"/api/music-generation/status/{task_id}", timeout_sec=30)
            d = res.get("data") or {}
            st = str(d.get("status") or "").upper()
            if st in ("COMPLETED", "SAVED_TO_R2", "SUCCEEDED", "SUCCESS"):
                afiles = d.get("audioFiles") or d.get("audio_files") or []
                url = ""
                if isinstance(afiles, list) and afiles:
                    first = afiles[0] if isinstance(afiles[0], dict) else {}
                    url = str(first.get("audio_url_r2") or first.get("audio_url") or first.get("audio_url_provider") or "")
                if not url:
                    url = str(d.get("audio_url_r2") or d.get("audio_url") or "")
                self._task_meta.pop(task_id, None)
                if not url:
                    return {"status": "failed", "error": "Генерация музыки завершилась без аудиофайла."}
                return {"status": "succeeded", "progress": 100, "audio_url": url, "audioUrl": url, "url": url}
            if st in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": _sanitize_error(str(d.get("error_message") or d.get("error") or "Генерация музыки не удалась."))}
            est = min(94, 12 + int((elapsed / 55.0) * 80))
            return {"status": "queued" if st == "PENDING" else "running", "progress": est}

        if media == "image":
            res = await self._api_json("POST", "/api/image-generation/status", {"id": task_id}, timeout_sec=30)
            d = res.get("data") or {}
            st = str(d.get("status") or "").upper()
            if st in ("COMPLETED", "SAVED_TO_R2", "SUCCEEDED", "SUCCESS"):
                r2_list = d.get("image_urls_r2") or []
                raw_list = d.get("image_urls") or []
                url = str(
                    (r2_list[0] if isinstance(r2_list, list) and r2_list else "")
                    or d.get("image_url")
                    or (raw_list[0] if isinstance(raw_list, list) and raw_list else "")
                    or ""
                )
                self._task_meta.pop(task_id, None)
                if not url:
                    return {"status": "failed", "error": "Генерация завершилась без изображения."}
                return {"status": "succeeded", "progress": 100, "image_url": url, "imageUrl": url, "url": url}
            if st in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": _sanitize_error(str(d.get("error_message") or d.get("error") or "Генерация изображения не удалась."))}
            est = min(94, 15 + int((elapsed / 20.0) * 78))
            return {"status": "queued" if st in ("IN_QUEUE", "PENDING", "SUBMITTED") else "running", "progress": est}

        # Video
        res = await self._api_json("POST", "/api/video-generation/status", {"id": task_id}, timeout_sec=30)
        d = res.get("data") or {}
        st = str(d.get("status") or "").upper()
        if st in ("COMPLETED", "SAVED_TO_R2", "SUCCEEDED", "SUCCESS"):
            url = ""
            for k in (
                "video_url_r2", "video_url", "upsample_video_url_veo3",
                "video_url_provider", "video_url_fal", "video_url_volcano",
                "video_url_veo3", "video_url_sora", "video_url_ali", "video_url_pixverse",
            ):
                v = d.get(k)
                if isinstance(v, str) and v.startswith("http"):
                    url = v
                    break
            self._task_meta.pop(task_id, None)
            if not url:
                return {"status": "failed", "error": "Генерация видео завершилась без итогового файла."}
            return {"status": "succeeded", "progress": 100, "video_url": url, "videoUrl": url, "url": url}
        if st in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
            self._task_meta.pop(task_id, None)
            return {"status": "failed", "error": _sanitize_error(str(d.get("error_message") or d.get("error") or "Генерация видео не удалась."))}

        dur = float(meta.get("duration") or 5)
        est = min(95, 8 + int((elapsed / max(80.0, dur * 12.0)) * 85))
        return {
            "status": "queued" if st in ("SUBMITTED", "PENDING", "IN_QUEUE", "QUEUED") else "running",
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
        connector = aiohttp.TCPConnector(ssl=_make_ssl_context())
        async with aiohttp.ClientSession(connector=connector) as s:
            async with s.get(self.get_full_url(url), timeout=aiohttp.ClientTimeout(total=240)) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Ошибка скачивания видео (HTTP {resp.status}).")
                return await resp.read()

    async def download_image(self, url: str) -> bytes:
        connector = aiohttp.TCPConnector(ssl=_make_ssl_context())
        async with aiohttp.ClientSession(connector=connector) as s:
            async with s.get(self.get_full_url(url), timeout=aiohttp.ClientTimeout(total=120)) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Ошибка скачивания изображения (HTTP {resp.status}).")
                return await resp.read()

    async def download_audio(self, url: str) -> bytes:
        return await self.download_video(url)

    async def download_media(self, url: str) -> bytes:
        return await self.download_video(url)
