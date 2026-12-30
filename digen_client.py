import asyncio
import hashlib
import json
import logging
import math
import os
import re
import ssl
import subprocess
import tempfile
import time
import urllib.parse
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
    """Normalize reference video (MP4 H.264/AAC, 2-15s, <=50MB)."""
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
    needs_size = len(data) > 45 * 1024 * 1024
    if not needs_scale and not needs_trim and not needs_size and w > 0 and h > 0:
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
            "-c:v", "libx264", "-preset", "fast", "-crf", "23", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            out_p,
        ]
        try:
            subprocess.run(
                cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90
            )
            if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                with open(out_p, "rb") as f:
                    out_bytes = f.read()
                out_meta = _probe_media_sync(out_bytes, "mp4")
                return out_bytes, (out_meta or meta)
        except Exception as e:
            logger.warning(f"[studio] video ref normalization failed: {e}")
    return data, meta


def _prepare_audio_ref_sync(data: bytes, max_duration: float = 15.0) -> Tuple[bytes, float]:
    """Convert any audio bytes (ogg/opus/m4a/wav/mp3) to clean MP3 within max_duration."""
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
                dur = float(meta.get("duration") or 5.0)
                return out_bytes, max(1.0, dur)
        except Exception as e:
            logger.warning(f"[studio] audio ref conversion failed: {e}")
    meta = _probe_media_sync(data, "mp3")
    return data, max(1.0, float(meta.get("duration") or 5.0))


def _extract_first_frame_sync(video_bytes: bytes) -> Optional[bytes]:
    if not video_bytes:
        return None
    with tempfile.TemporaryDirectory() as td:
        in_p = os.path.join(td, "in.mp4")
        out_p = os.path.join(td, "frame.jpg")
        with open(in_p, "wb") as f:
            f.write(video_bytes)
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", in_p, "-frames:v", "1", "-q:v", "2", out_p],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
            )
            if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                return open(out_p, "rb").read()
        except Exception:
            pass
    return None


def _extract_audio_from_video_sync(video_bytes: bytes, max_duration: float = 15.0) -> Optional[Tuple[bytes, float]]:
    if not video_bytes:
        return None
    with tempfile.TemporaryDirectory() as td:
        in_p = os.path.join(td, "in.mp4")
        out_p = os.path.join(td, "audio.mp3")
        with open(in_p, "wb") as f:
            f.write(video_bytes)
        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", in_p, "-t", f"{max_duration:.2f}",
                    "-vn", "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", out_p,
                ],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
            )
            if os.path.exists(out_p) and os.path.getsize(out_p) > 0:
                out_bytes = open(out_p, "rb").read()
                meta = _probe_media_sync(out_bytes, "mp3")
                return out_bytes, max(1.0, float(meta.get("duration") or 5.0))
        except Exception:
            pass
    return None


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if any(k in low for k in ("4006", "token invalid", "unauthorized", "not login", "token expired")):
        return "Токен авторизации на сервере генерации истёк. Администратор может обновить его через /token."
    if any(k in low for k in ("insufficient", "not enough credit", "balance", "credit")):
        return "На аккаунте сервера недостаточно кредитов. Сообщите администратору."
    if any(k in low for k in ("nsfw", "moderation", "safety", "policy", "sensitive", "prohibited", "blocked", "violation")):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(digen|d\.digen\.ai|test\.api\.digen\.ai|api\.digen\.ai|digen-admin|lyart|wasabisys|airwallex|cloudfront|amazonaws|rm2-asset|digen-asset)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


def _compute_image_dims(ratio: str, resolution: str, area_override: Optional[int] = None, max_side_override: Optional[int] = None) -> Tuple[int, int]:
    """Compute (width, height) aligned to 16px matching aspect ratio and resolution tier."""
    res_key = str(resolution or "1K").strip().upper()
    area_map = {
        "1K": (1048576, 1024),
        "1.5K": (1763584, 1328),
        "2K": (4194304, 2048),
        "3K": (9437184, 3072),
        "4K": (8294400, 3840),
        "8K": (33177600, 7680),
    }
    area, max_side = area_map.get(res_key, (1048576, 1024))
    if area_override:
        area = int(area_override)
    if max_side_override:
        max_side = int(max_side_override)

    rw, rh = 1.0, 1.0
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)", str(ratio or "1:1").strip())
    if m:
        rw, rh = max(0.1, float(m.group(1))), max(0.1, float(m.group(2)))

    aspect = rw / rh
    w = math.sqrt(area * aspect)
    h = math.sqrt(area / aspect)
    if max(w, h) > max_side:
        scale = max_side / max(w, h)
        w *= scale
        h *= scale
    wi = max(256, int(round(w / 16.0)) * 16)
    hi = max(256, int(round(h / 16.0)) * 16)
    return wi, hi


