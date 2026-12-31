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
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiohttp

try:
    import certifi
except Exception:
    certifi = None  # type: ignore

logger = logging.getLogger(__name__)

PART_SIZE_BYTES = 8 * 1024 * 1024  # 8 MiB multipart chunks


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
    """Normalize reference video (MP4 H.264/AAC) within model's max_ref_video_sec."""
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
                out_bytes = open(out_p, "rb").read()
                out_meta = _probe_media_sync(out_bytes, "mp4")
                return out_bytes, (out_meta or meta)
        except Exception as e:
            logger.warning(f"[studio] video ref normalization failed: {e}")
    return data, meta


def _prepare_audio_ref_sync(data: bytes, max_duration: float = 15.0) -> Tuple[bytes, float]:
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
                return out_bytes, max(1.0, float(meta.get("duration") or 5.0))
        except Exception as e:
            logger.warning(f"[studio] audio ref conversion failed: {e}")
    meta = _probe_media_sync(data, "mp3")
    return data, max(1.0, float(meta.get("duration") or 5.0))


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if any(k in low for k in ("unauthenticated", "sign in required", "401", "session expired")):
        return "Сессия на сервере генерации истекла. Администратор может обновить её через /token."
    if any(k in low for k in ("insufficient", "not enough credit", "balance", "credit")):
        return "На аккаунте сервера недостаточно кредитов. Сообщите администратору."
    if any(k in low for k in ("nsfw", "moderation", "safety", "policy", "sensitive", "prohibited", "blocked", "violation", "mature")):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(rolling(?:\.actor)?|staging\.rolling\.actor|cdn-private-staging|better-auth|rolling-staging)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


