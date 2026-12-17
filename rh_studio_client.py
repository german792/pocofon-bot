"""
Async client for the multi-ref MiniMax H3 & character replacement server (http://43.137.0.233:8080).
Supports:
  - MiniMax H3 Multi-Ref (/api/rh/upload, /api/rh/generate, /api/rh/board, /api/rh/task, /api/rh/download)
    up to 9 reference images, video reference, audio reference, 5-15s
  - Auto Character Replace (/api/replace/generate, /api/replace/task)
  - Person Swap (/api/person/generate, /api/person/task)
"""

import asyncio
import json
import logging
import os
import time
import urllib.parse
from typing import Any, Awaitable, Callable, Dict, List, Optional

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_RH_BASE_URL = "http://43.137.0.233:8080"

RATIO_TO_RH = {
    "9:16": "9:16 (Portrait Widescreen)",
    "16:9": "16:9 (Widescreen)",
    "1:1": "1:1 (Square)",
    "4:3": "4:3 (Standard)",
    "3:4": "3:4 (Portrait Standard)",
    "3:2": "3:2 (Photo)",
    "2:3": "2:3 (Portrait Photo)",
    "21:9": "21:9 (Ultrawide)",
}


def _extract_video_url(data: Any) -> str:
    if isinstance(data, str):
        return data if data.startswith("http") and ".mp4" in data.lower() else ""
    if isinstance(data, list):
        for item in data:
            found = _extract_video_url(item)
            if found:
                return found
        return ""
    if isinstance(data, dict):
        for k in ("video_url", "videoUrl", "output_url", "fileUrl", "url"):
            v = data.get(k)
            if isinstance(v, str) and v.startswith("http"):
                return v
        for v in data.values():
            found = _extract_video_url(v)
            if found:
                return found
    return ""


