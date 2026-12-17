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
import re
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://test-openapi.seeles.ai"
DEFAULT_WEB_BASE_URL = "https://test.seeles.ai"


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
        web_auth_token: Optional[str] = None,
        web_base_url: Optional[str] = None,
    ):
        self.api_key: str = (api_key or os.getenv("SEELE_API_KEY") or "").strip()
        self.base_url: str = (base_url or os.getenv("SEELE_API_BASE") or DEFAULT_BASE_URL).rstrip("/")
        self.web_auth_token: str = (web_auth_token or os.getenv("SEELE_WEB_AUTH_TOKEN") or "").strip()
        self.web_base_url: str = (web_base_url or os.getenv("SEELE_WEB_BASE") or DEFAULT_WEB_BASE_URL).rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        # task_id -> {kind: "gen"|"job"|"workspace", cached_result: dict|None, created_at: float}
        self._task_meta: Dict[str, Dict[str, Any]] = {}

    def update_key(self, api_key: str, base_url: Optional[str] = None) -> None:
        self.api_key = (api_key or "").strip()
        if base_url:
            self.base_url = base_url.rstrip("/")

    def update_web_token(self, token: str, web_base_url: Optional[str] = None) -> None:
        self.web_auth_token = (token or "").strip().strip("'\"")
        if web_base_url:
            self.web_base_url = web_base_url.rstrip("/")

    def _web_headers(self) -> Dict[str, str]:
        return {
            "x-auth": self.web_auth_token,
            "x-client": "pc",
            "x-channel": "pc",
            "x-version": "0.0.0",
            "x-tag": "",
            "Accept-Language": "en-US",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "request_id": str(uuid.uuid4()),
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
            "Origin": self.web_base_url,
            "Referer": f"{self.web_base_url}/",
        }

    async def upload_workspace_file(
        self,
        data: bytes,
        filename: str = "ref.jpg",
        content_type: str = "image/jpeg",
    ) -> str:
        """Upload a reference file to workspace storage and return its clean readUrl."""
        if not self.web_auth_token:
            raise RuntimeError("Токен воркспейса не настроен. Обратитесь к администратору.")
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "jpg"
        safe_name = f"{uuid.uuid4().hex}.{ext}"
        sess = await self._get_session()
        async with sess.get(
            f"{self.web_base_url}/api/v1/file/generateUploadUrl?fileName={safe_name}&extendedExpiry=false",
            headers=self._web_headers(),
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            res = await resp.json()
            if resp.status >= 400 or res.get("code") != 0:
                raise RuntimeError("Не удалось получить ссылку для загрузки референса.")
            udata = res.get("data") or {}
            upload_url = str(udata.get("uploadUrl") or "")
            read_url = str(udata.get("readUrl") or "")
            if not upload_url or not read_url:
                raise RuntimeError("Сервер не вернул ссылку загрузки референса.")
        async with sess.put(
            upload_url,
            data=data,
            headers={"Content-Type": content_type},
            timeout=aiohttp.ClientTimeout(total=120),
        ) as put_resp:
            if put_resp.status not in (200, 201, 204):
                raise RuntimeError(f"Ошибка загрузки референса (HTTP {put_resp.status}).")
        return read_url.split("?", 1)[0]

    async def create_workspace_video_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 5,
        resolution: str = "720p",
        ratio: str = "9:16",
        ref_images: Optional[List[bytes]] = None,
        ref_video: Optional[bytes] = None,
        ref_video_url: Optional[str] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        """Create a brand-new clean workspace for every generation and invoke the target model (e.g. Seedance 2.5 up to 30s)."""
        if not self.web_auth_token:
            raise RuntimeError("Токен сессии для 30-секундной генерации не настроен. Обновите через /token.")

        sess = await self._get_session()
        if status_cb:
            await status_cb("Создаю новый воркспейс для генерации...")

        # 1. Always create a brand new workspace (with automatic retries on transient 502/503/504)
        canvas_id = ""
        last_status = 0
        for attempt in range(1, 5):
            try:
                async with sess.post(
                    f"{self.web_base_url}/api/v1/app/canvas/create",
                    headers=self._web_headers(),
                    json={"engineType": "unknown"},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    last_status = resp.status
                    raw_txt = await resp.text()
                    try:
                        cres = json.loads(raw_txt)
                    except Exception:
                        cres = {}
                    if resp.status == 401 or cres.get("code") in (401, 1001, 1002):
                        raise RuntimeError("Сессия генерации истекла. Администратору нужно обновить токен через /token.")
                    if resp.status in (500, 502, 503, 504) and attempt < 4:
                        logger.warning(f"[workspace] canvas/create HTTP {resp.status} (attempt {attempt}/4), retrying...")
                        await asyncio.sleep(3 * attempt)
                        continue
                    if resp.status >= 400 or cres.get("code") != 0:
                        raise RuntimeError(f"Не удалось создать рабочее пространство (HTTP {resp.status}).")
                    canvas_id = str((cres.get("data") or {}).get("id") or "")
                    if canvas_id:
                        break
            except RuntimeError:
                raise
            except Exception as e:
                if attempt < 4:
                    logger.warning(f"[workspace] canvas/create error (attempt {attempt}/4): {e}")
                    await asyncio.sleep(3 * attempt)
                    continue
                raise RuntimeError(f"Сетевая ошибка при создании рабочего пространства: {e}")
        if not canvas_id:
            raise RuntimeError(f"Сервер временно недоступен (HTTP {last_status or 503}). Повторите через несколько секунд.")

        # 2. Upload reference images & video if provided
        file_urls: List[str] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 2)
        if raw_imgs and max_refs > 0:
            raw_imgs = raw_imgs[:min(2, max_refs)]
            if status_cb:
                await status_cb(f"Загружаю фото-референс ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                mime = "image/png" if is_png else "image/jpeg"
                ext = "png" if is_png else "jpg"
                url = await self.upload_workspace_file(img_b, filename=f"frame_{idx+1}.{ext}", content_type=mime)
                file_urls.append(url)

        has_vid_ref = False
        if ref_video:
            if status_cb:
                await status_cb("Загружаю видео-референс в воркспейс...")
            vurl = await self.upload_workspace_file(ref_video, filename="ref.mp4", content_type="video/mp4")
            file_urls.append(vurl)
            has_vid_ref = True
        elif ref_video_url:
            file_urls.append(ref_video_url)
            has_vid_ref = True

        dmin = int(model_info.get("duration_min") or 4)
        dmax = int(model_info.get("duration_max") or 30)
        dur = max(dmin, min(dmax, int(duration or 5)))

        allowed_ratios = list(model_info.get("ratios") or ["9:16", "16:9", "1:1"])
        req_ratio = "adaptive" if (str(ratio or "").lower() == "auto" and "adaptive" in allowed_ratios) else ratio
        ar = req_ratio if req_ratio in allowed_ratios else str(model_info.get("default_ratio") or "9:16")

        api_model = str(model_info.get("api_id") or "seedance2_5_720p")
        model_label = str(model_info.get("name") or "Seedance 2.5")
        if has_vid_ref:
            gtype_hint = "multimodal_reference (use the attached video as video_urls reference and any attached image as reference)"
            dur_line = f"- duration: auto / follow input video (for video editing omit duration or set -1; otherwise {dur} seconds)"
            ar_line = "- aspect_ratio: adaptive"
        elif len(file_urls) >= 2:
            gtype_hint = "image_to_video_first_last_frame (use the 1st attached image as first_frame and 2nd attached image as last_frame)"
            dur_line = f"- duration: {dur} seconds"
            ar_line = f"- aspect_ratio: {ar}"
        elif len(file_urls) == 1:
            gtype_hint = "image_to_video_first_frame (use the attached image as first_frame)"
            dur_line = f"- duration: {dur} seconds"
            ar_line = f"- aspect_ratio: {ar}"
        else:
            gtype_hint = "text_to_video"
            dur_line = f"- duration: {dur} seconds"
            ar_line = f"- aspect_ratio: {ar}"

        agent_prompt = (
            f"Generate a video directly using model_choice `{api_model}` ({model_label}). "
            f"Do NOT ask any clarifying questions and do NOT explain — immediately execute the video generation tool with these exact parameters:\n"
            f"- model_choice: {api_model}\n"
            f"- generate_type: {gtype_hint}\n"
            f"{dur_line}\n"
            f"{ar_line}\n"
            f"- resolution: {resolution or '720p'}\n"
            f"- prompt: {(prompt or '').strip()}"
        )

        if status_cb:
            await status_cb(f"Запускаю {model_label} ({dur} сек) в новом воркспейсе...")

        payload = {
            "canvasId": canvas_id,
            "session_canvas_id": canvas_id,
            "platform": "pc",
            "message": agent_prompt,
            "fileUrlList": file_urls,
            "select_obj_list": [],
            "from_inspiration": False,
            "engineType": "unknown",
            "mode": "agent",
            "selectModel": "Seele03-flash",
            "select_model": "Seele03-flash",
            "user_lang": "en-US",
            "version": "2026-01-12",
        }
        turn_id = ""
        for attempt in range(1, 4):
            async with sess.post(
                f"{self.web_base_url}/api/v1/app/canvas/sendMessage",
                headers=self._web_headers(),
                json=payload,
                timeout=aiohttp.ClientTimeout(total=45),
            ) as resp:
                stxt = await resp.text()
                try:
                    sres = json.loads(stxt)
                except Exception:
                    sres = {}
                if resp.status in (500, 502, 503, 504) and attempt < 3:
                    logger.warning(f"[workspace] sendMessage HTTP {resp.status} (attempt {attempt}/3), retrying...")
                    await asyncio.sleep(3 * attempt)
                    continue
                if resp.status >= 400 or sres.get("code") != 0:
                    raise RuntimeError(f"Ошибка запуска генерации в воркспейсе (HTTP {resp.status}).")
                turn_id = str((sres.get("data") or {}).get("turnId") or "")
                break

        self._task_meta[canvas_id] = {
            "kind": "workspace",
            "media": "video",
            "turn_id": turn_id,
            "duration": dur,
            "cached": None,
            "created_at": time.time(),
            "idle_polls": 0,
            "input_urls": {u.split("?", 1)[0] for u in file_urls if isinstance(u, str)},
            "input_names": {u.split("?", 1)[0].rsplit("/", 1)[-1] for u in file_urls if isinstance(u, str)},
        }
        return canvas_id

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
        last_err = ""
        for attempt in range(1, 4):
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
                    low_m = msg.lower()
                    if (resp.status in (500, 502, 503, 504) or "service unavailable" in low_m or "upstream request failed" in low_m) and attempt < 3:
                        logger.warning(f"[openapi] {method} {path} transient error ({resp.status}: {msg[:80]}), retry {attempt}/3...")
                        last_err = msg
                        await asyncio.sleep(2 * attempt)
                        continue
                    if code == "SUBSCRIPTION_REQUIRED":
                        raise RuntimeError("Эта модель требует активной подписки на ключе сервера.")
                    if code == "UPSTREAM_BUSINESS_ERROR" and "Model name is not allowed" in msg:
                        raise RuntimeError("3D-сервер временно отклоняет задачи на тестовом окружении. Попробуйте позже.")
                    raise RuntimeError(f"Ошибка сервера генерации ({resp.status}): {msg}")
                return data
        raise RuntimeError(f"Сервер генерации временно недоступен: {last_err}")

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

    async def create_workspace_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        """Fallback/photo-ref image generation via a fresh workspace (supports photo references & bypasses 502)."""
        if not self.web_auth_token:
            raise RuntimeError("Сессия генерации изображений не настроена.")
        sess = await self._get_session()
        if status_cb:
            await status_cb("Создаю новый воркспейс для генерации фото...")

        canvas_id = ""
        for attempt in range(1, 4):
            async with sess.post(
                f"{self.web_base_url}/api/v1/app/canvas/create",
                headers=self._web_headers(),
                json={"engineType": "unknown"},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                raw_txt = await resp.text()
                cres = json.loads(raw_txt) if raw_txt.strip().startswith("{") else {}
                if resp.status in (500, 502, 503, 504) and attempt < 3:
                    await asyncio.sleep(2 * attempt)
                    continue
                if resp.status >= 400 or cres.get("code") != 0:
                    raise RuntimeError(f"Не удалось создать рабочее пространство для фото (HTTP {resp.status}).")
                canvas_id = str((cres.get("data") or {}).get("id") or "")
                break
        if not canvas_id:
            raise RuntimeError("Сервер не вернул ID рабочего пространства для фото.")

        file_urls: List[str] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        if raw_imgs:
            if status_cb:
                await status_cb(f"Загружаю референс-фото ({min(4, len(raw_imgs))})...")
            for idx, img_b in enumerate(raw_imgs[:4]):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                u = await self.upload_workspace_file(
                    img_b,
                    filename=f"ref_{idx+1}.{'png' if is_png else 'jpg'}",
                    content_type="image/png" if is_png else "image/jpeg",
                )
                file_urls.append(u)

        api_model = str(model_info.get("api_id") or "nanobanana_pro")
        model_label = str(model_info.get("name") or api_model)
        ref_note = "Use the attached reference image(s) directly in the image generation/editing tool." if file_urls else ""
        agent_prompt = (
            f"Generate an image immediately using model_choice `{api_model}` ({model_label}). "
            f"Do NOT ask clarifying questions — invoke the image generation tool right away with:\n"
            f"- model_choice: {api_model}\n"
            f"- aspect_ratio: {ratio or '1:1'}\n"
            f"- image_size: {resolution or '1K'}\n"
            f"{ref_note}\n"
            f"- prompt: {(prompt or '').strip()}"
        )
        if status_cb:
            await status_cb(f"Генерирую фото ({model_label})...")

        payload = {
            "canvasId": canvas_id,
            "session_canvas_id": canvas_id,
            "platform": "pc",
            "message": agent_prompt,
            "fileUrlList": file_urls,
            "select_obj_list": [],
            "from_inspiration": False,
            "engineType": "unknown",
            "mode": "agent",
            "selectModel": "Seele03-flash",
            "select_model": "Seele03-flash",
            "user_lang": "en-US",
            "version": "2026-01-12",
        }
        turn_id = ""
        for attempt in range(1, 4):
            async with sess.post(
                f"{self.web_base_url}/api/v1/app/canvas/sendMessage",
                headers=self._web_headers(),
                json=payload,
                timeout=aiohttp.ClientTimeout(total=45),
            ) as resp:
                stxt = await resp.text()
                sres = json.loads(stxt) if stxt.strip().startswith("{") else {}
                if resp.status in (500, 502, 503, 504) and attempt < 3:
                    await asyncio.sleep(2 * attempt)
                    continue
                if resp.status >= 400 or sres.get("code") != 0:
                    raise RuntimeError(f"Ошибка запуска генерации фото (HTTP {resp.status}).")
                turn_id = str((sres.get("data") or {}).get("turnId") or "")
                break

        self._task_meta[canvas_id] = {
            "kind": "workspace",
            "media": "image",
            "turn_id": turn_id,
            "duration": 5,
            "cached": None,
            "created_at": time.time(),
            "idle_polls": 0,
            "input_urls": {u.split("?", 1)[0] for u in file_urls if isinstance(u, str)},
            "input_names": {u.split("?", 1)[0].rsplit("/", 1)[-1] for u in file_urls if isinstance(u, str)},
        }
        return canvas_id

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        raw_imgs = [b for b in (ref_images or []) if b]
        # Photo-reference editing uses workspace (OpenAPI image_ids is broken on staging)
        if raw_imgs and self.web_auth_token:
            return await self.create_workspace_image_task(
                model_info=model_info,
                prompt=prompt,
                ratio=ratio,
                resolution=resolution,
                ref_images=raw_imgs,
                status_cb=status_cb,
            )

        api_model = str(model_info.get("api_id") or "nanobanana")
        image_ids: List[str] = []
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
            if chosen_sz == "512" and "1K" in allowed_sizes:
                chosen_sz = "1K"
            body["image_size"] = chosen_sz

        if image_ids:
            body["image_ids"] = image_ids

        if status_cb:
            await status_cb("Генерирую изображение на сервере...")

        try:
            res = await self._request(
                "POST",
                "/v2/api/generations",
                json_body=body,
                extra_headers={"Idempotency-Key": str(uuid.uuid4())},
                timeout_sec=150,
            )
        except Exception as img_err:
            # If OpenAPI returns 502/unavailable, automatically fall back to workspace image generation!
            if self.web_auth_token and any(k in str(img_err).lower() for k in ("502", "503", "504", "unavailable", "upstream")):
                logger.warning(f"[openapi] image {api_model} failed ({img_err}), falling back to workspace...")
                return await self.create_workspace_image_task(
                    model_info=model_info,
                    prompt=prompt,
                    ratio=ratio,
                    resolution=resolution,
                    ref_images=raw_imgs,
                    status_cb=status_cb,
                )
            raise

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
            if self.web_auth_token and ("upstream" in msg.lower() or "unavailable" in msg.lower() or err.get("code") == "IMAGE_GENERATION_FAILED"):
                logger.warning(f"[openapi] image {api_model} status=failed ({msg}), falling back to workspace...")
                return await self.create_workspace_image_task(
                    model_info=model_info,
                    prompt=prompt,
                    ratio=ratio,
                    resolution=resolution,
                    ref_images=raw_imgs,
                    status_cb=status_cb,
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
        ref_video: Optional[bytes] = None,
        ref_video_url: Optional[str] = None,
        ref_mode: str = "ref",
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        # Route workspace-backed models (e.g. Seedance 2.5 up to 30s) to a fresh workspace per generation.
        # NOTE: Workspace agent blocks multimodal_reference / video refs on seedance2_5_720p,
        # whereas direct OpenAPI supports video_urls + image_urls (including 4-30s input videos).
        # If workspace temporarily returns 502/503 and duration <= 15s, seamlessly fall back to direct OpenAPI.
        use_workspace = (model_info.get("workspace_only") or int(duration or 5) > 15) and bool(self.web_auth_token)
        if ref_video or ref_video_url:
            use_workspace = False

        if use_workspace:
            try:
                return await self.create_workspace_video_task(
                    model_info=model_info,
                    prompt=prompt,
                    duration=duration,
                    resolution=resolution,
                    ratio=ratio,
                    ref_images=ref_images,
                    ref_video=ref_video,
                    ref_video_url=ref_video_url,
                    status_cb=status_cb,
                )
            except Exception as ws_err:
                if int(duration or 5) <= 15 and self.api_key and any(c in str(ws_err) for c in ("502", "503", "504", "недоступен")):
                    logger.warning(f"[workspace] transient error ({ws_err}), falling back to direct OpenAPI for {duration}s")
                else:
                    raise

        api_model = str(model_info.get("api_id") or "seedance2_fast_720p")
        gen_types = list(model_info.get("seele_generate_types") or ["text_to_video"])

        if ref_video and not ref_video_url and model_info.get("video_ref"):
            if status_cb:
                await status_cb("Загружаю видео-референс...")
            ref_video_url = await self.upload_public_media(
                ref_video,
                filename="ref.mp4",
                content_type="video/mp4",
            )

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

        # Seedance 2.5 requires aspect_ratio='adaptive' and omitted duration (auto/-1)
        # when editing/referencing an input video via multimodal_reference.
        if api_model.startswith("seedance2_5") and ref_video_url:
            body["aspect_ratio"] = "adaptive"
            body.pop("duration", None)

        allowed_res = list(model_info.get("seele_resolutions") or [])
        if allowed_res:
            req_r = str(resolution or "").strip().lower()
            matched_r = next((r for r in allowed_res if r.lower() == req_r), allowed_res[0])
            body["resolution"] = matched_r

        if frame_urls:
            if gtype == "multimodal_reference":
                body["image_urls"] = frame_urls
            else:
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

        if meta.get("kind") == "workspace":
            sess = await self._get_session()
            # 1. Check canvas assets for completed MP4
            assets: List[Dict[str, Any]] = []
            try:
                async with sess.post(
                    f"{self.web_base_url}/api/v1/app/canvas/assets/page",
                    headers=self._web_headers(),
                    json={"canvasId": task_id, "current": 1, "size": 50},
                    timeout=aiohttp.ClientTimeout(total=25),
                ) as resp:
                    if resp.status == 200:
                        adata = json.loads(await resp.text())
                        assets = (adata.get("data") or {}).get("assets") or []
            except Exception:
                assets = []
            want_image = meta.get("media") == "image"
            input_urls = set(meta.get("input_urls") or ())
            input_names = set(meta.get("input_names") or ())

            def _is_input_ref(url_str: str) -> bool:
                base = (url_str or "").split("?", 1)[0]
                if base in input_urls:
                    return True
                fname = base.rsplit("/", 1)[-1]
                if fname and fname in input_names:
                    return True
                # Also skip generic user-upload paths when waiting for a generated output
                if "/user_upload/" in base.lower() or "/uploads/" in base.lower():
                    return True
                return False

            for a in assets:
                ext = a.get("ext") or {}
                # Skip assets explicitly marked as user-uploaded inputs
                src_tag = str(a.get("source") or ext.get("source") or a.get("assetsSource") or "").lower()
                if src_tag in ("upload", "user_upload", "input", "reference"):
                    continue
                u = str(a.get("assetsUrl") or "")
                cand_urls = [u] + [str(x) for x in (ext.get("urls") or []) if isinstance(x, str)]
                for cu in cand_urls:
                    if not cu.startswith("http") or _is_input_ref(cu):
                        continue
                    cl = cu.lower()
                    if want_image:
                        if any(cl.split("?", 1)[0].endswith(e) for e in (".png", ".jpg", ".jpeg", ".webp")) or ext.get("type") in ("images", "image") or ext.get("category") in ("images", "image"):
                            self._task_meta.pop(task_id, None)
                            return {
                                "status": "succeeded",
                                "progress": 100,
                                "image_url": cu,
                                "imageUrl": cu,
                                "url": cu,
                            }
                    else:
                        if ".mp4" in cl or ext.get("type") == "videos" or ext.get("category") == "videos":
                            self._task_meta.pop(task_id, None)
                            return {
                                "status": "succeeded",
                                "progress": 100,
                                "video_url": cu,
                                "videoUrl": cu,
                                "url": cu,
                            }

            # 2. Check session generationStatus
            gen_st = 1
            session_checked = False
            try:
                async with sess.get(
                    f"{self.web_base_url}/api/v1/ugc/canvas/sessions/{task_id}",
                    headers=self._web_headers(),
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as sresp:
                    if sresp.status == 200:
                        sdata = json.loads(await sresp.text())
                        sessions = sdata.get("data") or []
                        if sessions:
                            gen_st = int(sessions[0].get("generationStatus") or 0)
                            session_checked = True
            except Exception:
                pass

            if session_checked and gen_st == 0 and elapsed > 45:
                # Check turn history: may already have an MP4 link OR still have running/creating tool calls!
                turn_id = meta.get("turn_id") or ""
                still_running_tool = False
                if turn_id:
                    try:
                        async with sess.get(
                            f"{self.web_base_url}/api/v1/app/canvas/conversation/turn/history?canvasId={task_id}&session_canvas_id={task_id}&turnId={turn_id}",
                            headers=self._web_headers(),
                            timeout=aiohttp.ClientTimeout(total=20),
                        ) as tresp:
                            if tresp.status == 200:
                                ttxt = await tresp.text()
                                if want_image:
                                    for cu in re.findall(r"https://[^\s\"'\\]+\.(?:png|jpg|jpeg|webp)(?:\?[^\s\"'\\]+)?", ttxt, flags=re.IGNORECASE):
                                        if not _is_input_ref(cu) and "avatar" not in cu.lower():
                                            self._task_meta.pop(task_id, None)
                                            return {
                                                "status": "succeeded",
                                                "progress": 100,
                                                "image_url": cu,
                                                "imageUrl": cu,
                                                "url": cu,
                                            }
                                else:
                                    for cu in re.findall(r"https://[^\s\"'\\]+\.mp4(?:\?[^\s\"'\\]+)?", ttxt, flags=re.IGNORECASE):
                                        if not _is_input_ref(cu):
                                            self._task_meta.pop(task_id, None)
                                            return {
                                                "status": "succeeded",
                                                "progress": 100,
                                                "video_url": cu,
                                                "videoUrl": cu,
                                                "url": cu,
                                            }
                                if '"status":"running"' in ttxt or '"status":"creating"' in ttxt:
                                    still_running_tool = True
                    except Exception:
                        still_running_tool = True
                if still_running_tool:
                    meta["idle_polls"] = 0
                else:
                    meta["idle_polls"] = int(meta.get("idle_polls") or 0) + 1
                    if elapsed > 180 and meta["idle_polls"] >= 12:
                        self._task_meta.pop(task_id, None)
                        return {
                            "status": "failed",
                            "error": "Генерация в воркспейсе завершилась без результата. Попробуйте повторить или уточнить промпт.",
                        }
            else:
                meta["idle_polls"] = 0

            dur_est = 35.0 if want_image else max(120.0, float(meta.get("duration") or 16) * 14.0)
            pct = min(96, 8 + int((elapsed / dur_est) * 87))
            return {"status": "running", "progress": pct}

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