def _ratio_to_orientation(ratio: str) -> str:
    r = str(ratio or "9:16").strip().lower()
    if r in ("auto", "adaptive"):
        return "portrait"
    m = re.fullmatch(r"(\d+)\s*:\s*(\d+)", r)
    if m:
        rw, rh = int(m.group(1)), int(m.group(2))
        if rw > rh:
            return "landscape"
        if rw < rh:
            return "portrait"
        return "portrait"
    return "portrait"


def _pick_best_url(*candidates: Any) -> str:
    """Return the first non-empty HTTP(S) URL from candidates."""
    for c in candidates:
        s = str(c or "").strip()
        if s.startswith("http://") or s.startswith("https://"):
            return s
    return ""


class DigenClient:
    """Async multi-model client for video, play modes, video tools, image, and voice generation."""

    def __init__(
        self,
        token: Optional[str] = None,
        api_base: Optional[str] = None,
        public_config_base: Optional[str] = None,
    ):
        self.api_base = (api_base or os.getenv("DIGEN_API_BASE") or "https://test.api.digen.ai").rstrip("/")
        self.public_config_base = (
            public_config_base
            or os.getenv("DIGEN_PUBLIC_CONFIG_BASE")
            or "https://digen-admin-lyart.vercel.app/api/public"
        ).rstrip("/")
        self.origin = "https://d.digen.ai"
        self.device_id = uuid.uuid5(uuid.NAMESPACE_DNS, "poco-ai-studio-device").hex
        self.token = self._clean_token(token or os.getenv("DIGEN_TOKEN") or "")
        self._session: Optional[aiohttp.ClientSession] = None
        self._upload_session: Optional[aiohttp.ClientSession] = None
        self._catalog_lock = asyncio.Lock()
        self._video_catalog_by_scene: Dict[str, Dict[str, Any]] = {}
        self._video_catalog_by_name: Dict[str, Dict[str, Any]] = {}
        self._image_catalog_by_val: Dict[str, Dict[str, Any]] = {}
        self._catalog_loaded_at: float = 0.0
        self._img_upload_cache: Dict[str, Dict[str, Any]] = {}
        self._media_upload_cache: Dict[str, Dict[str, Any]] = {}
        self._task_meta: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _clean_token(raw: str) -> str:
        t = (raw or "").strip().strip("'\"")
        if "%" in t:
            try:
                t = urllib.parse.unquote(t)
            except Exception:
                pass
        return t.strip()

    def update_token(self, token: str) -> None:
        self.token = self._clean_token(token)
        self._img_upload_cache.clear()
        self._media_upload_cache.clear()

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdr = {
            "Digen-Token": self.token,
            "Digen-Language": "en",
            "Digen-SessionID": str(uuid.uuid4()),
            "Digen-DeviceID": self.device_id,
            "Origin": self.origin,
            "Referer": f"{self.origin}/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        }
        if extra:
            hdr.update(extra)
        return hdr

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

    async def _api_json(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 60,
    ) -> Dict[str, Any]:
        if not self.token:
            raise RuntimeError("Токен сервера генерации не настроен.")
        sess = await self._get_session()
        last_status = 0
        for attempt in range(1, 5):
            headers = self._headers({"Accept": "application/json"})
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
                        msg = (data.get("errMsg") or data.get("message") or data.get("error") or f"HTTP {resp.status}") if isinstance(data, dict) else str(data)
                        raise RuntimeError(_sanitize_error(str(msg)))
                    if isinstance(data, dict):
                        err_code = data.get("errCode")
                        if err_code not in (None, 0, "0"):
                            err_msg = data.get("errMsg") or f"code {err_code}"
                            raise RuntimeError(_sanitize_error(f"{err_code}: {err_msg}"))
                    return data if isinstance(data, dict) else {"data": data}
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[studio] {method} {path} network error (attempt {attempt}/4): {net_err}")
                if attempt < 4:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}).")

    async def _ensure_catalog(self, force: bool = False) -> None:
        if not force and self._video_catalog_by_scene and (time.time() - self._catalog_loaded_at) < 1800:
            return
        async with self._catalog_lock:
            if not force and self._video_catalog_by_scene and (time.time() - self._catalog_loaded_at) < 1800:
                return
            sess = await self._get_session()
            try:
                async def _fetch_pub(endpoint: str) -> Any:
                    async with sess.get(
                        f"{self.public_config_base}/{endpoint}?env=test&preview=true",
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as r:
                        if r.status == 200:
                            return await r.json()
                    return None

                vdata, idata = await asyncio.gather(_fetch_pub("models"), _fetch_pub("image-models"))
                if isinstance(vdata, list):
                    for m in vdata:
                        if not isinstance(m, dict):
                            continue
                        sc = str(m.get("sceneId") or "")
                        nm = str(m.get("name") or "").strip().lower()
                        if nm:
                            self._video_catalog_by_name[nm] = m
                        if sc and sc not in self._video_catalog_by_scene:
                            self._video_catalog_by_scene[sc] = m
                if isinstance(idata, dict):
                    mlist = idata.get("data") or idata.get("models") or []
                elif isinstance(idata, list):
                    mlist = idata
                else:
                    mlist = []
                for m in mlist:
                    if isinstance(m, dict) and m.get("value"):
                        self._image_catalog_by_val[str(m["value"])] = m
                self._catalog_loaded_at = time.time()
            except Exception as e:
                logger.debug(f"[studio] public catalog fetch skipped: {e}")

    async def upload_image(self, data: bytes, filename: Optional[str] = None) -> Dict[str, Any]:
        digest = hashlib.sha256(data).hexdigest()
        cached = self._img_upload_cache.get(digest)
        if cached:
            return cached

        mime, ext = _detect_image_mime(data)
        fname = filename or f"ref_{digest[:10]}.{ext}"
        sess = await self._get_upload_session()
        last_err = ""
        for attempt in range(1, 4):
            form = aiohttp.FormData()
            form.add_field("file", data, filename=fname, content_type=mime)
            form.add_field("location", "main")
            form.add_field("format", ext)
            try:
                async with sess.post(
                    f"{self.api_base}/v1/tools/upload",
                    data=form,
                    headers=self._headers(),
                    timeout=aiohttp.ClientTimeout(total=90),
                ) as resp:
                    j = await resp.json(content_type=None)
                    if resp.status == 200 and isinstance(j, dict) and j.get("errCode") in (0, None):
                        d = j.get("data") or {}
                        url_v1 = _pick_best_url(d.get("imageUrlV1"), d.get("imageUrl"), d.get("showImageUrlV1"), d.get("showImageUrl"))
                        url_plain = _pick_best_url(d.get("imageUrl"), d.get("imageUrlV1"), d.get("showImageUrl"))
                        thumb_v1 = _pick_best_url(d.get("thumbnailUrlV1"), d.get("thumbnailUrl"), url_v1)
                        thumb_plain = _pick_best_url(d.get("thumbnailUrl"), d.get("thumbnailUrlV1"), url_plain)
                        if not url_v1:
                            raise RuntimeError("Сервер не вернул ссылку загруженного изображения.")
                        res = {
                            "url": url_plain or url_v1,
                            "url_v1": url_v1,
                            "thumb": thumb_plain or thumb_v1,
                            "thumb_v1": thumb_v1,
                            "show_url": _pick_best_url(d.get("showImageUrl"), d.get("showImageUrlV1"), url_v1),
                            "width": int(d.get("width") or 0),
                            "height": int(d.get("height") or 0),
                        }
                        if len(self._img_upload_cache) >= 300:
                            self._img_upload_cache.pop(next(iter(self._img_upload_cache)))
                        self._img_upload_cache[digest] = res
                        return res
                    last_err = str((j or {}).get("errMsg") or f"HTTP {resp.status}")
            except Exception as e:
                last_err = str(e)
            if attempt < 3:
                await asyncio.sleep(1.5 * attempt)
        raise RuntimeError(_sanitize_error(f"Ошибка загрузки фото-референса: {last_err}"))

    async def upload_images_parallel(
        self,
        images: List[bytes],
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
        max_concurrency: int = 8,
    ) -> List[Dict[str, Any]]:
        total = len(images)
        if total == 0:
            return []
        if status_cb:
            await status_cb(f"Загружаю фото-референсы (0/{total})..." if total > 1 else "Загружаю фото-референс...")
        sem = asyncio.Semaphore(max(1, min(max_concurrency, total)))
        done = 0
        last_ts = time.monotonic()

        async def _one(idx: int, img_b: bytes) -> Dict[str, Any]:
            nonlocal done, last_ts
            _, ext = _detect_image_mime(img_b)
            async with sem:
                res = await self.upload_image(img_b, f"ref_{idx + 1}.{ext}")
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

    async def upload_presigned_media(
        self,
        data: bytes,
        fmt: str,
        content_type: str,
        duration_sec: float,
    ) -> Dict[str, Any]:
        """Upload video (mp4) or audio (mp3) via /v1/element/priv/presign -> PUT -> /v1/element/priv/sync."""
        cache_key = f"{fmt}:{hashlib.sha256(data).hexdigest()}"
        cached = self._media_upload_cache.get(cache_key)
        if cached:
            return cached

        pre = await self._api_json("GET", f"/v1/element/priv/presign?format={fmt}", timeout_sec=35)
        pre_data = pre.get("data") or {}
        put_url = _pick_best_url(pre_data.get("url"), pre_data.get("uploadUrl"), pre_data.get("presignUrl"))
        if not put_url:
            raise RuntimeError("Сервер не выдал ссылку для загрузки медиафайла.")

        up_sess = await self._get_upload_session()
        async with up_sess.put(
            put_url,
            data=data,
            headers={"Content-Type": content_type},
            timeout=aiohttp.ClientTimeout(total=150),
        ) as put_resp:
            if put_resp.status not in (200, 201, 204):
                raise RuntimeError(f"Ошибка загрузки медиафайла (HTTP {put_resp.status}).")

        sync_body = dict(pre_data)
        sync_body["durationMS"] = max(1000, int(round(duration_sec * 1000)))
        sy = await self._api_json("POST", "/v1/element/priv/sync", sync_body, timeout_sec=35)
        sy_data = sy.get("data") or {}
        final_url = _pick_best_url(sy_data.get("url"), put_url.split("?", 1)[0])
        if not final_url:
            raise RuntimeError("Сервер не подтвердил загрузку медиафайла.")

        res = {"url": final_url, "id": str(sy_data.get("id") or ""), "duration": duration_sec}
        if len(self._media_upload_cache) >= 120:
            self._media_upload_cache.pop(next(iter(self._media_upload_cache)))
        self._media_upload_cache[cache_key] = res
        return res

    async def _get_scene_code(self) -> str:
        res = await self._api_json("POST", "/v1/user/scene_info", {}, timeout_sec=30)
        code = str((res.get("data") or {}).get("code") or "").strip()
        if not code:
            raise RuntimeError("Не удалось инициализировать задачу генерации.")
        return code

    def _resolve_video_resolution_and_duration(
        self,
        model_info: dict,
        req_res: str,
        req_dur: int,
    ) -> Tuple[str, int]:
        """Resolve API resolution string and valid duration from live catalog or model_info."""
        live = self._video_catalog_by_name.get(str(model_info.get("digen_name") or "").strip().lower())
        if not live:
            live = self._video_catalog_by_scene.get(str(model_info.get("digen_scene_id") or ""))

        res_map: Dict[str, str] = {}
        default_res_val = str(model_info.get("digen_default_res") or "720P")
        if live and isinstance(live.get("resolutionOptions"), list) and live["resolutionOptions"]:
            for ro in live["resolutionOptions"]:
                lbl = str(ro.get("label") or "").strip().lower()
                val = str(ro.get("value") or "").strip()
                if lbl and val:
                    res_map[lbl] = val
                if ro.get("isDefault") and val:
                    default_res_val = val
        elif isinstance(model_info.get("digen_res_map"), dict):
            res_map = {str(k).lower(): str(v) for k, v in model_info["digen_res_map"].items()}

        req_low = str(req_res or "").strip().lower()
        api_res = res_map.get(req_low)
        if not api_res:
            # Try stripping 'p' or matching substring
            for k, v in res_map.items():
                if k.replace("p", "") == req_low.replace("p", ""):
                    api_res = v
                    break
        if not api_res:
            api_res = default_res_val or (next(iter(res_map.values())) if res_map else "720P")

        # Validate duration against live durationOptions + resolutionDurationRules
        allowed_durs: List[int] = list(model_info.get("durations") or [5])
        if live and isinstance(live.get("durationOptions"), list) and live["durationOptions"]:
            live_durs = [int(d["value"]) for d in live["durationOptions"] if str(d.get("value", "")).isdigit()]
            if live_durs:
                allowed_durs = live_durs

        if live and isinstance(live.get("resolutionDurationRules"), list):
            for rule in live["resolutionDurationRules"]:
                r_match = str(rule.get("resolution") or "").strip().lower().replace(" ", "")
                if r_match in (api_res.lower().replace(" ", ""), req_low.replace(" ", "")):
                    rdurs = [int(x) for x in (rule.get("supportedDurations") or []) if str(x).isdigit()]
                    if rdurs:
                        allowed_durs = rdurs
                        break

        dur = min(allowed_durs, key=lambda x: (abs(x - int(req_dur or allowed_durs[0])), x))
        return api_res, dur

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        await self._ensure_catalog()
        model_val = str(model_info.get("api_id") or "nano_banana2_r")
        live = self._image_catalog_by_val.get(model_val) or {}
        prompt_clean = (prompt or "").strip() or "High quality detailed photograph"

        # Resolve resolution tier and area/maxSize
        res_opts = live.get("resolution_options") or []
        req_res = str(resolution or model_info.get("default_resolution") or "1K").strip()
        chosen_ro = next((ro for ro in res_opts if str(ro.get("value") or "").lower() == req_res.lower()), None)
        if not chosen_ro and res_opts:
            chosen_ro = next((ro for ro in res_opts if ro.get("isDefault")), res_opts[0])
        res_val = str((chosen_ro or {}).get("value") or req_res or "1K")
        area_ov = (chosen_ro or {}).get("area")
        max_side_ov = (chosen_ro or {}).get("maxSize")

        # Handle fallback_model (e.g., Nano Banana Pro/3 at 1K on some envs — keep primary unless needed)
        w, h = _compute_image_dims(ratio or "1:1", res_val, area_override=area_ov, max_side_override=max_side_ov)
        img_size = f"{w}x{h}"

        # Upload reference images if model allows references
        raw_imgs = [b for b in (ref_images or []) if b]
        ref_limit = int(model_info.get("ref_limit") or 0)
        uploaded_refs: List[Dict[str, Any]] = []
        if raw_imgs and ref_limit > 0:
            uploaded_refs = await self.upload_images_parallel(raw_imgs[:ref_limit], status_cb=status_cb)

        body: Dict[str, Any] = {
            "model": model_val,
            "resolution_model": res_val,
            "image_size": img_size,
            "width": w,
            "height": h,
            "resolution": res_val,
            "batch_size": 1,
            "prompt": prompt_clean[:3000],
            "strength": "0.9",
        }
        if uploaded_refs:
            body["reference_images"] = [
                {
                    "image_url": u["url_v1"],
                    "thumbnail_wasabi_url": u["thumb_v1"],
                }
                for u in uploaded_refs
            ]

        if status_cb:
            await status_cb("Запускаю генерацию изображения...")
        res = await self._api_json("POST", "/v1/image/generate", body, timeout_sec=60)
        data = res.get("data") or {}
        job_id = str(data.get("id") or data.get("job_id") or "").strip()
        if not job_id:
            raise RuntimeError("Сервер не вернул ID задачи генерации изображения.")
        tid = f"img:{job_id}"
        self._task_meta[tid] = {"media": "image", "created_at": time.time()}
        return tid

    async def create_voice_task(
        self,
        model_info: dict,
        prompt: str,
        audio_bytes: Optional[bytes] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        scene_id = str(model_info.get("digen_scene_id") or "46")
        engine = str(model_info.get("digen_engine") or ("voice-clone" if scene_id == "47" else "voice-design"))
        prompt_clean = (prompt or "").strip()
        if not prompt_clean:
            raise RuntimeError("Введите текст для озвучки.")

        audio_url = ""
        if scene_id == "47":
            if not audio_bytes:
                raise RuntimeError("Для клонирования голоса (Voice Clone) прикрепите аудио-пример голоса.")
            if status_cb:
                await status_cb("Подготавливаю и загружаю образец голоса...")
            mp3_bytes, dur = await asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, 15.0)
            up = await self.upload_presigned_media(mp3_bytes, "mp3", "audio/mpeg", dur)
            audio_url = up["url"]

        code = await self._get_scene_code()
        scene_params: Dict[str, Any] = {
            "code": code,
            "cid": "1",
            "model_type": "fast",
            "engine": engine,
            "video_gen_prompt": prompt_clean[:2000],
            "is_public": "0",
        }
        if scene_id == "46":
            scene_params["instruct"] = "Natural expressive clear studio voice"
        elif scene_id == "47":
            scene_params["audio"] = audio_url

        body = {
            "scene_id": scene_id,
            "model": "wan",
            "task_type": 2,
            "scene_params": json.dumps(scene_params, ensure_ascii=False),
        }
        if status_cb:
            await status_cb("Запускаю синтез голоса...")
        res = await self._api_json("POST", "/v1/scene/job/submitv1", body, timeout_sec=60)
        qid = (res.get("data") or {}).get("queueId") or (res.get("data") or {}).get("id")
        if not qid:
            raise RuntimeError("Сервер не вернул ID задачи озвучки.")
        tid = f"aud:{qid}"
        self._task_meta[tid] = {"media": "audio", "created_at": time.time()}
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
        await self._ensure_catalog()
        raw_imgs = [b for b in (ref_images or []) if b]
        prompt_clean = (prompt or "").strip() or "Cinematic smooth motion, high quality"
        digen_mode = str(model_info.get("digen_mode") or "video")
        scene_id = str(model_info.get("digen_scene_id") or "86")
        outer_model = str(model_info.get("digen_outer_model") or "wan")
        engine = str(model_info.get("digen_engine") or "seedance-2.6")
        ref_engine = str(model_info.get("digen_ref_engine") or "") or engine
        model_type = str(model_info.get("digen_model_type") or "standard")

        # --- MODE 1: PLAY MODE - REALDANCE (Motion V2V: photo + reference video) ---
        if digen_mode == "play_realdance":
            if not ref_video:
                raise RuntimeError("Для RealDance необходимо прикрепить видео с движением (и фото персонажа).")
            if not raw_imgs:
                first_frame = await asyncio.to_thread(_extract_first_frame_sync, ref_video)
                if first_frame:
                    raw_imgs = [first_frame]
                else:
                    raise RuntimeError("Для RealDance прикрепите фото персонажа и видео с движением.")
            if status_cb:
                await status_cb("Загружаю фото персонажа и видео движения...")
            norm_v, vmeta = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 480, 1280, 15.0)
            img_up, vid_up = await asyncio.gather(
                self.upload_image(raw_imgs[0]),
                self.upload_presigned_media(norm_v, "mp4", "video/mp4", float(vmeta.get("duration") or 5.0)),
            )
            code = await self._get_scene_code()
            sp = {
                "code": code,
                "engine": engine,
                "video_gen_prompt": prompt_clean[:1000],
                "image_url": img_up["url"],
                "image_url_v1": img_up["url_v1"],
                "thumbnail": img_up["thumb"],
                "thumbnail_v1": img_up["thumb_v1"],
                "refer_video_url": vid_up["url"],
                "resolution": "480x832",
                "is_public": "0",
            }
            if status_cb:
                await status_cb("Запускаю перенос движения (RealDance)...")
            res = await self._api_json(
                "POST",
                "/v1/scene/job/submitv1",
                {"scene_id": scene_id, "model": outer_model, "scene_params": json.dumps(sp, ensure_ascii=False)},
                timeout_sec=60,
            )
            qid = (res.get("data") or {}).get("queueId") or (res.get("data") or {}).get("id")
            if not qid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            tid = f"vid:{qid}"
            self._task_meta[tid] = {"media": "video", "created_at": time.time()}
            return tid

        # --- MODE 2: PLAY MODE - LIPSYNC (Lip Gen-3.1, Lip Motion 3.5, Lip Motion 2.1) ---
        if digen_mode == "play_lipsync":
            aud_in = audio_bytes
            if not aud_in and ref_video:
                extracted = await asyncio.to_thread(_extract_audio_from_video_sync, ref_video, 15.0)
                if extracted:
                    aud_in = extracted[0]
            if not raw_imgs and ref_video:
                first_frame = await asyncio.to_thread(_extract_first_frame_sync, ref_video)
                if first_frame:
                    raw_imgs = [first_frame]
            if not raw_imgs or not aud_in:
                raise RuntimeError("Для липсинка прикрепите фото персонажа и аудиодорожку (или видео со звуком).")
            if status_cb:
                await status_cb("Загружаю фото и аудиодорожку для липсинка...")
            mp3_bytes, aud_dur = await asyncio.to_thread(_prepare_audio_ref_sync, aud_in, 15.0)
            img_up, aud_up = await asyncio.gather(
                self.upload_image(raw_imgs[0]),
                self.upload_presigned_media(mp3_bytes, "mp3", "audio/mpeg", aud_dur),
            )
            api_res, _ = self._resolve_video_resolution_and_duration(model_info, resolution, duration)
            code = await self._get_scene_code()
            sp = {
                "code": code,
                "engine": engine,
                "video_gen_prompt": prompt_clean[:1000],
                "image_url": img_up["url"],
                "image_url_v1": img_up["url_v1"],
                "thumbnail": img_up["thumb"],
                "thumbnail_v1": img_up["thumb_v1"],
                "audio_url": aud_up["url"],
                "audio_duration": str(int(round(aud_dur))),
                "lipsync": "1",
                "resolution": api_res,
                "is_public": "0",
            }
            if status_cb:
                await status_cb("Запускаю синхронизацию губ...")
            res = await self._api_json(
                "POST",
                "/v1/scene/job/submitv1",
                {"scene_id": scene_id, "model": outer_model, "scene_params": json.dumps(sp, ensure_ascii=False)},
                timeout_sec=60,
            )
            qid = (res.get("data") or {}).get("queueId") or (res.get("data") or {}).get("id")
            if not qid:
                raise RuntimeError("Сервер не вернул ID задачи липсинка.")
            tid = f"vid:{qid}"
            self._task_meta[tid] = {"media": "video", "created_at": time.time()}
            return tid

        # --- MODE 3: VIDEO TOOLS (Upscaler 27, Watermark Removal 19, FPS Booster 28) ---
        if digen_mode == "video_tool":
            if not ref_video:
                raise RuntimeError("Для этого видео-инструмента необходимо прикрепить исходное видео.")
            if status_cb:
                await status_cb("Загружаю видео для обработки...")
            norm_v, vmeta = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 360, 1920, 30.0)
            thumb_bytes = await asyncio.to_thread(_extract_first_frame_sync, norm_v)
            vid_up = await self.upload_presigned_media(norm_v, "mp4", "video/mp4", float(vmeta.get("duration") or 5.0))
            img_up = await self.upload_image(thumb_bytes) if thumb_bytes else {"url": "", "url_v1": "", "thumb": "", "thumb_v1": ""}
            code = await self._get_scene_code()
            sp = {
                "code": code,
                "engine": engine,
                "refer_video_url": vid_up["url"],
                "video_url": vid_up["url"],
                "image_url": img_up["url"],
                "image_url_v1": img_up["url_v1"],
                "thumbnail": img_up["thumb"],
                "thumbnail_v1": img_up["thumb_v1"],
                "width": int(vmeta.get("width") or 720),
                "height": int(vmeta.get("height") or 1280),
                "is_public": "0",
            }
            if status_cb:
                await status_cb("Запускаю обработку видео...")
            res = await self._api_json(
                "POST",
                "/v1/scene/job/submitv1",
                {"scene_id": scene_id, "model": outer_model, "scene_params": json.dumps(sp, ensure_ascii=False)},
                timeout_sec=60,
            )
            qid = (res.get("data") or {}).get("queueId") or (res.get("data") or {}).get("id")
            if not qid:
                raise RuntimeError("Сервер не вернул ID задачи обработки видео.")
            tid = f"vid:{qid}"
            self._task_meta[tid] = {"media": "video", "created_at": time.time()}
            return tid

        # --- MODE 4: STANDARD VIDEO MODELS (29 models: T2V, I2V, Start/End Frame, Multi-Reference) ---
        if model_info.get("requires_image") and not raw_imgs:
            if ref_video:
                ff = await asyncio.to_thread(_extract_first_frame_sync, ref_video)
                if ff:
                    raw_imgs = [ff]
            if not raw_imgs:
                raise RuntimeError(f"Модель {model_info.get('name', '')} требует прикреплённое фото (Image-to-Video).")

        api_res, dur_val = self._resolve_video_resolution_and_duration(model_info, resolution, duration)
        supports_ref = bool(model_info.get("multi_ref"))
        supports_flf = bool(model_info.get("support_flf"))
        supports_vid_ref = bool(model_info.get("video_ref"))
        supports_aud_ref = bool(model_info.get("audio_ref"))
        ref_limit = int(model_info.get("ref_limit") or 1)

        # Decide whether to submit in multi-reference mode ("reference") or frame mode ("frame")
        use_reference_mode = False
        if supports_ref:
            if (ref_video and supports_vid_ref) or (audio_bytes and supports_aud_ref):
                use_reference_mode = True
            elif len(raw_imgs) >= 2 and (ref_mode == "ref" or not supports_flf or len(raw_imgs) > 2):
                use_reference_mode = True

        # Upload needed assets in parallel
        img_uploads: List[Dict[str, Any]] = []
        vid_upload: Optional[Dict[str, Any]] = None
        aud_upload: Optional[Dict[str, Any]] = None

        use_imgs = raw_imgs[:ref_limit] if use_reference_mode else (raw_imgs[:2] if supports_flf else raw_imgs[:1])

        async def _do_imgs() -> List[Dict[str, Any]]:
            return await self.upload_images_parallel(use_imgs, status_cb=status_cb) if use_imgs else []

        async def _do_vid() -> Optional[Dict[str, Any]]:
            if not (ref_video and supports_vid_ref):
                return None
            if status_cb and not use_imgs:
                await status_cb("Подготавливаю и загружаю видео-референс...")
            nv, vm = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 480, 1280, 15.0)
            return await self.upload_presigned_media(nv, "mp4", "video/mp4", float(vm.get("duration") or 5.0))

        async def _do_aud() -> Optional[Dict[str, Any]]:
            if not (audio_bytes and supports_aud_ref):
                return None
            if status_cb and not use_imgs and not ref_video:
                await status_cb("Загружаю аудио-референс...")
            max_a = 10.0 if scene_id in ("61",) else 15.0
            mp3_b, ad = await asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, max_a)
            return await self.upload_presigned_media(mp3_b, "mp3", "audio/mpeg", ad)

        img_uploads, vid_upload, aud_upload = await asyncio.gather(_do_imgs(), _do_vid(), _do_aud())

        code = await self._get_scene_code()

        # Aspect ratio mapping
        req_ratio = str(ratio or model_info.get("default_ratio") or "9:16").strip()
        if req_ratio.lower() in ("auto", "adaptive"):
            ar_v2 = "adaptive" if scene_id in ("31", "36", "55", "86", "87", "88", "89") else "auto"
        else:
            ar_v2 = req_ratio
        orient = _ratio_to_orientation(req_ratio)

        # Native audio toggle formatting ("true"/"false" on new 86/87/88/89, "1"/"2" on older models)
        if scene_id in ("86", "87", "88", "89"):
            gen_audio_str = "true" if (generate_audio and not aud_upload) else "false"
        else:
            gen_audio_str = "2" if (aud_upload or not generate_audio) else "1"

        scene_params: Dict[str, Any] = {
            "code": code,
            "video_gen_prompt": prompt_clean[:3000],
            "aspect_ratio": orient,
            "aspect_ratio_v2": ar_v2,
            "seconds": str(dur_val),
            "resolution": api_res,
            "upscale_resolution": api_res,
            "model_type": model_type,
            "generate_audio": gen_audio_str,
            "lipsync": "2",
            "is_public": "0",
        }

        if use_reference_mode:
            ref_assets: List[Dict[str, Any]] = []
            for iu in img_uploads:
                ref_assets.append({"type": "image", "url": iu["url_v1"]})
            if vid_upload:
                ref_assets.append({
                    "type": "video",
                    "url": vid_upload["url"],
                    "duration": max(2, int(round(float(vid_upload.get("duration") or 3)))),
                })
            if aud_upload:
                ref_assets.append({
                    "type": "audio",
                    "url": aud_upload["url"],
                    "duration": max(2, int(round(float(aud_upload.get("duration") or 3)))),
                })
            scene_params["engine"] = ref_engine
            scene_params["generation_type"] = "reference"
            scene_params["reference_assets"] = json.dumps(ref_assets, ensure_ascii=False)
        else:
            actual_engine = engine
            if len(img_uploads) >= 2 and supports_flf:
                if actual_engine == "rm3.1":
                    actual_engine = "rm3.1-fl2v"
                scene_params["last_image_url"] = img_uploads[1]["url"]
                scene_params["last_image_url_v1"] = img_uploads[1]["url_v1"]
            if img_uploads:
                first_u = img_uploads[0]
                if scene_id == "16" and first_u.get("url") and "wasabisys.com" not in first_u["url"]:
                    scene_params["image_url"] = first_u["url"]
                else:
                    scene_params["image_url"] = first_u["url_v1"]
                scene_params["image_url_v1"] = first_u["url_v1"]
                scene_params["thumbnail"] = first_u["thumb"]
                scene_params["thumbnail_v1"] = first_u["thumb_v1"]
            scene_params["engine"] = actual_engine
            scene_params["generation_type"] = "frame"

        if status_cb:
            await status_cb(f"Запускаю генерацию ({model_info.get('name', 'видео')})...")

        body = {
            "scene_id": scene_id,
            "model": outer_model,
            "scene_params": json.dumps(scene_params, ensure_ascii=False),
        }
        res = await self._api_json("POST", "/v1/scene/job/submitv1", body, timeout_sec=60)
        qid = (res.get("data") or {}).get("queueId") or (res.get("data") or {}).get("id")
        if not qid:
            raise RuntimeError("Сервер не вернул ID задачи генерации видео.")
        tid = f"vid:{qid}"
        self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur_val}
        return tid

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        tid = str(task_id or "").strip()
        if tid.startswith("img:"):
            job_id = tid[4:]
            res = await self._api_json("GET", f"/v1/image/detail?job_id={urllib.parse.quote(job_id)}", timeout_sec=30)
            d = res.get("data") or {}
            st = int(d.get("status") or 0)
            if st == 4:
                urls = d.get("resource_urls") or []
                first = urls[0] if urls and isinstance(urls[0], dict) else {}
                img_url = _pick_best_url(
                    first.get("imgV1"),
                    first.get("image"),
                    first.get("thumbnailV1"),
                    first.get("thumbnail"),
                    d.get("imageUrl"),
                    d.get("imageUrlV1"),
                )
                if img_url:
                    return {"status": "succeeded", "imageUrl": img_url, "progress": 100}
                return {"status": "failed", "error": "Сервер завершил задачу, но не вернул изображение."}
            if st == 5:
                ecode = d.get("ecode")
                is_nsfw = d.get("is_nsfw")
                if is_nsfw:
                    return {"status": "failed", "error": "Запрос отклонён фильтром безопасности контента."}
                return {"status": "failed", "error": _sanitize_error(f"Генерация изображения завершилась ошибкой (код {ecode or 5}).")}
            return {"status": "processing" if st == 3 else "queued", "progress": 35 if st == 3 else 10}

        # Video or Voice queue item
        is_audio = tid.startswith("aud:")
        qid = tid[4:] if (tid.startswith("vid:") or tid.startswith("aud:")) else tid
        res = await self._api_json("GET", f"/v1/queue/one?id={urllib.parse.quote(qid)}", timeout_sec=30)
        d = res.get("data") or {}
        st = int(d.get("status") or 0)

        if st == 3:
            if is_audio:
                aud_url = _pick_best_url(
                    d.get("audioURLV1"),
                    d.get("audioURL"),
                    d.get("audioUrl"),
                    d.get("audio_url"),
                    d.get("videoURLV1"),
                    d.get("videoURL"),
                    d.get("videoUrl"),
                )
                if aud_url:
                    return {"status": "succeeded", "audioUrl": aud_url, "progress": 100}
                return {"status": "failed", "error": "Сервер завершил задачу, но не вернул аудиофайл."}
            vid_url = _pick_best_url(
                d.get("videoURLV1"),
                d.get("videoURL"),
                d.get("videoUrl"),
                d.get("video_url"),
            )
            if vid_url:
                return {"status": "succeeded", "videoUrl": vid_url, "progress": 100}
            return {"status": "failed", "error": "Сервер завершил задачу, но не вернул ссылку на видео."}

        if st in (4, 5):
            ecode = d.get("ecode")
            err_msg = d.get("errMsg") or d.get("error") or ""
            if err_msg:
                return {"status": "failed", "error": _sanitize_error(str(err_msg))}
            return {"status": "failed", "error": f"Генерация не удалась на сервере (код {ecode or st}). Попробуйте изменить промпт или параметры."}

        if st == 2:
            return {"status": "processing", "progress": 30}
        return {"status": "queued", "progress": 5}

    def get_full_url(self, url: str) -> str:
        s = str(url or "").strip()
        if s.startswith("http://") or s.startswith("https://") or s.startswith("file://"):
            return s
        return f"{self.api_base}/{s.lstrip('/')}"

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