class RHStudioClient:
    """Async client for http://43.137.0.233:8080 (MiniMax H3 Multi-Ref, Replace, Person Swap)."""

    def __init__(self, base_url: Optional[str] = None):
        self.base_url: str = (base_url or os.getenv("RH_STUDIO_BASE_URL") or DEFAULT_RH_BASE_URL).rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        # task_id -> {mode: "rh"|"replace"|"person", job_id: str, rh_task_id: str, created_at: float}
        self._task_meta: Dict[str, Dict[str, Any]] = {}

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

    async def upload_rh_file(
        self,
        data: bytes,
        filename: str = "ref.jpg",
        content_type: str = "image/jpeg",
    ) -> str:
        sess = await self._get_session()
        form = aiohttp.FormData()
        form.add_field("file", data, filename=filename, content_type=content_type)
        async with sess.post(
            f"{self.base_url}/api/rh/upload",
            data=form,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as resp:
            txt = await resp.text()
            try:
                j = json.loads(txt)
            except Exception:
                j = {}
            if resp.status >= 400 or not j.get("url"):
                detail = j.get("detail") or j.get("msg") or txt[:200]
                raise RuntimeError(f"Ошибка загрузки файла-референса ({resp.status}): {detail}")
            return str(j["url"])

    async def create_video_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 6,
        ratio: str = "9:16",
        ref_images: Optional[List[bytes]] = None,
        ref_video: Optional[bytes] = None,
        audio_bytes: Optional[bytes] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        api_id = str(model_info.get("api_id") or "rh_minimax_h3")
        raw_imgs = [b for b in (ref_images or []) if b]
        sess = await self._get_session()

        if api_id == "rh_replace":
            if not ref_video or not raw_imgs:
                raise RuntimeError("Для замены персонажа прикрепите и видео, и фото персонажа.")
            if status_cb:
                await status_cb("Отправляю видео и фото на замену персонажа...")
            form = aiohttp.FormData()
            form.add_field("video", ref_video, filename="source.mp4", content_type="video/mp4")
            is_png = raw_imgs[0][:8] == b"\x89PNG\r\n\x1a\n"
            form.add_field(
                "image",
                raw_imgs[0],
                filename="person.png" if is_png else "person.jpg",
                content_type="image/png" if is_png else "image/jpeg",
            )
            dur = max(3, min(15, int(duration or 5)))
            form.add_field("dance_seconds", str(dur))
            form.add_field("skip_seconds", "0")
            form.add_field("frame_rate", "20")
            form.add_field("instance_type", "plus")
            form.add_field("glasses", "1")
            form.add_field("face_enhance", "1")
            form.add_field("strength", "strong")
            form.add_field("prompt", (prompt or "").strip())
            async with sess.post(f"{self.base_url}/api/replace/generate", data=form, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                txt = await resp.text()
                j = json.loads(txt) if txt.strip().startswith("{") else {}
                if resp.status >= 400:
                    raise RuntimeError(f"Ошибка запуска замены персонажа ({resp.status}): {j.get('detail') or txt[:200]}")
                tid = str(j.get("task_id") or j.get("taskId") or j.get("id") or "")
                if not tid:
                    raise RuntimeError("Сервер не вернул ID задачи замены персонажа.")
                self._task_meta[tid] = {"mode": "replace", "created_at": time.time()}
                return tid

        if api_id == "rh_person":
            if not ref_video or not raw_imgs:
                raise RuntimeError("Для Person Swap прикрепите и видео, и фото человека.")
            if status_cb:
                await status_cb("Отправляю видео и фото на Person Swap...")
            form = aiohttp.FormData()
            form.add_field("video", ref_video, filename="source.mp4", content_type="video/mp4")
            is_png = raw_imgs[0][:8] == b"\x89PNG\r\n\x1a\n"
            form.add_field(
                "image",
                raw_imgs[0],
                filename="person.png" if is_png else "person.jpg",
                content_type="image/png" if is_png else "image/jpeg",
            )
            form.add_field("instance_type", "standard")
            async with sess.post(f"{self.base_url}/api/person/generate", data=form, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                txt = await resp.text()
                j = json.loads(txt) if txt.strip().startswith("{") else {}
                if resp.status >= 400:
                    raise RuntimeError(f"Ошибка запуска Person Swap ({resp.status}): {j.get('detail') or txt[:200]}")
                tid = str(j.get("task_id") or j.get("taskId") or j.get("id") or "")
                if not tid:
                    raise RuntimeError("Сервер не вернул ID задачи Person Swap.")
                self._task_meta[tid] = {"mode": "person", "created_at": time.time()}
                return tid

        # Default: MiniMax H3 Multi-Ref (/api/rh/generate)
        ar = RATIO_TO_RH.get(str(ratio or "9:16"), "9:16 (Portrait Widescreen)")
        dur = max(5, min(15, int(duration or 6)))
        body: Dict[str, Any] = {
            "prompt": (prompt or "").strip(),
            "aspectRatio": ar,
            "duration": dur,
        }

        if raw_imgs:
            if status_cb:
                await status_cb(f"Загружаю фото-референсы ({min(9, len(raw_imgs))})...")
            for idx, img_b in enumerate(raw_imgs[:9]):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                u = await self.upload_rh_file(
                    img_b,
                    filename=f"ref_{idx+1}.{'png' if is_png else 'jpg'}",
                    content_type="image/png" if is_png else "image/jpeg",
                )
                body[f"image{idx+1}"] = u

        if ref_video:
            if status_cb:
                await status_cb("Загружаю видео-референс...")
            vurl = await self.upload_rh_file(ref_video, filename="ref.mp4", content_type="video/mp4")
            body["video1"] = vurl

        if audio_bytes:
            if status_cb:
                await status_cb("Загружаю аудио-референс...")
            aurl = await self.upload_rh_file(audio_bytes, filename="ref.mp3", content_type="audio/mpeg")
            body["audio1"] = aurl

        if status_cb:
            await status_cb("Отправляю задачу MiniMax H3 Multi-Ref...")

        async with sess.post(
            f"{self.base_url}/api/rh/generate",
            json=body,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            txt = await resp.text()
            try:
                j = json.loads(txt)
            except Exception:
                j = {}
            if resp.status >= 400:
                detail = j.get("detail") or j.get("msg") or txt[:240]
                raise RuntimeError(f"Ошибка запуска генерации ({resp.status}): {detail}")
            job_id = str(j.get("jobId") or "")
            rh_task_id = str(j.get("taskId") or "")
            tid = job_id or rh_task_id
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {
                "mode": "rh",
                "job_id": job_id,
                "rh_task_id": rh_task_id,
                "created_at": time.time(),
            }
            return tid

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {"mode": "rh", "job_id": task_id, "rh_task_id": "", "created_at": time.time()}
        mode = meta.get("mode", "rh")
        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))
        sess = await self._get_session()

        if mode in ("replace", "person"):
            ep = "/api/replace/task" if mode == "replace" else "/api/person/task"
            async with sess.get(f"{self.base_url}{ep}", params={"task_id": task_id}, timeout=aiohttp.ClientTimeout(total=25)) as resp:
                j = json.loads(await resp.text())
            st = str(j.get("status") or j.get("state") or "").upper()
            vurl = _extract_video_url(j)
            if st in ("SUCCESS", "SUCCEEDED", "COMPLETED", "DONE") and vurl:
                self._task_meta.pop(task_id, None)
                return {"status": "succeeded", "progress": 100, "video_url": vurl, "videoUrl": vurl, "url": vurl}
            if st in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
                self._task_meta.pop(task_id, None)
                err = str(j.get("error_msg") or j.get("error") or j.get("msg") or j.get("status_text") or "Генерация не удалась.")
                return {"status": "failed", "error": err}
            pct = min(94, 12 + int((elapsed / 180.0) * 80))
            return {"status": "queued" if st == "QUEUED" else "running", "progress": pct}

        # RH V2 board polling (finds job by jobId or taskId)
        try:
            async with sess.get(f"{self.base_url}/api/rh/board", timeout=aiohttp.ClientTimeout(total=25)) as resp:
                if resp.status == 200:
                    board = json.loads(await resp.text())
                    jobs = board.get("jobs") or []
                    jid = meta.get("job_id") or task_id
                    rtid = meta.get("rh_task_id") or ""
                    for jb in jobs:
                        if (jid and jb.get("jobId") == jid) or (rtid and jb.get("taskId") == rtid):
                            if jb.get("taskId") and not meta.get("rh_task_id"):
                                meta["rh_task_id"] = str(jb["taskId"])
                            st = str(jb.get("status") or "").upper()
                            vurl = str(jb.get("video_url") or "")
                            if st == "SUCCESS" and vurl:
                                self._task_meta.pop(task_id, None)
                                return {"status": "succeeded", "progress": 100, "video_url": vurl, "videoUrl": vurl, "url": vurl}
                            if st == "FAILED":
                                self._task_meta.pop(task_id, None)
                                err = str(jb.get("error_msg") or jb.get("status_text") or "Генерация не удалась на сервере.")
                                return {"status": "failed", "error": err}
                            pct = min(94, 10 + int((elapsed / 180.0) * 82))
                            return {"status": "queued" if st == "QUEUED" else "running", "progress": pct}
        except Exception as e:
            logger.debug(f"[rh_studio] board poll note: {e}")

        # Fallback: direct /api/rh/task?taskId=...
        rtid = meta.get("rh_task_id") or ""
        if rtid:
            async with sess.get(f"{self.base_url}/api/rh/task", params={"taskId": rtid}, timeout=aiohttp.ClientTimeout(total=25)) as resp:
                if resp.status == 200:
                    j = json.loads(await resp.text())
                    st = str(j.get("status") or "").upper()
                    vurl = _extract_video_url(j)
                    if st == "SUCCESS" and vurl:
                        self._task_meta.pop(task_id, None)
                        return {"status": "succeeded", "progress": 100, "video_url": vurl, "videoUrl": vurl, "url": vurl}
                    if st == "FAILED":
                        self._task_meta.pop(task_id, None)
                        return {"status": "failed", "error": str(j.get("error_msg") or j.get("status_text") or "Генерация не удалась.")}

        pct = min(92, 10 + int((elapsed / 180.0) * 80))
        return {"status": "running", "progress": pct}

    get_task_status = get_task

    def get_full_url(self, media_url: str) -> str:
        return str(media_url or "")

    async def download_video(self, url: str) -> bytes:
        sess = await self._get_session()
        # Try direct CDN URL first, fall back to server proxy /api/rh/download
        for target in (
            url,
            f"{self.base_url}/api/rh/download?url={urllib.parse.quote(url, safe='')}",
        ):
            try:
                async with sess.get(target, timeout=aiohttp.ClientTimeout(total=180)) as resp:
                    if resp.status == 200:
                        data = await resp.read()
                        if len(data) > 5000:
                            return data
            except Exception as e:
                logger.warning(f"[rh_studio] download attempt failed ({target[:60]}): {e}")
        raise RuntimeError("Не удалось скачать готовое видео с сервера.")