class RollingClient:
    """Async multi-model client with presigned R2 uploads, two-step quote->run submission, and polling."""

    def __init__(
        self,
        session_token: Optional[str] = None,
        base_url: Optional[str] = None,
        workspace_id: Optional[str] = None,
        cookie_name: Optional[str] = None,
    ):
        self.origin = (base_url or os.getenv("ROLLING_BASE_URL") or "https://staging.rolling.actor").rstrip("/")
        self.api_base = f"{self.origin}/api"
        self.cookie_name = (
            cookie_name
            or os.getenv("ROLLING_COOKIE_NAME")
            or ("__Secure-rolling-staging.session_token" if "staging." in self.origin else "__Secure-rolling.session_token")
        ).strip()
        self.workspace_id = (workspace_id or os.getenv("ROLLING_WORKSPACE_ID") or "").strip()
        self.cookie_header = self._build_cookie_header(session_token or os.getenv("ROLLING_SESSION_TOKEN") or "")
        self._d1_bookmark: str = ""
        self._session: Optional[aiohttp.ClientSession] = None
        self._upload_session: Optional[aiohttp.ClientSession] = None
        self._ws_lock = asyncio.Lock()
        self._upload_cache: Dict[str, str] = {}

    def _build_cookie_header(self, raw: str) -> str:
        t = (raw or "").strip().strip("'\"")
        if not t:
            return ""
        if "=" in t and ("session_token" in t or ";" in t):
            return t
        return f"{self.cookie_name}={t}"

    def update_token(self, token: str) -> None:
        self.cookie_header = self._build_cookie_header(token)
        self._upload_cache.clear()
        self._d1_bookmark = ""

    def _headers(self, include_ws: bool = True, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdr = {
            "Cookie": self.cookie_header,
            "Accept": "application/json",
            "Origin": self.origin,
            "Referer": f"{self.origin}/",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        }
        if include_ws and self.workspace_id:
            hdr["x-workspace-id"] = self.workspace_id
        if self._d1_bookmark:
            hdr["x-d1-bookmark"] = self._d1_bookmark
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
        include_ws: bool = True,
    ) -> Dict[str, Any]:
        if not self.cookie_header:
            raise RuntimeError("Токен сессии сервера генерации не настроен.")
        sess = await self._get_session()
        last_status = 0
        for attempt in range(1, 5):
            headers = self._headers(include_ws=include_ws)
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
                    bm = resp.headers.get("x-d1-bookmark")
                    if bm:
                        self._d1_bookmark = bm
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
                        err_obj = data.get("error") if isinstance(data, dict) else None
                        if isinstance(err_obj, dict):
                            msg = err_obj.get("message") or err_obj.get("code") or f"HTTP {resp.status}"
                        else:
                            msg = str(err_obj or data.get("message") or f"HTTP {resp.status}") if isinstance(data, dict) else str(data)
                        raise RuntimeError(_sanitize_error(msg))
                    return data if isinstance(data, dict) else {"data": data}
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[studio] {method} {path} network error (attempt {attempt}/4): {net_err}")
                if attempt < 4:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}).")

    async def _ensure_workspace(self) -> str:
        if self.workspace_id:
            return self.workspace_id
        async with self._ws_lock:
            if self.workspace_id:
                return self.workspace_id
            me = await self._api_json("GET", "/me", include_ws=False, timeout_sec=25)
            ws = (me.get("workspace") or {}).get("id")
            if not ws:
                wlist = me.get("workspaces") or []
                if wlist and isinstance(wlist[0], dict):
                    ws = wlist[0].get("id")
            if not ws:
                raise RuntimeError("Не удалось определить рабочее пространство на сервере.")
            self.workspace_id = str(ws)
            return self.workspace_id

    async def upload_asset(
        self,
        data: bytes,
        filename: str,
        content_type: str,
        duration_ms: Optional[int] = None,
    ) -> str:
        """Upload image/video/audio via presigned R2 multipart flow and return assetId."""
        await self._ensure_workspace()
        digest = hashlib.sha256(data).hexdigest()
        cache_key = f"{content_type}:{digest}"
        cached = self._upload_cache.get(cache_key)
        if cached:
            return cached

        fp_hash = hashlib.sha256(
            f"{filename}\n{len(data)}\n0\n".encode("utf-8") + data[:1048576] + data[-1048576:]
        ).hexdigest()
        init_body: Dict[str, Any] = {
            "filename": filename,
            "contentType": content_type,
            "size": len(data),
            "fingerprint": f"sha256:{fp_hash}",
        }
        if duration_ms is not None and duration_ms > 0:
            init_body["durationMs"] = int(duration_ms)

        up = await self._api_json("POST", "/assets/uploads", init_body, timeout_sec=40)
        asset_id = str(up.get("assetId") or "").strip()
        if not asset_id:
            raise RuntimeError("Сервер не вернул ID загружаемого файла.")
        # If server deduplicated and asset is already ready:
        if up.get("status") == "ready" and not up.get("uploadId"):
            self._upload_cache[cache_key] = asset_id
            return asset_id

        part_size = int(up.get("partSize") or PART_SIZE_BYTES)
        chunks = [data[i:i + part_size] for i in range(0, len(data), part_size)] or [data]
        part_nums = list(range(1, len(chunks) + 1))

        pu = await self._api_json(
            "POST",
            f"/assets/uploads/{asset_id}/part-urls",
            {"partNumbers": part_nums},
            timeout_sec=40,
        )
        direct = bool(pu.get("direct", True))
        url_map = {int(u["n"]): str(u["url"]) for u in (pu.get("urls") or []) if u.get("n") and u.get("url")}

        up_sess = await self._get_upload_session()
        completed_parts: List[Dict[str, Any]] = []
        for idx, chunk in enumerate(chunks, 1):
            put_url = url_map.get(idx)
            if not put_url:
                raise RuntimeError(f"Сервер не выдал ссылку загрузки части {idx}.")
            put_hdrs: Dict[str, str] = {} if direct else self._headers()
            etag = ""
            for attempt in range(1, 4):
                try:
                    async with up_sess.put(
                        put_url,
                        data=chunk,
                        headers=put_hdrs,
                        timeout=aiohttp.ClientTimeout(total=150),
                    ) as pr:
                        if pr.status in (200, 201, 204):
                            etag = pr.headers.get("ETag") or pr.headers.get("etag") or ""
                            if not etag:
                                try:
                                    pj = await pr.json(content_type=None)
                                    etag = str((pj or {}).get("etag") or "")
                                except Exception:
                                    pass
                            break
                        if attempt == 3:
                            raise RuntimeError(f"Ошибка загрузки файла-референса (HTTP {pr.status}).")
                except Exception:
                    if attempt == 3:
                        raise
                    await asyncio.sleep(1.5 * attempt)
            completed_parts.append({"partNumber": idx, "etag": etag})

        comp = await self._api_json(
            "POST",
            f"/assets/uploads/{asset_id}/complete",
            {"parts": completed_parts},
            timeout_sec=40,
        )
        final_id = str((comp.get("asset") or {}).get("id") or asset_id)
        if len(self._upload_cache) >= 300:
            self._upload_cache.pop(next(iter(self._upload_cache)))
        self._upload_cache[cache_key] = final_id
        return final_id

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
                aid = await self.upload_asset(img_b, f"ref_{idx + 1}.{ext}", mime)
            done += 1
            if status_cb and total > 1:
                now = time.monotonic()
                if done == total or (now - last_ts) >= 0.9:
                    last_ts = now
                    try:
                        await status_cb(f"Загружаю фото-референсы ({done}/{total})...")
                    except Exception:
                        pass
            return aid

        return list(await asyncio.gather(*(_one(i, b) for i, b in enumerate(images))))

    async def _quote_and_run(self, prompt_spec: Dict[str, Any]) -> str:
        await self._ensure_workspace()
        q = await self._api_json(
            "POST",
            "/runs/quote",
            {"promptSpec": prompt_spec, "surface": "home"},
            timeout_sec=45,
        )
        quote_id = str(q.get("quoteId") or "").strip()
        if not quote_id:
            items = q.get("items") or []
            reasons = [str(it.get("reason") or it.get("code") or "") for it in items if isinstance(it, dict) and it.get("action") == "blocked"]
            reason_txt = "; ".join([r for r in reasons if r]) or "Сервер отклонил параметры запроса."
            raise RuntimeError(_sanitize_error(reason_txt))

        run_resp = await self._api_json("POST", "/runs", {"quoteId": quote_id}, timeout_sec=45)
        run_id = str(run_resp.get("runId") or "").strip()
        if not run_id:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        return run_id

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "2K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_id = str(model_info.get("api_id") or "bytedance/seedream-5.0-lite")
        prompt_clean = (prompt or "").strip() or "High quality detailed image"
        raw_imgs = [b for b in (ref_images or []) if b]
        ref_limit = int(model_info.get("ref_limit") or 0)
        min_refs = int(model_info.get("min_ref_images") or 0)

        if min_refs > 0 and len(raw_imgs) < min_refs:
            raise RuntimeError(f"Модель {model_info.get('name', '')} требует минимум {min_refs} фото-референс.")

        img_ids: List[str] = []
        if raw_imgs and ref_limit > 0:
            img_ids = await self.upload_images_parallel(raw_imgs[:ref_limit], status_cb=status_cb)

        spec: Dict[str, Any] = {
            "kind": "image",
            "model": api_id,
            "prompt": prompt_clean[:3000],
        }
        allowed_res = list(model_info.get("resolutions") or [])
        if allowed_res:
            req_r = str(resolution or model_info.get("default_resolution") or allowed_res[0]).strip()
            spec["resolution"] = next((r for r in allowed_res if r.lower() == req_r.lower()), allowed_res[0])

        allowed_ratios = list(model_info.get("ratios") or [])
        req_ar = str(ratio or "").strip()
        if allowed_ratios and req_ar and req_ar.lower() not in ("auto", "adaptive"):
            matched_ar = next((r for r in allowed_ratios if r.lower() == req_ar.lower()), None)
            if matched_ar:
                spec["ratio"] = matched_ar

        if img_ids:
            if model_info.get("edit_input_key") == "inputAssetIds":
                spec["inputs"] = {"inputAssetIds": img_ids}
            else:
                spec["inputs"] = {"referenceAssetIds": img_ids}

        if status_cb:
            await status_cb(f"Запускаю генерацию ({model_info.get('name', 'фото')})...")
        return await self._quote_and_run(spec)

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
        api_id = str(model_info.get("api_id") or "bytedance/seedance-2.5")
        prompt_clean = (prompt or "").strip() or "Cinematic smooth motion, high quality"
        raw_imgs = [b for b in (ref_images or []) if b]
        ref_limit = int(model_info.get("ref_limit") or 0)
        supports_multi_ref = bool(model_info.get("multi_ref"))
        supports_flf = bool(model_info.get("support_flf"))
        supports_vid_ref = bool(model_info.get("video_ref"))
        supports_aud_ref = bool(model_info.get("audio_ref"))
        max_vid_sec = float(model_info.get("max_ref_video_sec") or 15.0)

        if model_info.get("requires_image") and not raw_imgs:
            raise RuntimeError(f"Модель {model_info.get('name', '')} требует прикреплённое фото (Image-to-Video).")

        # Decide whether to use Omni/Reference mode vs Start/End Frame mode (mutually exclusive!)
        has_vid = bool(ref_video and supports_vid_ref)
        has_aud = bool(audio_bytes and supports_aud_ref)
        # Some models (Seedance 2.0/2.0 Fast/2.5 Flash) require an image or video alongside ref_audio
        if has_aud and model_info.get("audio_needs_visual") and not raw_imgs and not has_vid:
            has_aud = False

        use_refs_mode = False
        if supports_multi_ref:
            if has_vid or has_aud:
                use_refs_mode = True
            elif len(raw_imgs) >= 2 and (ref_mode == "ref" or not supports_flf or len(raw_imgs) > 2):
                use_refs_mode = True

        use_imgs = raw_imgs[:ref_limit] if use_refs_mode else (raw_imgs[:2] if supports_flf else raw_imgs[:1])

        async def _up_imgs() -> List[str]:
            return await self.upload_images_parallel(use_imgs, status_cb=status_cb) if use_imgs else []

        async def _up_vid() -> Optional[str]:
            if not has_vid or not ref_video:
                return None
            if status_cb and not use_imgs:
                await status_cb("Подготавливаю и загружаю видео-референс...")
            nv, vm = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 480, 1280, max_vid_sec)
            dur_ms = int(round(float(vm.get("duration") or 5.0) * 1000))
            return await self.upload_asset(nv, "ref_video.mp4", "video/mp4", duration_ms=dur_ms)

        async def _up_aud() -> Optional[str]:
            if not has_aud or not audio_bytes:
                return None
            if status_cb and not use_imgs and not has_vid:
                await status_cb("Подготавливаю и загружаю аудио-референс...")
            mp3_b, ad = await asyncio.to_thread(_prepare_audio_ref_sync, audio_bytes, 15.0)
            return await self.upload_asset(mp3_b, "ref_audio.mp3", "audio/mpeg", duration_ms=int(round(ad * 1000)))

        img_ids, vid_id, aud_id = await asyncio.gather(_up_imgs(), _up_vid(), _up_aud())

        # Resolve duration, resolution, ratio
        allowed_durs = sorted(model_info.get("durations") or [5])
        dur_val = min(allowed_durs, key=lambda x: (abs(x - int(duration or allowed_durs[0])), x))

        spec: Dict[str, Any] = {
            "kind": "video",
            "model": api_id,
            "prompt": prompt_clean[:3000],
            "seconds": dur_val,
        }

        allowed_res = list(model_info.get("resolutions") or [])
        if allowed_res:
            req_r = str(resolution or model_info.get("default_resolution") or allowed_res[0]).strip()
            spec["resolution"] = next((r for r in allowed_res if r.lower() == req_r.lower()), allowed_res[0])

        allowed_ratios = list(model_info.get("ratios") or [])
        req_ar = str(ratio or "").strip()
        if allowed_ratios and req_ar:
            if req_ar.lower() in ("auto", "adaptive"):
                if "adaptive" in [r.lower() for r in allowed_ratios]:
                    spec["ratio"] = "adaptive"
            else:
                matched_ar = next((r for r in allowed_ratios if r.lower() == req_ar.lower()), None)
                if matched_ar:
                    spec["ratio"] = matched_ar

        if model_info.get("has_audio"):
            spec["audio"] = bool(generate_audio)

        if use_refs_mode:
            ref_ids: List[str] = list(img_ids)
            if vid_id:
                ref_ids.append(vid_id)
            if aud_id:
                ref_ids.append(aud_id)
            if ref_ids:
                spec["inputs"] = {"referenceAssetIds": ref_ids}
        elif img_ids:
            inputs_obj: Dict[str, Any] = {"firstFrameAssetId": img_ids[0]}
            if len(img_ids) >= 2 and supports_flf:
                inputs_obj["lastFrameAssetId"] = img_ids[1]
            spec["inputs"] = inputs_obj

        if status_cb:
            await status_cb(f"Запускаю генерацию ({model_info.get('name', 'видео')})...")
        return await self._quote_and_run(spec)

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        run_id = str(task_id or "").strip()
        data = await self._api_json("GET", f"/runs/{run_id}", timeout_sec=30)
        run = data.get("run") or data
        st = str(run.get("status") or "").strip().lower()
        items = run.get("items") or []
        it0 = items[0] if items and isinstance(items[0], dict) else {}
        it_st = str(it0.get("status") or "").strip().lower()
        progress = run.get("progress")
        if progress is None:
            progress = it0.get("progress")
        pct = int(round(float(progress) * 100)) if isinstance(progress, (int, float)) else None

        if st == "done" or (st == "partial" and it_st == "succeeded"):
            media_url = str(it0.get("mediaUrl") or "").strip()
            asset_id = str(it0.get("assetId") or "").strip()
            if not media_url and asset_id:
                media_url = f"{self.api_base}/media/private/{asset_id}"
            kind = str(it0.get("kind") or "").lower()
            if media_url:
                if kind == "image":
                    return {"status": "succeeded", "imageUrl": media_url, "progress": 100}
                if kind == "audio":
                    return {"status": "succeeded", "audioUrl": media_url, "progress": 100}
                return {"status": "succeeded", "videoUrl": media_url, "progress": 100}
            return {"status": "failed", "error": "Сервер завершил генерацию, но не вернул файл."}

        if st in ("failed", "canceled", "partial") or it_st in ("failed", "canceled"):
            raw_err = it0.get("error") or run.get("error") or it0.get("errorCode") or run.get("errorCode") or "Генерация не удалась."
            return {"status": "failed", "error": _sanitize_error(str(raw_err))}

        if st == "running" or it_st == "running":
            return {"status": "processing", "progress": pct if pct is not None else 25}
        return {"status": "queued", "progress": pct if pct is not None else 5}

    def get_full_url(self, url: str) -> str:
        s = str(url or "").strip()
        if s.startswith("http://") or s.startswith("https://") or s.startswith("file://"):
            return s
        return f"{self.origin}/{s.lstrip('/')}"

    async def download_media(self, url: str) -> bytes:
        full_url = self.get_full_url(url)
        sess = await self._get_upload_session()
        is_private_api = full_url.startswith(self.origin)
        hdrs = self._headers() if is_private_api else {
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
