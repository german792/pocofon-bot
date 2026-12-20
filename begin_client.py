import asyncio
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

# Default verified Next.js Server Action hashes (auto-refreshed if site redeploys)
_DEFAULT_ACTIONS: Dict[str, str] = {
    "requestAssetUploadUrlAction": "40e90bc78ad851ea13860c47333723cb887e784b15",
    "completeAssetUploadAction": "4095b33e7bf4d4402fa7cd05a94598d1e9ff36128b",
    "estimateGenerationAction": "7e92a1baae1fabac26f33a26d9ca59f10840c520cb",
    "createImageGenerationAction": "40cb3f80fbc5ccc041545f2ed0833776bcdcfcbd6f",
    "createVideoGenerationAction": "4071a764ac541669b47438a30277f4be1d75d6c3e1",
    "requestAssetDownloadUrlAction": "4013b34cf850a03395b17add6642384eb8910b85db",
}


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
    """Ensure audio bytes are MP3 or WAV (BeginStudio models accept audio/mpeg & audio/wav)."""
    if not data:
        return data, "audio/mpeg", "mp3"
    # Already WAV?
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return data, "audio/wav", "wav"
    # Already MP3 (ID3 tag or MPEG frame sync)?
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return data, "audio/mpeg", "mp3"
    # Convert OGG/Opus/M4A/etc. to MP3 via ffmpeg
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


def _parse_flight_response(text: str) -> Optional[Dict[str, Any]]:
    """Parse Next.js RSC Flight action response lines (`0:...`, `1:{...}`)."""
    fallback: Optional[Dict[str, Any]] = None
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        idx, rest = line.split(":", 1)
        idx_s = idx.strip()
        if idx_s == "1":
            try:
                obj = json.loads(rest)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
        if rest.startswith("{"):
            try:
                obj = json.loads(rest)
                if isinstance(obj, dict) and ("ok" in obj or "data" in obj or "error" in obj):
                    fallback = obj
            except Exception:
                pass
    return fallback


def _sanitize_error_message(raw_msg: str, code: str = "") -> str:
    """Convert server error messages into clean Russian messages without leaking provider details."""
    low = (raw_msg or "").lower()
    code_u = (code or "").upper()
    if code_u in ("UNAUTHENTICATED", "INVALID_CREDENTIALS", "SESSION_EXPIRED") or "no active session" in low:
        return "Сессия сервера генерации истекла. Попробуйте повторить через пару секунд."
    if code_u in ("INSUFFICIENT_CREDITS", "QUOTA_EXCEEDED") or "insufficient" in low or "credit" in low:
        return "На аккаунте сервера закончились кредиты. Сообщите администратору."
    if code_u == "REFERENCE_ASSET_TYPE_INVALID":
        return "Выбранная модель не поддерживает этот тип референса."
    if "duration" in low and ("too" in low or "must" in low or "exceed" in low or "invalid" in low):
        return "Недопустимая длительность видео или аудио-референса для этой модели."
    if "pixel" in low or "width" in low or "height" in low or "aspect" in low:
        return "Неподходящее разрешение или пропорции референса. Попробуйте другой файл."
    if "content" in low and ("policy" in low or "safety" in low or "moderat" in low or "nsfw" in low or "sensitive" in low):
        return "Запрос отклонён фильтром безопасности контента. Попробуйте изменить формулировку или референс."
    # Strip any domain/provider tokens
    cleaned = re.sub(r"https?://\S+", "", raw_msg or "").strip()
    cleaned = re.sub(r"\b(beginstudio|begin\.watch|byteplus|modelark|huaweicloud|obs)\b", "сервер", cleaned, flags=re.IGNORECASE)
    return cleaned[:240] if cleaned else "Не удалось выполнить генерацию. Попробуйте повторить."


