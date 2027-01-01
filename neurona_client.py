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
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiohttp

try:
    import certifi
except Exception:
    certifi = None  # type: ignore

logger = logging.getLogger(__name__)

RATIO_TO_FLUX_SIZE: Dict[str, Tuple[int, int]] = {
    "21:9": (1568, 672),
    "16:9": (1344, 768),
    "4:3": (1152, 896),
    "1:1": (1024, 1024),
    "3:4": (896, 1152),
    "9:16": (768, 1344),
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
    return "image/jpeg", "jpg"


def _probe_video_sync(data: bytes) -> Dict[str, Any]:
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
                    "-show_entries", "format=duration:stream=width,height,codec_type,r_frame_rate",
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
                    rfr = str(st.get("r_frame_rate") or "")
                    if "/" in rfr:
                        num, den = rfr.split("/", 1)
                        if float(den or 1) > 0:
                            info["fps"] = float(num) / float(den)
                    break
        except Exception:
            pass
    return info


def _prepare_video_ref_sync(
    data: bytes,
    min_side: int = 720,
    max_side: int = 1920,
    max_duration: float = 30.0,
    min_duration: float = 3.0,
) -> Tuple[bytes, Dict[str, Any]]:
    """Normalize reference video: MP4 H.264/AAC, 720..1920px, 24..60fps, 3..30s."""
    if not data:
        return data, {}
    meta = _probe_video_sync(data)
    w = int(meta.get("width") or 0)
    h = int(meta.get("height") or 0)
    dur = float(meta.get("duration") or 0.0)
    fps = float(meta.get("fps") or 24.0)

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
        if min(target_w, target_h) < min_side:
            if target_w <= target_h:
                target_w = min_side + (min_side % 2)
            else:
                target_h = min_side + (min_side % 2)

    needs_trim = dur > max_duration + 0.05
    needs_fps = fps < 23.5 or fps > 60.5
    needs_size = len(data) > 250 * 1024 * 1024
    if not needs_scale and not needs_trim and not needs_fps and not needs_size and w > 0 and h > 0:
        return data, meta

    with tempfile.TemporaryDirectory() as td:
        in_p = os.path.join(td, "in.mp4")
        out_p = os.path.join(td, "out.mp4")
        with open(in_p, "wb") as f:
            f.write(data)
        cmd = ["ffmpeg", "-y", "-i", in_p]
        if needs_trim:
            cmd += ["-t", f"{max_duration:.2f}"]
        vfilters = []
        if needs_scale and target_w > 0 and target_h > 0:
            vfilters.append(f"scale={target_w}:{target_h}:flags=lanczos")
        if vfilters:
            cmd += ["-vf", ",".join(vfilters)]
        if needs_fps:
            cmd += ["-r", "24"]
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
                out_meta = _probe_video_sync(out_bytes)
                return out_bytes, (out_meta or meta)
        except Exception as e:
            logger.warning(f"[studio] video ref normalization failed: {e}")
    return data, meta


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if any(k in low for k in ("401", "403", "unauthorized", "access_token")):
        return "Сессия на сервере генерации истекла. Попробуйте повторить запрос."
    if any(k in low for k in ("402", "insufficient", "not enough", "balance", "credit")):
        return "На аккаунте сервера недостаточно кредитов для этой модели. Попробуйте другую модель."
    if any(k in low for k in ("nsfw", "moderation", "safety", "policy", "sensitive", "prohibited", "blocked", "violation")):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(art-neurona(?:\.com)?|test\.art-neurona\.com|api\.art-neurona\.com|neurona|fal\.ai|bfl|stand@local)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


class NeuronaClient:
    """Self-authenticating async client for Seedance 2.5, Kling v4, Kling 3.0 Omni, and FLUX models."""

    def __init__(
        self,
        access_token: Optional[str] = None,
        stand_origin: Optional[str] = None,
        api_base: Optional[str] = None,
    ):
        self.stand_origin = (stand_origin or os.getenv("NEURONA_STAND_ORIGIN") or "https://test.art-neurona.com").rstrip("/")
        self.api_base = (api_base or os.getenv("NEURONA_API_BASE") or "https://api.art-neurona.com").rstrip("/")
        self.access_token = (access_token or os.getenv("NEURONA_ACCESS_TOKEN") or "").strip().strip("'\"")
        if self.access_token.startswith("accessToken="):
            self.access_token = self.access_token.split("=", 1)[1].split(";", 1)[0].strip()
        self._token_fetched_at: float = time.time() if self.access_token else 0.0
        self._auth_lock = asyncio.Lock()
        self._session: Optional[aiohttp.ClientSession] = None
        self._upload_cache: Dict[str, Tuple[str, float]] = {}

    def update_token(self, token: str) -> None:
        t = (token or "").strip().strip("'\"")
        if "accessToken=" in t:
            t = t.split("accessToken=", 1)[1].split(";", 1)[0].strip()
        self.access_token = t
        self._token_fetched_at = time.time() if t else 0.0

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            connector = aiohttp.TCPConnector(limit=32, ssl=_make_ssl_context())
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
            self._session = None

    async def _ensure_auth(self, force: bool = False) -> str:
        # Refresh automatically if missing or older than 12 hours
        if not force and self.access_token and (time.time() - self._token_fetched_at) < 43200:
            return self.access_token
        async with self._auth_lock:
            if not force and self.access_token and (time.time() - self._token_fetched_at) < 43200:
                return self.access_token
            sess = await self._get_session()
            for path in ("/api/fal-balance", "/"):
                try:
                    async with sess.get(
                        f"{self.stand_origin}{path}",
                        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
                        timeout=aiohttp.ClientTimeout(total=20),
                    ) as resp:
                        for sc in resp.headers.getall("Set-Cookie", []):
                            m = re.search(r"accessToken=([^;\s]+)", sc)
                            if m:
                                self.access_token = m.group(1).strip()
                                self._token_fetched_at = time.time()
                                logger.info("[studio] auto-acquired fresh session cookie.")
                                return self.access_token
                except Exception as e:
                    logger.warning(f"[studio] auto-auth via {path} failed: {e}")
            if not self.access_token:
                raise RuntimeError("Не удалось авторизоваться на сервере генерации.")
            return self.access_token

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdr = {
            "Cookie": f"accessToken={self.access_token}",
            "Origin": self.stand_origin,
            "Referer": f"{self.stand_origin}/",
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
        await self._ensure_auth()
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
                async with sess.request(method, f"{self.api_base}{path}", **kwargs) as resp:
                    last_status = resp.status
                    txt = await resp.text()
                    if resp.status in (401, 403) and attempt == 1:
                        await self._ensure_auth(force=True)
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
                    if resp.status >= 400:
                        msg = (data.get("message") or data.get("error") or f"HTTP {resp.status}") if isinstance(data, dict) else str(data)
                        if isinstance(msg, list):
                            msg = "; ".join(str(x) for x in msg)
                        raise RuntimeError(_sanitize_error(f"{resp.status}: {msg}"))
                    return data if isinstance(data, dict) else {"data": data}
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[studio] {method} {path} network error (attempt {attempt}/4): {net_err}")
                if attempt < 4:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}).")

    async def upload_media(self, data: bytes, filename: str, content_type: str, is_video: bool = False) -> str:
        await self._ensure_auth()
        # Server cleans up temporary uploads quickly (~2-3 min), so only reuse within 20s.
        cache_key = f"{'vid' if is_video else 'img'}:{hashlib.sha256(data).hexdigest()}"
        cached = self._upload_cache.get(cache_key)
        if cached and isinstance(cached, tuple) and (time.monotonic() - cached[1]) < 20.0:
            return cached[0]

        endpoint = "/generation/upload-video" if is_video else "/generation/upload"
        sess = await self._get_session()
        last_err = ""
        for attempt in range(1, 4):
            form = aiohttp.FormData()
            form.add_field("file", data, filename=filename, content_type=content_type)
            try:
                async with sess.post(
                    f"{self.api_base}{endpoint}",
                    data=form,
                    headers=self._headers(),
                    timeout=aiohttp.ClientTimeout(total=150),
                ) as resp:
                    if resp.status in (401, 403) and attempt == 1:
                        await self._ensure_auth(force=True)
                        continue
                    j = await resp.json(content_type=None)
                    if resp.status in (200, 201) and isinstance(j, dict) and j.get("url"):
                        url = str(j["url"]).strip()
                        if len(self._upload_cache) >= 250:
                            self._upload_cache.pop(next(iter(self._upload_cache)))
                        self._upload_cache[cache_key] = (url, time.monotonic())
                        return url
                    last_err = str((j or {}).get("message") or f"HTTP {resp.status}")
            except Exception as e:
                last_err = str(e)
            if attempt < 3:
                await asyncio.sleep(1.5 * attempt)
        raise RuntimeError(_sanitize_error(f"Ошибка загрузки файла-референса: {last_err}"))

    async def upload_images_parallel(
        self,
        images: List[bytes],
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
        max_concurrency: int = 8,
    ) -> List[str]:
        total = len(images)
        if total == 0:
            return []
        if status_cb:
            await status_cb(f"Загружаю фото-референсы (0/{total})..." if total > 1 else "Загружаю фото-референс...")
        sem = asyncio.Semaphore(max(1, min(max_concurrency, total)))
        done = 0
        last_ts = time.monotonic()

        async def _one(idx: int, img_b: bytes) -> str:
            nonlocal done, last_ts
            mime, ext = _detect_image_mime(img_b)
            async with sem:
                u = await self.upload_media(img_b, f"ref_{idx + 1}.{ext}", mime, is_video=False)
            done += 1
            if status_cb and total > 1:
                now = time.monotonic()
                if done == total or (now - last_ts) >= 0.9:
                    last_ts = now
                    try:
                        await status_cb(f"Загружаю фото-референсы ({done}/{total})...")
                    except Exception:
                        pass
            return u

        return list(await asyncio.gather(*(_one(i, b) for i, b in enumerate(images))))

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        endpoint = str(model_info.get("neurona_endpoint") or "/generation/flux-3-image")
        api_id = str(model_info.get("api_id") or "flux-3-image")
        prompt_clean = (prompt or "").strip() or "High quality detailed image"
        raw_imgs = [b for b in (ref_images or []) if b]
        ref_limit = int(model_info.get("ref_limit") or 0)
        b64_imgs = [base64.b64encode(b).decode("ascii") for b in raw_imgs[:ref_limit]] if ref_limit > 0 else []

        req_ar = str(ratio or "").strip()
        ar_val = None if (not req_ar or req_ar.lower() in ("auto", "adaptive")) else req_ar
        tool = "avatars" if b64_imgs else "realism"

        if endpoint == "/generation/flux-3-image":
            res_map = {"768": "768sq", "768sq": "768sq", "1k": "1k", "1.5k": "1.5k", "2k": "2k", "4k": "4k"}
            res_val = res_map.get(str(resolution or "1k").strip().lower(), "1k")
            body: Dict[str, Any] = {
                "tool": tool,
                "prompt": prompt_clean[:3000],
                "images": b64_imgs,
                "resolution": res_val,
            }
            if ar_val:
                body["aspect_ratio"] = ar_val

        elif endpoint == "/generation/flux-2":
            body = {
                "tool": tool,
                "model": api_id,
                "prompt": prompt_clean[:3000],
                "output_format": "jpeg",
                "images": b64_imgs,
            }
            if ar_val and ar_val in RATIO_TO_FLUX_SIZE:
                w, h = RATIO_TO_FLUX_SIZE[ar_val]
                body["width"] = w
                body["height"] = h
            if api_id == "flux-2-flex":
                body["steps"] = 50
                body["guidance"] = 5

        elif endpoint == "/generation/flux-kontext":
            body = {
                "tool": tool,
                "model": api_id,
                "prompt": prompt_clean[:3000],
                "output_format": "jpeg",
                "images": b64_imgs,
            }
            if ar_val:
                body["aspect_ratio"] = ar_val

        else:  # /generation/flux-pro
            body = {
                "tool": "realism",
                "prompt": prompt_clean[:3000],
                "output_format": "jpeg",
            }
            if ar_val and ar_val in RATIO_TO_FLUX_SIZE:
                w, h = RATIO_TO_FLUX_SIZE[ar_val]
                body["width"] = w
                body["height"] = h

        if status_cb:
            await status_cb(f"Запускаю генерацию ({model_info.get('name', 'фото')})...")
        res = await self._api_json("POST", endpoint, body, timeout_sec=60)
        gid = res.get("generationId") or res.get("id")
        if not gid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        return str(gid)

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
        endpoint = str(model_info.get("neurona_endpoint") or "/generation/seedance")
        prompt_clean = (prompt or "").strip() or "Cinematic smooth motion, high quality"
        raw_imgs = [b for b in (ref_images or []) if b]
        ref_limit = int(model_info.get("ref_limit") or 10)

        # --- 1. SEEDANCE 2.5 (T2V / I2V / Multi-Ref / Editing / Extension) ---
        if endpoint == "/generation/seedance":
            task_mode = str(model_info.get("neurona_task") or "reference")
            if task_mode in ("editing", "extension") and not ref_video:
                raise RuntimeError(f"Для режима {model_info.get('name', 'Seedance 2.5')} необходимо прикрепить видео-референс.")

            vid_url: Optional[str] = None
            if ref_video:
                if status_cb:
                    await status_cb("Подготавливаю и загружаю видео-референс...")
                norm_v, _ = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 720, 1920, 30.0)
                vid_url = await self.upload_media(norm_v, "ref_video.mp4", "video/mp4", is_video=True)

            # Seedance takes full data URL strings in `images` (up to 10)
            data_urls: List[str] = []
            for b in raw_imgs[:ref_limit]:
                mime, _ = _detect_image_mime(b)
                data_urls.append(f"data:{mime};base64,{base64.b64encode(b).decode('ascii')}")

            res_low = str(resolution or "720p").strip().lower()
            if res_low not in ("480p", "720p", "1080p", "4k"):
                res_low = "720p"

            req_ar = str(ratio or "auto").strip()
            ar_val = "auto" if (task_mode in ("editing", "extension") or req_ar.lower() in ("auto", "adaptive", "")) else req_ar
            dur_val = 0 if task_mode == "editing" else max(4, min(30, int(duration or 5)))

            body: Dict[str, Any] = {
                "tool": "face-swap-video",
                "prompt": prompt_clean[:5000],
                "images": data_urls,
                "task": task_mode,
                "resolution": res_low,
                "aspect_ratio": ar_val,
                "duration": dur_val,
                "generate_audio": bool(generate_audio),
            }
            if vid_url:
                body["video_url"] = vid_url

            if status_cb:
                await status_cb(f"Запускаю генерацию ({model_info.get('name', 'Seedance 2.5')})...")
            res = await self._api_json("POST", endpoint, body, timeout_sec=60)
            gid = res.get("generationId") or res.get("id")
            if not gid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            return str(gid)

        # --- 2. KLING v4 V2V EDIT (/generation/kling-fal) ---
        if endpoint == "/generation/kling-fal":
            if not ref_video:
                raise RuntimeError("Для Kling v4 V2V необходимо прикрепить исходное видео (можно вместе с фото-референсами до 10 шт.).")

            use_imgs = raw_imgs[:ref_limit]

            async def _up_v() -> str:
                if status_cb and not use_imgs:
                    await status_cb("Подготавливаю и загружаю исходное видео...")
                nv, _ = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 720, 1920, 30.0)
                return await self.upload_media(nv, "ref_video.mp4", "video/mp4", is_video=True)

            async def _up_i() -> List[str]:
                return await self.upload_images_parallel(use_imgs, status_cb=status_cb) if use_imgs else []

            vid_url, img_urls = await asyncio.gather(_up_v(), _up_i())

            res_low = str(resolution or "1080p").strip().lower()
            if res_low not in ("720p", "1080p", "4k"):
                res_low = "1080p"

            req_ar = str(ratio or "").strip()
            body = {
                "tool": "face-swap-video",
                "prompt": prompt_clean[:25000],
                "video_url": vid_url,
                "images": img_urls,
                "resolution": res_low,
                "keep_audio": bool(generate_audio),
                "hdr": False,
            }
            if req_ar and req_ar.lower() not in ("auto", "adaptive"):
                body["aspect_ratio"] = req_ar
            if duration and int(duration) >= 3:
                body["duration"] = max(3, min(30, int(duration)))

            if status_cb:
                await status_cb("Запускаю редактирование видео (Kling v4)...")
            res = await self._api_json("POST", endpoint, body, timeout_sec=60)
            gid = res.get("generationId") or res.get("id")
            if not gid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            return str(gid)

        # --- 3. KLING 3.0 OMNI (/generation/kling-omni) ---
        if endpoint == "/generation/kling-omni":
            if not ref_video:
                raise RuntimeError("Для Kling 3.0 Omni необходимо прикрепить исходное видео (можно вместе с 1–4 фото-референсами).")

            if status_cb:
                await status_cb("Подготавливаю и загружаю исходное видео...")
            norm_v, _ = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 720, 1920, 15.0)
            vid_url = await self.upload_media(norm_v, "ref_video.mp4", "video/mp4", is_video=True)

            video_role = str(model_info.get("neurona_video_role") or "base_video")
            img_entries = [
                {"id": f"image{idx + 1}", "url": base64.b64encode(b).decode("ascii")}
                for idx, b in enumerate(raw_imgs[:4])
            ]
            res_low = str(resolution or "720p").strip().lower()
            if res_low not in ("720p", "1080p", "4k"):
                res_low = "720p"

            body = {
                "tool": "face-swap-video",
                "prompt": prompt_clean[:3072],
                "video_url": vid_url,
                "video_role": video_role,
                "images": img_entries,
                "resolution": res_low,
                "audio": ("original" if (video_role == "base_video" and generate_audio) else "off"),
                "multi_shot": False,
                "watermark": False,
            }
            if video_role == "feature_video":
                body["duration"] = max(3, min(15, int(duration or 5)))

            if status_cb:
                await status_cb("Запускаю генерацию (Kling 3.0 Omni)...")
            res = await self._api_json("POST", endpoint, body, timeout_sec=60)
            gid = res.get("generationId") or res.get("id")
            if not gid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            return str(gid)

        # --- 4. FLUX 3 VIDEO (/generation/flux-3-video) ---
        res_map = {"720p": "hd", "hd": "hd", "1080p": "fhd", "fhd": "fhd", "2k": "qhd", "qhd": "qhd", "4k": "uhd", "uhd": "uhd"}
        res_val = res_map.get(str(resolution or "720p").strip().lower(), "hd")
        dur_val = max(5, min(20, int(duration or 5)))
        req_ar = str(ratio or "").strip()

        body = {
            "tool": "avatars" if raw_imgs else "realism",
            "prompt": prompt_clean[:3000],
            "duration": dur_val,
            "resolution": res_val,
            "generate_audio": bool(generate_audio),
        }
        if req_ar and req_ar.lower() not in ("auto", "adaptive"):
            body["aspect_ratio"] = req_ar
        if raw_imgs:
            body["input_image"] = base64.b64encode(raw_imgs[0]).decode("ascii")
        if len(raw_imgs) >= 2:
            body["input_image_2"] = base64.b64encode(raw_imgs[1]).decode("ascii")

        if status_cb:
            await status_cb("Запускаю генерацию (FLUX 3 Video)...")
        res = await self._api_json("POST", endpoint, body, timeout_sec=60)
        gid = res.get("generationId") or res.get("id")
        if not gid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        return str(gid)

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        gid = str(task_id or "").strip()
        d = await self._api_json("GET", f"/generation/{gid}", timeout_sec=30)
        st = str(d.get("status") or "").strip().upper()
        result_url = str(d.get("resultUrl") or d.get("url") or "").strip()

        if st == "DONE":
            if result_url:
                full = self.get_full_url(result_url)
                is_img = bool(re.search(r"\.(png|jpe?g|webp|gif)(?:\?|$)", full, re.I))
                if is_img:
                    return {"status": "succeeded", "imageUrl": full, "progress": 100}
                return {"status": "succeeded", "videoUrl": full, "imageUrl": full, "progress": 100}
            return {"status": "failed", "error": "Сервер завершил задачу, но не вернул файл."}

        if st in ("IS_SERVER_ERROR", "FAILED", "ERROR", "CANCELED", "CANCELLED"):
            raw_err = d.get("error") or d.get("message") or "Ошибка генерации на сервере (возможно, для этой модели закончились кредиты на стенде)."
            return {"status": "failed", "error": _sanitize_error(str(raw_err))}

        if st in ("PROCESSING", "IN_PROGRESS", "RUNNING"):
            return {"status": "processing", "progress": 45}
        return {"status": "queued", "progress": 15}

    def get_full_url(self, url: str) -> str:
        s = str(url or "").strip()
        if s.startswith("http://") or s.startswith("https://") or s.startswith("file://"):
            return s
        return f"{self.api_base}/{s.lstrip('/')}"

    async def download_media(self, url: str) -> bytes:
        full_url = self.get_full_url(url)
        await self._ensure_auth()
        sess = await self._get_session()
        hdrs = self._headers() if full_url.startswith(self.api_base) else {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
        }
        last_err = ""
        for attempt in range(1, 5):
            try:
                async with sess.get(full_url, headers=hdrs, timeout=aiohttp.ClientTimeout(total=180)) as resp:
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
