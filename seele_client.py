"""
Direct OpenAPI client for image, video, and 3D/world generation.
Supports:
  - File uploads via POST /v2/api/files + presigned PUT
  - Direct image & video generation via POST /v2/api/generations + GET /v2/api/generations/{id}
  - 3D & World generation via POST /v2/api/jobs + GET /v2/api/jobs/{id}
"""

import asyncio
import base64
import json
import logging
import os
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://test-openapi.seeles.ai"


def _gpt_aspect_ratio(ratio: str) -> str:
    r = str(ratio or "1:1").strip().lower()
    if r in ("square", "portrait", "landscape"):
        return r
    if r in ("9:16", "3:4", "2:3", "4:5"):
        return "portrait"
    if r in ("16:9", "4:3", "3:2", "5:4", "21:9"):
        return "landscape"
    return "square"


class SeeleClient:
    """Async client for /v2/api/generations, /v2/api/jobs, and /v2/api/files."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.api_key: str = (api_key or os.getenv("SEELE_API_KEY") or "").strip()
        self.base_url: str = (base_url or os.getenv("SEELE_API_BASE") or DEFAULT_BASE_URL).rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        # task_id -> {kind: "gen"|"job", cached_result: dict|None, created_at: float}
        self._task_meta: Dict[str, Dict[str, Any]] = {}

    def update_key(self, api_key: str, base_url: Optional[str] = None) -> None:
        self.api_key = (api_key or "").strip()
        if base_url:
            self.base_url = base_url.rstrip("/")

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
                headers={"User-Agent": "Mozilla/5.0"},
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        timeout_sec: int = 120,
    ) -> Dict[str, Any]:
        if not self.api_key:
            raise RuntimeError("API-ключ генерации не настроен. Обратитесь к администратору.")
        sess = await self._get_session()
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)
        url = f"{self.base_url}{path}"
        async with sess.request(
            method,
            url,
            json=json_body,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=timeout_sec),
        ) as resp:
            text = await resp.text()
            data: Dict[str, Any] = {}
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:
                pass

            if resp.status >= 400 or data.get("ok") is False:
                err_obj = data.get("error") if isinstance(data.get("error"), dict) else {}
                code = str(err_obj.get("code") or "")
                msg = str(err_obj.get("message") or text[:240] or f"HTTP {resp.status}")
                if code == "SUBSCRIPTION_REQUIRED":
                    raise RuntimeError("Эта модель требует активной подписки на ключе сервера.")
                if code == "UPSTREAM_BUSINESS_ERROR" and "Model name is not allowed" in msg:
                    raise RuntimeError("3D-сервер временно отклоняет задачи на тестовом окружении. Попробуйте позже.")
                raise RuntimeError(f"Ошибка сервера генерации ({resp.status}): {msg}")
            return data

    async def upload_file(
        self,
        data: bytes,
        filename: str = "reference.jpg",
        content_type: str = "image/jpeg",
    ) -> str:
        """Upload raw file bytes (<= 25 MiB) and return opaque file_id."""
        res = await self._request(
            "POST",
            "/v2/api/files",
            json_body={
                "filename": filename,
                "content_type": content_type,
                "size": len(data),
            },
            timeout_sec=30,
        )
        fdata = res.get("data") or {}
        file_id = str(fdata.get("file_id") or "")
        upload_url = str(fdata.get("upload_url") or "")
        upload_headers = dict(fdata.get("upload_headers") or {"Content-Type": content_type})
        if not file_id or not upload_url:
            raise RuntimeError("Сервер не вернул ссылку для загрузки файла.")

        sess = await self._get_session()
        async with sess.put(
            upload_url,
            data=data,
            headers=upload_headers,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as put_resp:
            if put_resp.status not in (200, 201, 204):
                raise RuntimeError(f"Ошибка загрузки референса (HTTP {put_resp.status}).")
        return file_id

    async def upload_public_media(
        self,
        data: bytes,
        filename: str = "ref.jpg",
        content_type: str = "image/jpeg",
        allow_data_url_fallback: bool = False,
    ) -> str:
        """Upload image or video bytes to a direct public HTTPS host returning HTTP 200 raw media.
        For images, falls back to inline base64 data URL if external upload fails."""
        sess = await self._get_session()
        ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"

        # 1. Primary: pomf.lain.la (direct HTTP 200 raw video/mp4 & image/jpeg, no interstitial)
        for attempt in range(2):
            try:
                form = aiohttp.FormData()
                form.add_field("files[]", data, filename=filename, content_type=content_type)
                async with sess.post(
                    "https://pomf.lain.la/upload.php",
                    data=form,
                    headers={"User-Agent": ua},
                    timeout=aiohttp.ClientTimeout(total=90),
                ) as resp:
                    if resp.status == 200:
                        j = json.loads(await resp.text())
                        files = j.get("files") or []
                        if files and isinstance(files[0].get("url"), str) and files[0]["url"].startswith("http"):
                            return files[0]["url"]
            except Exception as e:
                logger.warning(f"[openapi] public upload attempt {attempt + 1} failed: {e}")
                await asyncio.sleep(1)

        if allow_data_url_fallback:
            b64 = base64.b64encode(data).decode("ascii")
            return f"data:{content_type};base64,{b64}"

        raise RuntimeError("Не удалось загрузить файл-референс. Попробуйте повторить через несколько секунд.")

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_model = str(model_info.get("api_id") or "nanobanana")
        image_ids: List[str] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 0)
        if raw_imgs and max_refs > 0:
            raw_imgs = raw_imgs[:min(16, max_refs)]
            if status_cb:
                await status_cb(f"Загружаю референс-фото ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                mime = "image/png" if is_png else "image/jpeg"
                ext = "png" if is_png else "jpg"
                fid = await self.upload_file(img_b, filename=f"ref_{idx+1}.{ext}", content_type=mime)
                image_ids.append(fid)

        body: Dict[str, Any] = {
            "generation_model": api_model,
            "prompt": (prompt or "").strip(),
        }

        allowed_ratios = list(model_info.get("ratios") or [])
        if api_model.startswith("gpt-image"):
            body["aspect_ratio"] = _gpt_aspect_ratio(ratio)
        elif ratio in allowed_ratios:
            body["aspect_ratio"] = ratio
        elif allowed_ratios:
            body["aspect_ratio"] = str(model_info.get("default_ratio") or allowed_ratios[0])

        allowed_sizes = list(model_info.get("resolutions") or [])
        if allowed_sizes:
            req_sz = str(resolution or "").strip()
            matched = next((s for s in allowed_sizes if s.lower() == req_sz.lower()), "")
            chosen_sz = matched or str(model_info.get("default_resolution") or allowed_sizes[0])
            # Avoid 512px which upstream rejects on some NanoBanana builds
            if chosen_sz == "512" and "1K" in allowed_sizes:
                chosen_sz = "1K"
            body["image_size"] = chosen_sz

        if image_ids:
            body["image_ids"] = image_ids

        if status_cb:
            await status_cb("Генерирую изображение на сервере...")

        res = await self._request(
            "POST",
            "/v2/api/generations",
            json_body=body,
            extra_headers={"Idempotency-Key": str(uuid.uuid4())},
            timeout_sec=150,
        )
        gdata = res.get("data") or {}
        gen_id = str(gdata.get("generation_id") or uuid.uuid4().hex)
        st = str(gdata.get("status") or "").lower()

        cached: Optional[Dict[str, Any]] = None
        if st == "completed":
            result = gdata.get("result") or {}
            urls = list(result.get("urls") or [])
            url = urls[0] if urls else str(result.get("url") or "")
            cached = {"status": "succeeded", "progress": 100, "image_url": url, "imageUrl": url, "url": url}
        elif st in ("failed", "billing_failed"):
            err = gdata.get("error") or {}
            msg = str(err.get("message") or err.get("code") or "Генерация изображения не удалась.")
            if image_ids and ("check the information" in msg.lower() or err.get("code") == "IMAGE_GENERATION_FAILED"):
                raise RuntimeError(
                    "Редактирование фото по референсу временно недоступно на текущем сервере. "
                    "Вы можете сгенерировать фото по тексту или оживить это фото во вкладке «Видео»."
                )
            raise RuntimeError(msg)

        self._task_meta[gen_id] = {
            "kind": "gen",
            "media": "image",
            "cached": cached,
            "created_at": time.time(),
        }
        return gen_id

    async def create_video_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 5,
        resolution: str = "720p",
        ratio: str = "16:9",
        ref_images: Optional[List[bytes]] = None,
        ref_video_url: Optional[str] = None,
        ref_mode: str = "ref",
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_model = str(model_info.get("api_id") or "seedance2_fast_720p")
        gen_types = list(model_info.get("seele_generate_types") or ["text_to_video"])

        # Upload reference photos to direct public HTTPS URLs (with base64 data URL fallback).
        # Note: /v2/api/files image_ids is NOT resolved by video endpoints on the test server,
        # whereas first_frame_url / last_frame_url with HTTPS or data URLs work reliably.
        frame_urls: List[str] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 0)
        if raw_imgs and max_refs > 0:
            raw_imgs = raw_imgs[:min(2, max_refs)]
            if status_cb:
                await status_cb(f"Загружаю фото-референс ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                mime = "image/png" if is_png else "image/jpeg"
                ext = "png" if is_png else "jpg"
                url = await self.upload_public_media(
                    img_b,
                    filename=f"frame_{idx+1}.{ext}",
                    content_type=mime,
                    allow_data_url_fallback=True,
                )
                frame_urls.append(url)

        # Pick best generate_type
        if ref_video_url and frame_urls and "multimodal_reference" in gen_types:
            gtype = "multimodal_reference"
        elif ref_video_url and "video_edit" in gen_types:
            gtype = "video_edit"
        elif ref_video_url and "multimodal_reference" in gen_types:
            gtype = "multimodal_reference"
        elif len(frame_urls) >= 2 and "image_to_video_first_last_frame" in gen_types:
            gtype = "image_to_video_first_last_frame"
        elif len(frame_urls) >= 1 and "image_to_video_first_frame" in gen_types:
            gtype = "image_to_video_first_frame"
        else:
            gtype = "text_to_video"

        dmin = int(model_info.get("duration_min") or 4)
        dmax = int(model_info.get("duration_max") or 15)
        dur = max(dmin, min(dmax, int(duration or 5)))

        allowed_ratios = list(model_info.get("ratios") or ["16:9", "9:16", "1:1"])
        req_ratio = "adaptive" if (str(ratio or "").lower() == "auto" and "adaptive" in allowed_ratios) else ratio
        ar = req_ratio if req_ratio in allowed_ratios else str(model_info.get("default_ratio") or allowed_ratios[0])

        body: Dict[str, Any] = {
            "generation_model": api_model,
            "prompt": (prompt or "").strip(),
            "aspect_ratio": ar,
            "duration": dur,
            "generate_type": gtype,
        }

        allowed_res = list(model_info.get("seele_resolutions") or [])
        if allowed_res:
            req_r = str(resolution or "").strip().lower()
            matched_r = next((r for r in allowed_res if r.lower() == req_r), allowed_res[0])
            body["resolution"] = matched_r

        if frame_urls:
            body["first_frame_url"] = frame_urls[0]
            if len(frame_urls) >= 2 and gtype == "image_to_video_first_last_frame":
                body["last_frame_url"] = frame_urls[1]

        if ref_video_url:
            if gtype == "video_edit":
                body["video_url"] = ref_video_url
            elif gtype in ("multimodal_reference", "video_extend"):
                body["video_urls"] = [ref_video_url]

        if status_cb:
            await status_cb("Запускаю генерацию видео на сервере...")

        res = await self._request(
            "POST",
            "/v2/api/generations",
            json_body=body,
            extra_headers={"Idempotency-Key": str(uuid.uuid4())},
            timeout_sec=120,
        )
        gdata = res.get("data") or {}
        gen_id = str(gdata.get("generation_id") or "")
        if not gen_id:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")

        st = str(gdata.get("status") or "").lower()
        cached: Optional[Dict[str, Any]] = None
        if st == "completed":
            result = gdata.get("result") or {}
            urls = list(result.get("urls") or [])
            url = urls[0] if urls else str(result.get("url") or "")
            cached = {"status": "succeeded", "progress": 100, "video_url": url, "videoUrl": url, "url": url}
        elif st in ("failed", "billing_failed"):
            err = gdata.get("error") or {}
            raise RuntimeError(str(err.get("message") or err.get("code") or "Генерация видео не удалась."))

        self._task_meta[gen_id] = {
            "kind": "gen",
            "media": "video",
            "cached": cached,
            "created_at": time.time(),
        }
        return gen_id

    async def create_3d_task(
        self,
        model_info: dict,
        prompt: str,
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_model = str(model_info.get("api_id") or "hunyuan3d")
        file_ids: List[str] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        if raw_imgs:
            if status_cb:
                await status_cb(f"Загружаю референс-фото ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs[:4]):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                mime = "image/png" if is_png else "image/jpeg"
                ext = "png" if is_png else "jpg"
                fid = await self.upload_file(img_b, filename=f"ref_{idx+1}.{ext}", content_type=mime)
                file_ids.append(fid)

        body: Dict[str, Any] = {
            "prompt": (prompt or "").strip(),
            "model": "Seele02-flash",
            "engine": "threejs",
            "generation_model": api_model,
        }
        if file_ids:
            body["file_ids"] = file_ids

        if status_cb:
            await status_cb("Запускаю 3D-генерацию на сервере...")

        res = await self._request("POST", "/v2/api/jobs", json_body=body, timeout_sec=60)
        jdata = res.get("data") or {}
        job_id = str(jdata.get("job_id") or "")
        if not job_id:
            raise RuntimeError("Сервер не вернул ID 3D-задачи.")

        self._task_meta[job_id] = {
            "kind": "job",
            "media": "3d",
            "cached": None,
            "created_at": time.time(),
        }
        return job_id

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {"kind": "gen", "media": "video", "created_at": time.time()}
        if meta.get("cached"):
            out = meta["cached"]
            self._task_meta.pop(task_id, None)
            return out

        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))

        if meta.get("kind") == "job":
            res = await self._request("GET", f"/v2/api/jobs/{task_id}", timeout_sec=30)
            jdata = res.get("data") or {}
            st = str(jdata.get("status") or "").lower()
            if st == "finished":
                self._task_meta.pop(task_id, None)
                artifacts = list(jdata.get("artifacts") or [])
                all_urls: List[str] = []
                for art in artifacts:
                    for u in (art.get("urls") or []):
                        if isinstance(u, str) and u.startswith("http"):
                            all_urls.append(u)
                return {
                    "status": "succeeded",
                    "progress": 100,
                    "artifact_urls": all_urls,
                    "summary": str(jdata.get("summary") or ""),
                    "url": all_urls[0] if all_urls else "",
                }
            if st in ("failed", "error", "cancelled", "canceled"):
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": str(jdata.get("error") or "3D-генерация не удалась.")}
            pct = min(92, 12 + int((elapsed / 120.0) * 78))
            return {"status": "running", "progress": pct}

        # Direct generation polling (/v2/api/generations/{id})
        res = await self._request("GET", f"/v2/api/generations/{task_id}", timeout_sec=30)
        gdata = res.get("data") or {}
        st = str(gdata.get("status") or "").lower()
        if st == "completed":
            self._task_meta.pop(task_id, None)
            result = gdata.get("result") or {}
            urls = list(result.get("urls") or [])
            url = urls[0] if urls else str(result.get("url") or "")
            return {
                "status": "succeeded",
                "progress": 100,
                "video_url": url,
                "videoUrl": url,
                "image_url": url,
                "imageUrl": url,
                "url": url,
            }
        if st in ("failed", "billing_failed", "error", "cancelled", "canceled"):
            self._task_meta.pop(task_id, None)
            err = gdata.get("error") or {}
            msg = str(err.get("message") or err.get("code") or "Генерация не удалась на сервере.")
            return {"status": "failed", "error": msg}

        if st == "queued":
            return {"status": "queued", "progress": min(22, 8 + int(elapsed))}
        est = 25.0 if meta.get("media") == "image" else 90.0
        return {"status": "running", "progress": min(94, 18 + int((elapsed / est) * 74))}

    get_task_status = get_task

    def get_full_url(self, media_url: str) -> str:
        return str(media_url or "")

    async def download_media(self, url: str) -> bytes:
        sess = await self._get_session()
        async with sess.get(url, timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Ошибка скачивания результата (HTTP {resp.status}).")
            return await resp.read()

    async def download_video(self, url: str) -> bytes:
        return await self.download_media(url)

    async def download_image(self, url: str) -> bytes:
        return await self.download_media(url)