class BeginStudioClient:
    """Async client for the secondary studio provider (all video & image models)."""

    def __init__(
        self,
        email: Optional[str] = None,
        password: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.base_url = (base_url or os.getenv("BEGIN_BASE_URL") or "https://poc.beginstudio.ai").rstrip("/")
        self.email = (email or os.getenv("BEGIN_EMAIL") or "").strip()
        self.password = (password or os.getenv("BEGIN_PASSWORD") or "").strip()
        self._session: Optional[aiohttp.ClientSession] = None
        self._logged_in: bool = False
        self._login_lock = asyncio.Lock()
        self._actions: Dict[str, str] = dict(_DEFAULT_ACTIONS)
        self._actions_refreshed_at: float = 0.0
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
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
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
            async with sess.get(f"{self.base_url}/api/csrf", timeout=aiohttp.ClientTimeout(total=20)) as r:
                cdata = await r.json()
                csrf = str(cdata.get("token") or "")
                if not csrf:
                    raise RuntimeError("Не удалось получить CSRF-токен авторизации.")
            async with sess.post(
                f"{self.base_url}/api/auth/login",
                headers={
                    "x-csrf-token": csrf,
                    "Content-Type": "application/json",
                    "Origin": self.base_url,
                    "Referer": f"{self.base_url}/?auth=login",
                },
                json={"email": self.email, "password": self.password},
                timeout=aiohttp.ClientTimeout(total=25),
            ) as r:
                txt = await r.text()
                try:
                    j = json.loads(txt)
                except Exception:
                    j = {}
                if r.status != 200 or not j.get("ok"):
                    err = j.get("error") or {}
                    logger.error(f"[studio] login failed HTTP {r.status}: {txt[:200]}")
                    raise RuntimeError(_sanitize_error_message(str(err.get("message") or f"HTTP {r.status}"), str(err.get("code") or "")))
                self._logged_in = True
                logger.info("[studio] authenticated successfully")

    async def _refresh_action_hashes(self) -> None:
        """Dynamically scrape current Next.js Server Action IDs if site redeployed."""
        now = time.time()
        if now - self._actions_refreshed_at < 60:
            return
        self._actions_refreshed_at = now
        sess = await self._get_session()
        chunks = set()
        for page in ("/app/video/new", "/app/image/new", "/app/library"):
            try:
                async with sess.get(f"{self.base_url}{page}", timeout=aiohttp.ClientTimeout(total=20)) as r:
                    html = await r.text()
                    for ch in re.findall(r'/_next/static/chunks/[^"\']+\.js', html):
                        chunks.add(ch)
            except Exception:
                pass
        updated = 0
        for ch in chunks:
            try:
                async with sess.get(f"{self.base_url}{ch}", timeout=aiohttp.ClientTimeout(total=20)) as r:
                    js = await r.text()
                    for h, name in re.findall(r'createServerReference\)\("([0-9a-f]+)"[^)]*"([^"]+)"\)', js):
                        if name in self._actions:
                            self._actions[name] = h
                            updated += 1
            except Exception:
                continue
        if updated:
            logger.info(f"[studio] refreshed {updated} server action IDs")

    async def _call_action(
        self,
        page: str,
        action_name: str,
        args: List[Any],
        timeout_sec: int = 60,
    ) -> Dict[str, Any]:
        await self._ensure_login()
        sess = await self._get_session()
        for attempt in range(1, 4):
            action_id = self._actions[action_name]
            headers = {
                "Accept": "text/x-component",
                "Content-Type": "text/plain;charset=UTF-8",
                "Next-Action": action_id,
                "Origin": self.base_url,
                "Referer": f"{self.base_url}{page}",
            }
            async with sess.post(
                f"{self.base_url}{page}",
                headers=headers,
                data=json.dumps(args),
                timeout=aiohttp.ClientTimeout(total=timeout_sec),
            ) as resp:
                txt = await resp.text()
                if resp.status == 401 and attempt < 3:
                    logger.warning(f"[studio] {action_name} HTTP 401, re-authenticating...")
                    await self._ensure_login(force=True)
                    continue
                if resp.status in (500, 502, 503, 504) and attempt < 3:
                    logger.warning(f"[studio] {action_name} HTTP {resp.status}, retrying...")
                    await asyncio.sleep(2 * attempt)
                    continue
                parsed = _parse_flight_response(txt)
                if parsed is None:
                    # Possibly stale Next-Action hash after site redeploy
                    if attempt == 1:
                        logger.warning(f"[studio] {action_name} returned non-flight (HTTP {resp.status}), refreshing action IDs...")
                        await self._refresh_action_hashes()
                        await self._ensure_login(force=True)
                        continue
                    raise RuntimeError(f"Сервер вернул некорректный ответ (HTTP {resp.status}).")
                if not parsed.get("ok"):
                    err = parsed.get("error") or {}
                    code = str(err.get("code") or "")
                    if code in ("UNAUTHENTICATED", "CSRF_INVALID") and attempt < 3:
                        await self._ensure_login(force=True)
                        continue
                    msg = str(err.get("message") or code or "Request failed")
                    raise RuntimeError(_sanitize_error_message(msg, code))
                return parsed
        raise RuntimeError("Сервер генерации временно недоступен. Попробуйте позже.")

    async def upload_asset(
        self,
        data: bytes,
        filename: str,
        mime_type: str,
        purpose: str,
    ) -> str:
        """Upload image/video/audio bytes via presigned URL and finalize the asset."""
        res = await self._call_action(
            "/app/video/new",
            "requestAssetUploadUrlAction",
            [{
                "fileName": filename,
                "mimeType": mime_type,
                "sizeBytes": len(data),
                "purpose": purpose,
            }],
            timeout_sec=45,
        )
        udata = res.get("data") or {}
        asset_id = str(udata.get("asset_id") or (udata.get("asset") or {}).get("id") or "")
        upload_url = str(udata.get("upload_url") or "")
        req_headers = dict(udata.get("required_headers") or {"Content-Type": mime_type})
        if not asset_id or not upload_url:
            raise RuntimeError("Сервер не выдал ссылку для загрузки референса.")

        # PUT raw bytes to object storage (separate clean request without session cookies)
        connector = aiohttp.TCPConnector(ssl=_make_ssl_context())
        async with aiohttp.ClientSession(connector=connector) as put_sess:
            async with put_sess.put(
                upload_url,
                data=data,
                headers=req_headers,
                timeout=aiohttp.ClientTimeout(total=180),
            ) as put_resp:
                if put_resp.status not in (200, 201, 204):
                    raise RuntimeError(f"Ошибка загрузки референса (HTTP {put_resp.status}).")

        await self._call_action(
            "/app/video/new",
            "completeAssetUploadAction",
            [asset_id],
            timeout_sec=45,
        )
        return asset_id

    async def _estimate_quote(
        self,
        page: str,
        model_id: str,
        parameters: Dict[str, Any],
        reference_assets: List[Dict[str, str]],
    ) -> str:
        res = await self._call_action(
            page,
            "estimateGenerationAction",
            [model_id, parameters, "$undefined", "$undefined", "$undefined", reference_assets],
            timeout_sec=45,
        )
        quote_id = str((res.get("data") or {}).get("quote_id") or "")
        if not quote_id:
            raise RuntimeError("Не удалось подготовить квоту генерации.")
        return quote_id

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "2K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        model_id = str(model_info.get("api_id") or "")
        if not model_id:
            raise RuntimeError("Не указан идентификатор модели.")

        raw_imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 0)
        reference_assets: List[Dict[str, str]] = []
        if raw_imgs and max_refs > 0:
            raw_imgs = raw_imgs[:max_refs]
            if status_cb:
                await status_cb(f"Загружаю референс-фото ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs):
                mime, ext = _detect_image_mime(img_b)
                aid = await self.upload_asset(img_b, f"ref_{idx + 1}.{ext}", mime, "reference_image")
                reference_assets.append({"asset_id": aid, "role": "reference_image"})

        allowed_sizes = list(model_info.get("resolutions") or ["2K", "4K"])
        req_sz = str(resolution or "").strip().upper()
        size = next((s for s in allowed_sizes if s.upper() == req_sz), str(model_info.get("default_resolution") or allowed_sizes[0]))

        parameters: Dict[str, Any] = {
            "size": size,
            "watermark": False,
        }
        if model_info.get("begin_output_format"):
            parameters["output_format"] = str(model_info["begin_output_format"])

        final_prompt = (prompt or "").strip() or "High quality cinematic image"
        if status_cb:
            await status_cb("Подготавливаю генерацию изображения...")
        quote_id = await self._estimate_quote("/app/image/new", model_id, parameters, reference_assets)

        if status_cb:
            await status_cb("Запускаю генерацию изображения...")
        res = await self._call_action(
            "/app/image/new",
            "createImageGenerationAction",
            [{
                "modelId": model_id,
                "prompt": final_prompt,
                "parameters": parameters,
                "referenceAssets": reference_assets,
                "quoteId": quote_id,
                "promptEnhancementMode": "OFF",
                "idempotencyKey": str(uuid.uuid4()),
            }],
            timeout_sec=60,
        )
        job_id = str((res.get("data") or {}).get("id") or "")
        if not job_id:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        self._task_meta[job_id] = {"media": "image", "created_at": time.time()}
        return job_id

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
        model_id = str(model_info.get("api_id") or "")
        if not model_id:
            raise RuntimeError("Не указан идентификатор модели.")

        is_omnihuman = bool(model_info.get("begin_omnihuman"))
        frames_only = bool(model_info.get("begin_frames_only"))
        max_img_refs = int(model_info.get("ref_limit") or 0)
        allow_video_ref = bool(model_info.get("video_ref"))
        allow_audio_ref = bool(model_info.get("audio_ref"))

        raw_imgs = [b for b in (ref_images or []) if b]
        reference_assets: List[Dict[str, str]] = []

        if is_omnihuman:
            if not raw_imgs:
                raise RuntimeError("Для OmniHuman 2.0 нужно прикрепить фото персонажа и аудио (голосовое/MP3/WAV, от 4 сек).")
            if not audio_bytes:
                raise RuntimeError("Для OmniHuman 2.0 нужно прикрепить аудио (голосовое сообщение или MP3/WAV, от 4 сек) вместе с фото.")
            if status_cb:
                await status_cb("Загружаю фото персонажа...")
            mime, ext = _detect_image_mime(raw_imgs[0])
            img_aid = await self.upload_asset(raw_imgs[0], f"avatar.{ext}", mime, "reference_image")
            reference_assets.append({"asset_id": img_aid, "role": "source_image"})

            if status_cb:
                await status_cb("Подготавливаю и загружаю аудио...")
            aud_b, aud_mime, aud_ext = await asyncio.to_thread(_ensure_mp3_audio_sync, audio_bytes)
            aud_aid = await self.upload_asset(aud_b, f"driving.{aud_ext}", aud_mime, "audio_asset")
            reference_assets.append({"asset_id": aud_aid, "role": "driving_audio"})

            parameters: Dict[str, Any] = {"watermark": False}
            page = "/app/human-studio/new"
        else:
            has_vid = bool(ref_video and allow_video_ref)
            has_aud = bool(audio_bytes and allow_audio_ref)
            use_frame_roles = False
            if raw_imgs and max_img_refs > 0:
                if frames_only:
                    use_frame_roles = True
                elif ref_mode == "frames" and not has_vid and not has_aud and len(raw_imgs) <= 2:
                    use_frame_roles = True

            if raw_imgs and max_img_refs > 0:
                use_imgs = raw_imgs[:2] if use_frame_roles else raw_imgs[:max_img_refs]
                if status_cb:
                    await status_cb(f"Загружаю фото-референс ({len(use_imgs)})...")
                for idx, img_b in enumerate(use_imgs):
                    mime, ext = _detect_image_mime(img_b)
                    aid = await self.upload_asset(img_b, f"ref_{idx + 1}.{ext}", mime, "reference_image")
                    if use_frame_roles:
                        role = "first_frame" if idx == 0 else "last_frame"
                    else:
                        role = "reference_image"
                    reference_assets.append({"asset_id": aid, "role": role})

            if has_vid and ref_video:
                if status_cb:
                    await status_cb("Загружаю видео-референс...")
                vid_aid = await self.upload_asset(ref_video, "ref_video.mp4", "video/mp4", "reference_video")
                reference_assets.append({"asset_id": vid_aid, "role": "reference_video"})

            if has_aud and audio_bytes:
                # Note: Seedance models require visual context when audio is attached (audio_requires_visual)
                if reference_assets or not model_info.get("begin_audio_requires_visual", True):
                    if status_cb:
                        await status_cb("Подготавливаю и загружаю аудио-референс...")
                    aud_b, aud_mime, aud_ext = await asyncio.to_thread(_ensure_mp3_audio_sync, audio_bytes)
                    aud_aid = await self.upload_asset(aud_b, f"ref_audio.{aud_ext}", aud_mime, "audio_asset")
                    reference_assets.append({"asset_id": aud_aid, "role": "reference_audio"})

            dmin = int(model_info.get("duration_min") or 4)
            dmax = int(model_info.get("duration_max") or 15)
            dur = max(dmin, min(dmax, int(duration or model_info.get("default_duration") or 5)))

            allowed_res = list(model_info.get("resolutions") or ["720p"])
            req_r = str(resolution or "").strip().lower()
            matched_r = next((r for r in allowed_res if r.lower() == req_r), str(model_info.get("default_resolution") or allowed_res[0]))

            allowed_ratios = list(model_info.get("ratios") or ["16:9", "9:16", "1:1", "adaptive"])
            req_ratio = "adaptive" if (str(ratio or "").lower() in ("auto", "adaptive") and "adaptive" in allowed_ratios) else ratio
            ar = req_ratio if req_ratio in allowed_ratios else str(model_info.get("default_ratio") or allowed_ratios[0])

            # When editing/referencing a video on Seedance 2.5, adaptive ratio avoids TaskTypeConstraint errors
            if has_vid and "adaptive" in allowed_ratios and model_info.get("begin_prefer_adaptive_on_video"):
                ar = "adaptive"

            parameters = {
                "duration": dur,
                "resolution": matched_r,
                "aspect_ratio": ar,
                "generate_audio": bool(generate_audio),
                "watermark": False,
            }
            if model_info.get("begin_has_fps"):
                parameters["fps"] = 24
            page = "/app/video/new"

        final_prompt = (prompt or "").strip()
        if not final_prompt and not is_omnihuman:
            final_prompt = "Cinematic smooth motion, high quality"

        if status_cb:
            await status_cb("Подготавливаю квоту генерации...")
        quote_id = await self._estimate_quote(page, model_id, parameters, reference_assets)

        if status_cb:
            await status_cb("Запускаю генерацию видео...")
        res = await self._call_action(
            page,
            "createVideoGenerationAction",
            [{
                "modelId": model_id,
                "prompt": final_prompt,
                "parameters": parameters,
                "referenceAssets": reference_assets,
                "quoteId": quote_id,
                "promptEnhancementMode": "OFF",
                "idempotencyKey": str(uuid.uuid4()),
            }],
            timeout_sec=60,
        )
        job_id = str((res.get("data") or {}).get("id") or "")
        if not job_id:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        self._task_meta[job_id] = {"media": "video", "created_at": time.time(), "duration": parameters.get("duration", 5)}
        return job_id

    async def _get_asset_download_url(self, job_id: str, asset_id: str) -> str:
        res = await self._call_action(
            f"/app/jobs/{job_id}",
            "requestAssetDownloadUrlAction",
            [asset_id],
            timeout_sec=45,
        )
        data = res.get("data") or {}
        if isinstance(data, dict):
            for key in ("download_url", "url", "preview_url"):
                v = data.get(key)
                if isinstance(v, str) and v.startswith("http"):
                    return v
            for v in data.values():
                if isinstance(v, str) and v.startswith("http"):
                    return v
        raise RuntimeError("Сервер не вернул ссылку для скачивания результата.")

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        await self._ensure_login()
        sess = await self._get_session()
        meta = self._task_meta.get(task_id) or {"media": "video", "created_at": time.time()}

        jdata: Dict[str, Any] = {}
        for attempt in range(1, 3):
            async with sess.get(
                f"{self.base_url}/api/jobs/{task_id}",
                timeout=aiohttp.ClientTimeout(total=30),
            ) as r:
                if r.status == 401 and attempt == 1:
                    await self._ensure_login(force=True)
                    continue
                txt = await r.text()
                try:
                    parsed = json.loads(txt)
                except Exception:
                    parsed = {}
                if r.status >= 400 or not parsed.get("ok"):
                    err = parsed.get("error") or {}
                    return {
                        "status": "failed",
                        "error": _sanitize_error_message(str(err.get("message") or f"HTTP {r.status}"), str(err.get("code") or "")),
                    }
                jdata = parsed.get("data") or {}
                break

        st = str(jdata.get("status") or "").upper()
        srv_prog = int(jdata.get("progress") or 0)

        if st in ("COMPLETED", "SUCCEEDED", "DONE"):
            result = jdata.get("result") or {}
            out_ids: List[str] = []
            for cand in (result.get("asset_ids"), jdata.get("output_asset_ids"), jdata.get("asset_ids")):
                if isinstance(cand, list):
                    out_ids = [str(x).strip() for x in cand if isinstance(x, str) and x.strip()]
                    if out_ids:
                        break
            if not out_ids:
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": "Генерация завершилась без итогового файла."}
            dl_url = await self._get_asset_download_url(task_id, out_ids[0])
            self._task_meta.pop(task_id, None)
            if meta.get("media") == "image":
                return {
                    "status": "succeeded",
                    "progress": 100,
                    "image_url": dl_url,
                    "imageUrl": dl_url,
                    "url": dl_url,
                }
            return {
                "status": "succeeded",
                "progress": 100,
                "video_url": dl_url,
                "videoUrl": dl_url,
                "url": dl_url,
            }

        if st in ("FAILED", "ERROR", "CANCELED", "CANCELLED"):
            self._task_meta.pop(task_id, None)
            err_msg = str(jdata.get("error_message") or jdata.get("error_code") or "Генерация не удалась.")
            return {
                "status": "failed",
                "error": _sanitize_error_message(err_msg, str(jdata.get("error_code") or "")),
            }

        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))
        if meta.get("media") == "image":
            est = min(94, 12 + int((elapsed / 20.0) * 80))
        else:
            dur = float(meta.get("duration") or 5)
            est = min(94, 8 + int((elapsed / max(60.0, dur * 10.0)) * 84))
        return {
            "status": "queued" if st == "QUEUED" else "running",
            "progress": max(srv_prog, est),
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

    async def download_media(self, url: str) -> bytes:
        return await self.download_video(url)

    async def download_audio(self, url: str) -> bytes:
        return await self.download_video(url)
