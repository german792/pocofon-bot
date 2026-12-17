"""
Async client for Altered Reality (https://alteredreality.ai/api/*).
Creates a brand-new project (conversation) for every video generation:
  1. Auto-signs in via POST /api/signIn (email + password, cookie jar)
  2. Uploads optional reference images/videos via POST /api/upload (raw binary + X-File-Name)
  3. Starts a fresh project via POST /api/sendMessage (conversationId: null)
  4. Polls POST /api/getConversation until a pending confirmation appears, then approves via POST /api/confirmGeneration
  5. Polls POST /api/getGeneration & POST /api/getConversation until render succeeds and returns the MP4 URL.
"""

import asyncio
import json
import logging
import os
import time
import urllib.parse
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional

import aiohttp

logger = logging.getLogger(__name__)

DEFAULT_AR_BASE = "https://alteredreality.ai"


class AlteredRealityClient:
    """Async client for Wan 3.0 & Gemini Omni Flash 1.2 with a fresh project per generation."""

    def __init__(
        self,
        email: Optional[str] = None,
        password: Optional[str] = None,
        cookie: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.email: str = (email or os.getenv("AR_EMAIL") or "").strip()
        self.password: str = (password or os.getenv("AR_PASSWORD") or "").strip()
        self.cookie: str = (cookie or os.getenv("AR_COOKIE") or "").strip()
        self.base_url: str = (base_url or os.getenv("AR_BASE_URL") or DEFAULT_AR_BASE).rstrip("/")
        self._session: Optional[aiohttp.ClientSession] = None
        self._signed_in: bool = bool(self.cookie)
        self._auth_lock = asyncio.Lock()
        self._plan: str = "free"
        # task_id (conversation_id) -> metadata
        self._task_meta: Dict[str, Dict[str, Any]] = {}

    def update_credentials(self, email: str, password: str) -> None:
        self.email = (email or "").strip()
        self.password = (password or "").strip()
        self.cookie = ""
        self._signed_in = False

    def update_cookie(self, cookie: str) -> None:
        self.cookie = (cookie or "").strip()
        self._signed_in = bool(self.cookie)

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            jar = aiohttp.CookieJar()
            self._session = aiohttp.ClientSession(
                cookie_jar=jar,
                timeout=aiohttp.ClientTimeout(total=180, connect=20),
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
                    "Origin": self.base_url,
                    "Referer": f"{self.base_url}/app/",
                },
            )
            self._signed_in = False
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def _ensure_signed_in(self, force: bool = False) -> None:
        async with self._auth_lock:
            if self._signed_in and not force:
                return
            if not self.email or not self.password:
                raise RuntimeError("Учётная запись для этой модели не настроена. Обратитесь к администратору.")
            sess = await self._get_session()
            async with sess.post(
                f"{self.base_url}/api/signIn",
                json={"email": self.email, "password": self.password},
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                txt = await resp.text()
                try:
                    j = json.loads(txt)
                except Exception:
                    j = {}
                if resp.status >= 400 or not j.get("success", True):
                    err = j.get("error") or j.get("errorCode") or txt[:180]
                    raise RuntimeError(f"Ошибка авторизации аккаунта генерации ({resp.status}): {err}")
            self._signed_in = True
            # Check plan tier (free vs creator/pro)
            try:
                async with sess.post(
                    f"{self.base_url}/api/getMe",
                    json={},
                    headers={"Content-Type": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as mr:
                    if mr.status == 200:
                        md = json.loads(await mr.text())
                        org = (md.get("result") or {}).get("organization") or {}
                        self._plan = str(org.get("plan") or "free").lower()
            except Exception:
                pass

    async def _post_json(self, path: str, body: Dict[str, Any], retry_auth: bool = True) -> Dict[str, Any]:
        if not self.cookie:
            await self._ensure_signed_in()
        sess = await self._get_session()
        hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.cookie:
            hdrs["Cookie"] = self.cookie
        async with sess.post(
            f"{self.base_url}{path}",
            json=body,
            headers=hdrs,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            txt = await resp.text()
            if resp.status == 401 and retry_auth:
                await self._ensure_signed_in(force=True)
                return await self._post_json(path, body, retry_auth=False)
            try:
                j = json.loads(txt)
            except Exception:
                j = {}
            if resp.status >= 400 or j.get("success") is False:
                err_code = str(j.get("errorCode") or "")
                err_msg = str(j.get("error") or j.get("message") or txt[:220] or f"HTTP {resp.status}")
                low = (err_code + " " + err_msg).lower()
                if any(k in low for k in ("limit", "quota", "credit", "upgrade", "free_video", "insufficient")):
                    raise RuntimeError(
                        "На текущем аккаунте этой модели исчерпан лимит генераций. "
                        "Выберите другую модель или обновите аккаунт через /token."
                    )
                raise RuntimeError(f"Ошибка сервера генерации ({resp.status}): {err_msg}")
            return j

    async def upload_asset(
        self,
        data: bytes,
        filename: str = "ref.jpg",
        content_type: str = "image/jpeg",
    ) -> str:
        await self._ensure_signed_in()
        sess = await self._get_session()
        async with sess.post(
            f"{self.base_url}/api/upload",
            data=data,
            headers={
                "Content-Type": content_type,
                "X-File-Name": urllib.parse.quote(filename, safe=""),
                "Accept": "application/json",
            },
            timeout=aiohttp.ClientTimeout(total=120),
        ) as resp:
            txt = await resp.text()
            if resp.status == 401:
                await self._ensure_signed_in(force=True)
                return await self.upload_asset(data, filename=filename, content_type=content_type)
            j = json.loads(txt) if txt.strip().startswith("{") else {}
            res = j.get("result") or {}
            aid = str(res.get("id") or "")
            if resp.status >= 400 or not aid:
                raise RuntimeError(f"Ошибка загрузки референса ({resp.status}).")
            return aid

    async def create_video_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 5,
        resolution: str = "720p",
        ratio: str = "9:16",
        generate_audio: bool = False,
        ref_images: Optional[List[bytes]] = None,
        ref_video: Optional[bytes] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        """Create a brand-new project (conversationId=null) and start video generation."""
        api_model = str(model_info.get("api_id") or "wan-3.0")
        await self._ensure_signed_in()

        asset_ids: List[str] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        if raw_imgs:
            if status_cb:
                await status_cb(f"Загружаю фото-референс ({min(4, len(raw_imgs))})...")
            for idx, img_b in enumerate(raw_imgs[:4]):
                is_png = img_b[:8] == b"\x89PNG\r\n\x1a\n"
                aid = await self.upload_asset(
                    img_b,
                    filename=f"ref_{idx+1}.{'png' if is_png else 'jpg'}",
                    content_type="image/png" if is_png else "image/jpeg",
                )
                asset_ids.append(aid)

        if ref_video:
            if status_cb:
                await status_cb("Загружаю видео-референс...")
            vid_aid = await self.upload_asset(ref_video, filename="ref.mp4", content_type="video/mp4")
            asset_ids.append(vid_aid)

        dmin = int(model_info.get("duration_min") or 3)
        dmax = int(model_info.get("duration_max") or 15)
        dur = max(dmin, min(dmax, int(duration or 5)))

        allowed_res = list(model_info.get("resolutions") or ["720p"])
        res_val = resolution if resolution in allowed_res else str(model_info.get("default_resolution") or allowed_res[0])
        allowed_ratios = list(model_info.get("ratios") or ["9:16", "16:9"])
        ar = ratio if ratio in allowed_ratios else str(model_info.get("default_ratio") or allowed_ratios[0])

        if ref_video:
            task_type = "reference_to_video"
        elif len(raw_imgs) >= 2:
            task_type = "reference_to_video"
        elif len(raw_imgs) == 1:
            task_type = "image_to_video"
        else:
            task_type = "text_to_video"

        use_audio = bool(generate_audio) and self._plan != "free"

        if status_cb:
            await status_cb("Создаю новый проект и отправляю запрос...")

        send_body = {
            "conversationId": None,  # ALWAYS create a new project per video
            "prompt": (prompt or "").strip(),
            "assets": asset_ids,
            "settings": {
                "mediaKind": "video",
                "model": api_model,
                "task": task_type,
                "fields": {
                    "duration": dur,
                    "resolution": res_val,
                    "aspectRatio": ar,
                    "audio": use_audio,
                },
            },
            "clientRef": str(uuid.uuid4()),
            "workingOn": None,
            "retryTurnId": None,
            "template": None,
            "references": [],
            "starter": None,
            "appText": None,
        }
        sres = await self._post_json("/api/sendMessage", send_body)
        res_data = sres.get("result") or {}
        conv_id = str(res_data.get("conversationId") or "")
        turn_id = str(res_data.get("turnId") or "")
        if not conv_id:
            raise RuntimeError("Сервер не вернул ID нового проекта.")

        # Wait briefly for pending confirmation proposal & auto-approve it
        gen_id = ""
        confirmed = False
        for _ in range(15):
            await asyncio.sleep(2.5)
            conv_res = await self._post_json("/api/getConversation", {"conversationId": conv_id})
            cdata = conv_res.get("result") or {}
            # Check if a render already started automatically
            renders = cdata.get("renders") or []
            if renders:
                gen_id = str(renders[-1].get("generationId") or "")
                confirmed = True
                break
            confs = cdata.get("confirmations") or []
            pending = [c for c in confs if str(c.get("status") or "").lower() == "pending"]
            if pending:
                prop = pending[-1]
                p_turn = str(prop.get("turnId") or turn_id)
                p_call = str(prop.get("callRef") or "")
                if status_cb:
                    await status_cb("Подтверждаю параметры и запускаю рендер...")
                c_res = await self._post_json(
                    "/api/confirmGeneration",
                    {
                        "turnId": p_turn,
                        "callRef": p_call,
                        "approve": True,
                        "settings": {
                            "model": prop.get("model") or api_model,
                            "task": prop.get("task") or task_type,
                            "prompt": prop.get("prompt") or (prompt or "").strip(),
                            "duration": dur,
                            "resolution": res_val,
                            "aspectRatio": ar,
                            "audio": use_audio,
                            "params": prop.get("params") or {},
                        },
                        "feedback": None,
                    },
                )
                cd = c_res.get("result") or {}
                gen_id = str(cd.get("generationId") or "")
                confirmed = True
                break

        self._task_meta[conv_id] = {
            "conversation_id": conv_id,
            "turn_id": turn_id,
            "generation_id": gen_id,
            "confirmed": confirmed,
            "model": api_model,
            "task": task_type,
            "prompt": (prompt or "").strip(),
            "duration": dur,
            "resolution": res_val,
            "ratio": ar,
            "audio": use_audio,
            "created_at": time.time(),
        }
        return conv_id

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {"conversation_id": task_id, "created_at": time.time()}
        conv_id = str(meta.get("conversation_id") or task_id)
        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))

        conv_res = await self._post_json("/api/getConversation", {"conversationId": conv_id})
        cdata = conv_res.get("result") or {}

        # Auto-confirm any late pending confirmation
        if not meta.get("confirmed"):
            confs = cdata.get("confirmations") or []
            pending = [c for c in confs if str(c.get("status") or "").lower() == "pending"]
            if pending:
                prop = pending[-1]
                try:
                    c_res = await self._post_json(
                        "/api/confirmGeneration",
                        {
                            "turnId": str(prop.get("turnId") or meta.get("turn_id") or ""),
                            "callRef": str(prop.get("callRef") or ""),
                            "approve": True,
                            "settings": {
                                "model": prop.get("model") or meta.get("model") or "wan-3.0",
                                "task": prop.get("task") or meta.get("task") or "text_to_video",
                                "prompt": prop.get("prompt") or meta.get("prompt") or "",
                                "duration": meta.get("duration") or 5,
                                "resolution": meta.get("resolution") or "720p",
                                "aspectRatio": meta.get("ratio") or "9:16",
                                "audio": bool(meta.get("audio")),
                                "params": prop.get("params") or {},
                            },
                            "feedback": None,
                        },
                    )
                    meta["confirmed"] = True
                    gid = str((c_res.get("result") or {}).get("generationId") or "")
                    if gid:
                        meta["generation_id"] = gid
                except Exception as e:
                    self._task_meta.pop(task_id, None)
                    return {"status": "failed", "error": str(e)}

        renders = cdata.get("renders") or []
        if renders:
            r = renders[-1]
            st = str(r.get("status") or "").lower()
            if st == "succeeded":
                outputs = r.get("outputs") or []
                vurl = ""
                for out in outputs:
                    if isinstance(out, dict) and str(out.get("url") or "").startswith("http"):
                        vurl = str(out["url"])
                        break
                if vurl:
                    self._task_meta.pop(task_id, None)
                    return {"status": "succeeded", "progress": 100, "video_url": vurl, "videoUrl": vurl, "url": vurl}
            if st in ("failed", "cancelled", "canceled", "error"):
                self._task_meta.pop(task_id, None)
                return {"status": "failed", "error": str(r.get("error") or "Генерация не удалась на сервере.")}

        # Fallback: direct getGeneration if we have generation_id
        gid = str(meta.get("generation_id") or "")
        if gid:
            try:
                gres = await self._post_json("/api/getGeneration", {"generationId": gid})
                gd = gres.get("result") or {}
                gst = str(gd.get("status") or "").lower()
                if gst == "succeeded":
                    outputs = gd.get("outputs") or []
                    for out in outputs:
                        if isinstance(out, dict) and str(out.get("url") or "").startswith("http"):
                            vurl = str(out["url"])
                            self._task_meta.pop(task_id, None)
                            return {"status": "succeeded", "progress": 100, "video_url": vurl, "videoUrl": vurl, "url": vurl}
                if gst in ("failed", "cancelled", "canceled", "error"):
                    self._task_meta.pop(task_id, None)
                    return {"status": "failed", "error": str(gd.get("error") or "Генерация не удалась на сервере.")}
            except Exception:
                pass

        pct = min(94, 12 + int((elapsed / 150.0) * 80))
        return {"status": "running", "progress": pct}

    get_task_status = get_task

    def get_full_url(self, media_url: str) -> str:
        return str(media_url or "")

    async def download_video(self, url: str) -> bytes:
        sess = await self._get_session()
        async with sess.get(url, timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Ошибка скачивания видео (HTTP {resp.status}).")
            return await resp.read()
