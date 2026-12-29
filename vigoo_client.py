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
    min_side: int = 720,
    max_side: int = 1920,
    max_duration: float = 10.0,
) -> Tuple[bytes, Dict[str, Any]]:
    """Normalize reference video (MP4 H.264/AAC, min_side>=720 for pixel constraints, max duration)."""
    if not data:
        return data, {}
    meta = _probe_video_sync(data)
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
        if min(target_w, target_h) < min_side:
            if target_w <= target_h:
                target_w = min_side + (min_side % 2)
            else:
                target_h = min_side + (min_side % 2)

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
                with open(out_p, "rb") as f:
                    out_bytes = f.read()
                out_meta = _probe_video_sync(out_bytes)
                return out_bytes, (out_meta or meta)
        except Exception as e:
            logger.warning(f"[studio] video ref normalization failed: {e}")
    return data, meta


def _sanitize_error(msg: str) -> str:
    """Clean server errors without leaking provider names or internal URLs."""
    s = str(msg or "").strip()
    low = s.lower()
    if "unauthorized" in low or "20001" in low or "token" in low and "expired" in low:
        return "Токен авторизации на сервере генерации истёк. Администратор может обновить его через /token."
    if "insufficient" in low or "balance" in low or "coin" in low or "credit" in low:
        return "На аккаунте сервера недостаточно кредитов. Сообщите администратору."
    if any(k in low for k in ("moderation", "safety", "policy", "nsfw", "sensitive", "prohibited", "blocked", "content")):
        return "Запрос отклонён фильтром безопасности контента. Измените промпт или референс."
    if "invalid_argument" in low or "check the submitted information" in low:
        return "Сервер отклонил параметры запроса. Попробуйте изменить разрешение, длительность или референс."
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(
        r"\b(vigoo|test\.vigoo\.ai|aliyun|aliyuncs|nanobannan|byteplus|dreamina|dashscope|oss-us-east-1)\b",
        "сервер",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()[:260] or "Не удалось выполнить генерацию. Попробуйте повторить."


def _res_to_upper(res: str) -> str:
    r = str(res or "").strip().lower()
    if re.fullmatch(r"\d+p", r):
        return r[:-1] + "P"
    if r == "4k":
        return "4K"
    return str(res or "").strip()


class VigooClient:
    """Async client for multi-model video & image generation with dynamic catalog/pricing sync."""

    def __init__(
        self,
        token: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self.base_url = (base_url or os.getenv("VIGOO_BASE_URL") or "https://test.vigoo.ai/api").rstrip("/")
        self.origin = self.base_url.rsplit("/api", 1)[0]
        self.token = (token or os.getenv("VIGOO_TOKEN") or "").strip().strip("'\"")
        self._session: Optional[aiohttp.ClientSession] = None
        self._upload_session: Optional[aiohttp.ClientSession] = None
        self._catalog_lock = asyncio.Lock()
        self._tools_by_key: Dict[str, Dict[str, Any]] = {}
        self._discount_percent: int = 70
        self._free_tool_keys: set[str] = {"text-to-image", "image-to-image"}
        self._catalog_loaded_at: float = 0.0
        self._task_meta: Dict[str, Dict[str, Any]] = {}
        self._upload_cache: Dict[str, str] = {}

    def update_token(self, token: str) -> None:
        self.token = (token or "").strip().strip("'\"")
        self._catalog_loaded_at = 0.0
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
    ) -> Any:
        if not self.token:
            raise RuntimeError("Токен сервера генерации не настроен.")
        sess = await self._get_session()
        last_status = 0
        for attempt in range(1, 6):
            headers = {
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
                "Origin": self.origin,
                "Referer": f"{self.origin}/",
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
                    if resp.status in (429, 500, 502, 503, 504) and attempt < 5:
                        logger.warning(f"[studio] {method} {path} HTTP {resp.status} (attempt {attempt}/5), retrying...")
                        await asyncio.sleep(2 * attempt)
                        continue
                    try:
                        data = json.loads(txt) if txt.strip() else {}
                    except Exception:
                        if attempt < 5:
                            await asyncio.sleep(2 * attempt)
                            continue
                        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {resp.status}).")
                    if resp.status >= 400:
                        msg = (
                            (data.get("message") or data.get("error") or data.get("code"))
                            if isinstance(data, dict)
                            else str(data)
                        )
                        raise RuntimeError(_sanitize_error(f"{msg} (HTTP {resp.status})"))
                    return data
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                logger.warning(f"[studio] {method} {path} network error (attempt {attempt}/5): {net_err}")
                if attempt < 5:
                    await asyncio.sleep(2 * attempt)
                    continue
                raise RuntimeError("Сервер генерации временно недоступен. Попробуйте повторить.")
        raise RuntimeError(f"Сервер генерации временно перегружен (HTTP {last_status or 502}).")

    async def _ensure_catalog(self, force: bool = False) -> None:
        if not force and self._tools_by_key and (time.time() - self._catalog_loaded_at) < 1800:
            return
        async with self._catalog_lock:
            if not force and self._tools_by_key and (time.time() - self._catalog_loaded_at) < 1800:
                return
            tools_raw, me, pricing = await asyncio.gather(
                self._api_json("GET", "/generation-tools?platform=web&productScope=vigoo", timeout_sec=30),
                self._api_json("GET", "/auth/me", timeout_sec=25),
                self._api_json("GET", "/vigoo/payments/pricing", timeout_sec=25),
            )
            tlist = tools_raw if isinstance(tools_raw, list) else (tools_raw.get("tools") or [])
            self._tools_by_key = {str(t.get("key")): t for t in tlist if isinstance(t, dict) and t.get("key")}

            plan_code = str((me or {}).get("plan") or "free").strip().lower()
            gen_plans = (pricing or {}).get("generationPlans") or []
            matched_plan = next((p for p in gen_plans if str(p.get("code") or "").lower() == plan_code), None)
            if not matched_plan:
                matched_plan = next((p for p in gen_plans if str(p.get("code") or "").lower() == "free"), {})
            self._discount_percent = int((matched_plan or {}).get("discountPercent") or 0)
            self._free_tool_keys = set((matched_plan or {}).get("freeToolKeys") or [])
            self._catalog_loaded_at = time.time()
            logger.info(
                f"[studio] catalog synced: {len(self._tools_by_key)} tools, plan={plan_code}, "
                f"discount={self._discount_percent}%, free={sorted(self._free_tool_keys)}"
            )

    def _find_tool_model(
        self,
        tool_key: str,
        model_code: str,
        mode_filter: Optional[str] = None,
        prefer_id: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        tool = self._tools_by_key.get(tool_key)
        if not tool:
            raise RuntimeError("Эта категория генерации временно недоступна на сервере.")
        models = [
            m for m in ((tool.get("modelConfig") or {}).get("models") or [])
            if m.get("enabled", True) and m.get("provider") != "mock"
        ]
        if prefer_id:
            exact = next((m for m in models if str(m.get("id")) == str(prefer_id)), None)
            if exact:
                return tool, exact
        cands = [m for m in models if str(m.get("code")) == str(model_code)]
        if mode_filter:
            cands_m = [
                m for m in cands
                if str(m.get("workbenchMode") or m.get("imageMode") or "") == mode_filter
            ]
            if cands_m:
                cands = cands_m
        if not cands:
            raise RuntimeError("Выбранная модель сейчас недоступна в этом режиме.")
        # Pick the lowest-cost (or first sortOrder) matching catalog instance
        cands.sort(key=lambda m: int(m.get("sortOrder") or 999))
        return tool, cands[0]

    def _compute_discounted_cost(self, tool_key: str, base_cost: int) -> Tuple[bool, int]:
        if tool_key in self._free_tool_keys:
            return True, 0
        cost = int(math.ceil(base_cost * (100 - self._discount_percent) / 100.0))
        return False, max(0, cost)

    async def _acquire_free_intent(self, tool_key: str) -> Optional[str]:
        rid = str(uuid.uuid4())
        j = await self._api_json(
            "POST",
            "/generation-intents",
            {"clientRequestId": rid, "kind": tool_key, "productScope": "vigoo"},
            timeout_sec=30,
        )
        if j.get("confirmationRequired") and j.get("confirmationToken"):
            j = await self._api_json(
                "POST",
                f"/generation-intents/{rid}/confirm",
                {"confirmationToken": j["confirmationToken"]},
                timeout_sec=30,
            )
        delay_s = int(j.get("delaySeconds") or 0)
        if delay_s > 0:
            await asyncio.sleep(delay_s)
        return str(j.get("intentToken") or "") or None

    async def upload_media(self, data: bytes, filename: str, content_type: str) -> str:
        cache_key = f"{content_type}:{hashlib.sha256(data).hexdigest()}"
        cached = self._upload_cache.get(cache_key)
        if cached:
            return cached

        ftype = "video" if content_type.startswith("video/") else "image"
        presign = await self._api_json(
            "POST",
            "/upload/presigned-url",
            {"fileType": ftype, "contentType": content_type, "filename": filename},
            timeout_sec=35,
        )
        upload_url = str(presign.get("uploadUrl") or "")
        public_url = str(presign.get("publicUrl") or "")
        method = str(presign.get("method") or "PUT").upper()
        if not upload_url or not public_url:
            raise RuntimeError("Сервер не вернул ссылку для загрузки файла.")

        up_headers = {"Content-Type": content_type}
        if isinstance(presign.get("headers"), dict):
            up_headers.update({str(k): str(v) for k, v in presign["headers"].items()})

        up_sess = await self._get_upload_session()
        async with up_sess.request(
            method, upload_url, data=data, headers=up_headers, timeout=aiohttp.ClientTimeout(total=120)
        ) as ur:
            if ur.status not in (200, 201, 204):
                raise RuntimeError(f"Ошибка загрузки файла-референса (HTTP {ur.status}).")

        if len(self._upload_cache) >= 300:
            self._upload_cache.pop(next(iter(self._upload_cache)))
        self._upload_cache[cache_key] = public_url
        return public_url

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
                u = await self.upload_media(img_b, f"ref_{idx + 1}.{ext}", mime)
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
        resolution: str = "2K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        await self._ensure_catalog()
        raw_imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 0)
        prompt_clean = (prompt or "").strip() or "High quality detailed image"

        # --- IMAGE-TO-IMAGE (1 ref -> single, 2..9 refs -> multi) ---
        if raw_imgs and max_refs > 0 and model_info.get("vigoo_i2i_code"):
            i2i_code = str(model_info["vigoo_i2i_code"])
            want_multi = len(raw_imgs) >= 2
            img_mode = "single"
            try:
                if want_multi:
                    tool, m = self._find_tool_model("image-to-image", i2i_code, mode_filter="multi")
                    img_mode = "multi"
                else:
                    tool, m = self._find_tool_model("image-to-image", i2i_code, mode_filter="single")
            except Exception:
                tool, m = self._find_tool_model("image-to-image", i2i_code, mode_filter="single")
                img_mode = "single"

            use_imgs = raw_imgs[:max_refs] if img_mode == "multi" else raw_imgs[:1]
            img_urls = await self.upload_images_parallel(use_imgs, status_cb=status_cb)
            tiers = (m.get("imagePricing") or {}).get("tiers") or []
            tier_id = str((m.get("imagePricing") or {}).get("defaultTierId") or (tiers[0]["id"] if tiers else ""))
            tier = next((t for t in tiers if str(t.get("id")) == tier_id), tiers[0] if tiers else {})
            base_cost = int(tier.get("unitCost") or 200)
            spec_id = str(tier.get("outputSpecId") or "")
            specs = ((m.get("additionalParams") or {}).get("imageOutputCapabilities") or {}).get("specs") or []
            spec = next((sp for sp in specs if str(sp.get("id")) == spec_id), specs[0] if specs else {})
            opts = spec.get("options") or []
            vis_ratios = list(m.get("visibleRatios") or [o.get("ratio") for o in opts if o.get("ratio")])

            req_ar = str(ratio or "1:1").strip()
            if req_ar.lower() in ("auto", "adaptive"):
                req_ar = "auto"
            chosen_opt = next((o for o in opts if str(o.get("ratio") or "").lower() == req_ar.lower() and o.get("ratio") in vis_ratios), None)
            if not chosen_opt:
                chosen_opt = next((o for o in opts if o.get("ratio") in vis_ratios), opts[0] if opts else {"ratio": "1:1", "size": "1024x1024"})

            is_free, coin_cost = self._compute_discounted_cost("image-to-image", base_cost)
            intent_tok = await self._acquire_free_intent("image-to-image") if is_free else None

            body: Dict[str, Any] = {
                "type": "text2img",
                "prompt": prompt_clean[:2000],
                "modelCode": m["code"],
                "imageUrl": None,
                "references": [{"type": "image", "url": u, "role": "reference_image"} for u in img_urls],
                "duration": None,
                "ratio": chosen_opt.get("ratio"),
                "size": chosen_opt.get("size"),
                "resolution": None,
                "params": {
                    "productScope": "vigoo",
                    "platform": "web",
                    "toolKey": "image-to-image",
                    "modelInstanceId": m["id"],
                    "parameters": {"quality": tier_id, "scale": chosen_opt.get("ratio")},
                    "imageMode": img_mode,
                    "n": 1,
                    "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
                },
            }
            if intent_tok:
                body["generationIntentToken"] = intent_tok

            if status_cb:
                await status_cb("Запускаю генерацию изображения...")
            res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
            tid = str(res.get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "image", "created_at": time.time()}
            return tid

        # --- TEXT-TO-IMAGE ---
        t2i_code = str(model_info.get("vigoo_t2i_code") or "qwen-image-2.0-pro-t2i")
        tool, m = self._find_tool_model("text-to-image", t2i_code, prefer_id=model_info.get("vigoo_t2i_id"))
        opts = (m.get("imagePricing") or {}).get("options") or []
        opt = opts[0] if opts else {"id": "", "price": 200, "resolution": "1K"}
        res_id = str(opt.get("id") or "")
        base_cost = int(opt.get("price") or 200)

        tiers_out = m.get("imageOutputTiers") or []
        tier_sizes = next((t.get("sizes") for t in tiers_out if t.get("resolution") == opt.get("resolution")), {}) or {}
        vis_ratios = [r for r in (m.get("visibleRatios") or []) if r in tier_sizes] or ["1:1"]
        req_ar = str(ratio or "1:1").strip()
        scale = next((r for r in vis_ratios if r.lower() == req_ar.lower()), vis_ratios[0])

        is_free, coin_cost = self._compute_discounted_cost("text-to-image", base_cost)
        intent_tok = await self._acquire_free_intent("text-to-image") if is_free else None

        body = {
            "type": "text2img",
            "prompt": prompt_clean[:3000],
            "modelCode": m["code"],
            "imageUrl": None,
            "references": [],
            "duration": None,
            "ratio": None,
            "size": None,
            "resolution": None,
            "params": {
                "productScope": "vigoo",
                "platform": "web",
                "toolKey": "text-to-image",
                "modelInstanceId": m["id"],
                "parameters": {"resolution": res_id, "scale": scale},
                "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
            },
        }
        if intent_tok:
            body["generationIntentToken"] = intent_tok

        if status_cb:
            await status_cb("Запускаю генерацию изображения...")
        res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
        tid = str(res.get("id") or "")
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        self._task_meta[tid] = {"media": "image", "created_at": time.time()}
        return tid

    def _pick_matrix_params(
        self,
        m: Dict[str, Any],
        req_dur: int,
        req_res: str,
    ) -> Tuple[int, str, str, int]:
        """Match (duration, quality_key, resolution_upper, base_cost) from model's pricingMatrix."""
        pm = m.get("pricingMatrix") or {}
        durs = [int(x) for x in (pm.get("durations") or [5])]
        quals = list(pm.get("qualities") or ["480p"])
        prices = pm.get("prices") or {}

        dur = min(durs, key=lambda x: abs(x - int(req_dur or durs[0])))
        req_q = str(req_res or "").strip().lower()
        qual = next((q for q in quals if str(q).lower() == req_q), None)
        if not qual:
            # Prefer 720p -> first available
            qual = next((q for q in quals if "720" in str(q).lower()), quals[0])

        qmap = m.get("qualityMappings") or {}
        res_raw = (qmap.get(qual) or {}).get("resolution") if isinstance(qmap.get(qual), dict) else qual
        res_upper = _res_to_upper(str(res_raw or qual))
        base_cost = int((prices.get(str(dur)) or {}).get(qual) or 500)
        return dur, str(qual), res_upper, base_cost

    def _calc_video_tool_cost(
        self,
        tool: Dict[str, Any],
        m: Dict[str, Any],
        params_dict: Dict[str, str],
        src_dur: float,
    ) -> int:
        """Exact port of Pr(tool, model, params, sourceDuration) from web bundle."""
        is_edit = tool.get("key") == "video-edit"
        if is_edit:
            base = float((m.get("unitCost") or 150) * max(1, int(math.floor(src_dur))))
        else:
            base = float(m.get("baseCost") or 500)

        for sec in ((tool.get("uiConfig") or {}).get("parameterSections") or []):
            stype = sec.get("type")
            if is_edit and stype == "duration":
                continue
            val = params_dict.get(stype)
            if not val:
                continue
            opt = next(
                (o for o in (sec.get("options") or []) if (o if isinstance(o, str) else o.get("id")) == val),
                None,
            )
            if opt is None:
                continue
            mult = None if isinstance(opt, str) else opt.get("multiplier")
            lbl = opt if isinstance(opt, str) else str(opt.get("label") or val)
            if mult and float(mult) > 0:
                base *= float(mult)
            elif stype == "duration":
                dnum = float(re.sub(r"s$", "", lbl, flags=re.I) or 5)
                base *= max(1.0, round((dnum / 5.0) * 10.0) / 10.0)
        return int(math.ceil(base / 50.0) * 50)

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
        vigoo_mode = str(model_info.get("vigoo_mode") or "")  # "extend" or ""

        # --- MODE A: VIDEO EXTEND (`video-expand`) ---
        if vigoo_mode == "extend" or (ref_video and model_info.get("vigoo_extend_code") and not model_info.get("vigoo_videoedit_code")):
            if not ref_video:
                raise RuntimeError("Для продления видео необходимо прикрепить исходное видео.")
            ext_code = str(model_info.get("vigoo_extend_code") or "dreamina-seedance-2-5-260628-extend")
            tool, m = self._find_tool_model("video-expand", ext_code)
            if status_cb:
                await status_cb("Подготавливаю и загружаю исходное видео...")
            norm_vid, vmeta = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 720, 1920, 30.0)
            vid_url = await self.upload_media(norm_vid, "src_video.mp4", "video/mp4")
            src_dur = float(vmeta.get("duration") or 5.0)
            vw = int(vmeta.get("width") or 720)
            vh = int(vmeta.get("height") or 1280)

            dur_s = "10" if int(duration or 5) >= 8 else "5"
            q_key = "ultra" if str(resolution or "").lower() == "1080p" else "high"
            res_upper = {"standard": "480P", "high": "720P", "ultra": "1080P"}[q_key]
            params_dict = {"duration": dur_s, "quality": q_key}
            base_cost = self._calc_video_tool_cost(tool, m, params_dict, src_dur)
            _, coin_cost = self._compute_discounted_cost("video-expand", base_cost)

            body = {
                "type": "img2video",
                "modelCode": m["code"],
                "prompt": prompt_clean[:1000],
                "sourceVideoUrl": vid_url,
                "imageUrl": None,
                "duration": int(dur_s),
                "resolution": res_upper,
                "ratio": "adaptive" if "adaptive" in (m.get("supportedRatios") or []) else None,
                "references": [],
                "params": {
                    "productScope": "vigoo",
                    "platform": "web",
                    "toolKey": "video-expand",
                    "modelInstanceId": m["id"],
                    "parameters": params_dict,
                    "duration": int(dur_s),
                    "sourceVideo": {
                        "originalDurationSeconds": src_dur,
                        "sourceSegmentDurationSeconds": src_dur,
                        "clipDurationSeconds": src_dur,
                        "width": vw,
                        "height": vh,
                        "wasProcessed": False,
                        "tailClipStartSeconds": max(0.0, src_dur - 5.0),
                        "tailClipEndSeconds": src_dur,
                        "tailClipDurationSeconds": min(5.0, src_dur),
                    },
                    "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
                },
            }
            if status_cb:
                await status_cb("Запускаю продление видео...")
            res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
            tid = str(res.get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": int(dur_s)}
            return tid

        # --- MODE B: VIDEO-EDIT (Source Video + optional up to 4 photo refs) ---
        if ref_video and model_info.get("vigoo_videoedit_code"):
            ve_code = str(model_info["vigoo_videoedit_code"])
            tool, m = self._find_tool_model("video-edit", ve_code)
            use_imgs = raw_imgs[:4]

            async def _up_v():
                if status_cb and not use_imgs:
                    await status_cb("Подготавливаю и загружаю видео-референс...")
                nv, vm = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 720, 1920, 10.0)
                vu = await self.upload_media(nv, "ref_video.mp4", "video/mp4")
                return vu, vm

            async def _up_i():
                return await self.upload_images_parallel(use_imgs, status_cb=status_cb) if use_imgs else []

            (vid_url, vmeta), img_urls = await asyncio.gather(_up_v(), _up_i())
            src_dur = min(10.0, max(2.0, float(vmeta.get("duration") or 5.0)))
            vw = int(vmeta.get("width") or 720)
            vh = int(vmeta.get("height") or 1280)

            supported_res = [str(r).upper() for r in (m.get("supportedResolutions") or ["720P"])]
            req_r = str(resolution or "").lower()
            if req_r == "480p" and "480P" in supported_res:
                q_key, res_upper = "standard", "480P"
            else:
                q_key, res_upper = "high", "720P"

            params_dict = {"quality": q_key}
            base_cost = self._calc_video_tool_cost(tool, m, params_dict, src_dur)
            _, coin_cost = self._compute_discounted_cost("video-edit", base_cost)
            refs_payload = [
                {"type": "image", "url": u, "role": "reference_image" if idx == 0 else f"reference_image_{idx + 1}"}
                for idx, u in enumerate(img_urls)
            ]

            body = {
                "type": "videoedit",
                "modelCode": m["code"],
                "prompt": prompt_clean[:1000],
                "sourceVideoUrl": vid_url,
                "imageUrl": None,
                "duration": None,
                "resolution": res_upper,
                "ratio": "adaptive" if "adaptive" in (m.get("supportedRatios") or []) else None,
                "references": refs_payload,
                "params": {
                    "productScope": "vigoo",
                    "platform": "web",
                    "toolKey": "video-edit",
                    "modelInstanceId": m["id"],
                    "parameters": params_dict,
                    "sourceVideo": {
                        "originalDurationSeconds": src_dur,
                        "sourceSegmentDurationSeconds": src_dur,
                        "clipDurationSeconds": int(math.floor(src_dur)),
                        "width": vw,
                        "height": vh,
                        "wasProcessed": False,
                        "durationMode": "original",
                    },
                    "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
                },
            }
            if status_cb:
                await status_cb("Запускаю редактирование видео...")
            res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
            tid = str(res.get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": int(round(src_dur))}
            return tid

        # --- MODE C: REFERENCE-TO-VIDEO (`image-to-video` / `multi-image`) ---
        r2v_code = str(model_info.get("vigoo_r2v_code") or "")
        kf2v_code = str(model_info.get("vigoo_kf2v_code") or "")
        i2v_code = str(model_info.get("vigoo_i2v_code") or "")
        t2v_code = str(model_info.get("vigoo_t2v_code") or "")

        use_r2v = bool(
            r2v_code
            and (
                ref_video
                or (raw_imgs and (len(raw_imgs) > 2 or (ref_mode == "ref" and not (len(raw_imgs) == 1 and not r2v_code))))
            )
        )
        # If user explicitly chose frame mode with 1-2 photos, use first-frame / first-last-frame!
        if ref_mode == "frame" and not ref_video and 1 <= len(raw_imgs) <= 2 and (i2v_code or kf2v_code):
            use_r2v = False

        if use_r2v:
            tool, m = self._find_tool_model("image-to-video", r2v_code, mode_filter="multi-image")
            max_imgs = min(12, int(model_info.get("ref_limit") or 9))
            use_imgs = raw_imgs[:max_imgs]

            async def _up_imgs():
                return await self.upload_images_parallel(use_imgs, status_cb=status_cb) if use_imgs else []

            async def _up_vid():
                if not ref_video:
                    return ""
                if status_cb and not use_imgs:
                    await status_cb("Подготавливаю и загружаю видео-референс...")
                nv, _ = await asyncio.to_thread(_prepare_video_ref_sync, ref_video, 720, 1920, 15.0)
                return await self.upload_media(nv, "ref_video.mp4", "video/mp4")

            img_urls, vid_url = await asyncio.gather(_up_imgs(), _up_vid())
            refs_payload = [{"type": "image", "url": u, "role": "reference_image"} for u in img_urls]
            if vid_url:
                refs_payload.append({"type": "video", "url": vid_url, "role": "reference_video"})

            dur, qual, res_upper, base_cost = self._pick_matrix_params(m, duration, resolution)
            _, coin_cost = self._compute_discounted_cost("image-to-video", base_cost)
            vis_ratios = list(m.get("visibleRatios") or m.get("supportedRatios") or ["9:16", "16:9", "1:1"])
            ar = next((r for r in vis_ratios if r.lower() == str(ratio or "").lower()), vis_ratios[0])

            body = {
                "type": "reference2video",
                "prompt": prompt_clean[:2000],
                "modelCode": m["code"],
                "imageUrl": None,
                "references": refs_payload,
                "duration": dur,
                "ratio": ar,
                "size": None,
                "resolution": res_upper,
                "params": {
                    "productScope": "vigoo",
                    "platform": "web",
                    "toolKey": "image-to-video",
                    "modelInstanceId": m["id"],
                    "parameters": {"duration": str(dur), "quality": qual, "scale": ar},
                    "workbenchMode": "multi-image",
                    "duration": dur,
                    "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
                },
            }
            if status_cb:
                await status_cb("Запускаю генерацию видео с референсами...")
            res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
            tid = str(res.get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur}
            return tid

        # --- MODE D: FIRST + LAST FRAME (`first-last-frame`) ---
        if len(raw_imgs) >= 2 and kf2v_code:
            tool, m = self._find_tool_model("image-to-video", kf2v_code, mode_filter="first-last-frame")
            img_urls = await self.upload_images_parallel(raw_imgs[:2], status_cb=status_cb)
            dur, qual, res_upper, base_cost = self._pick_matrix_params(m, duration, resolution)
            _, coin_cost = self._compute_discounted_cost("image-to-video", base_cost)

            body = {
                "type": "img2video",
                "prompt": prompt_clean[:2000],
                "modelCode": m["code"],
                "imageUrl": img_urls[0],
                "references": [{"type": "image", "url": img_urls[1], "role": "last_frame"}],
                "duration": dur,
                "ratio": None,
                "size": None,
                "resolution": res_upper,
                "params": {
                    "productScope": "vigoo",
                    "platform": "web",
                    "toolKey": "image-to-video",
                    "modelInstanceId": m["id"],
                    "parameters": {"duration": str(dur), "quality": qual},
                    "workbenchMode": "first-last-frame",
                    "duration": dur,
                    "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
                },
            }
            if status_cb:
                await status_cb("Запускаю генерацию видео (начальный + конечный кадр)...")
            res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
            tid = str(res.get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur}
            return tid

        # --- MODE E: FIRST FRAME (`first-frame`) ---
        if raw_imgs and i2v_code:
            tool, m = self._find_tool_model("image-to-video", i2v_code, mode_filter="first-frame")
            img_urls = await self.upload_images_parallel(raw_imgs[:1], status_cb=status_cb)
            dur, qual, res_upper, base_cost = self._pick_matrix_params(m, duration, resolution)
            _, coin_cost = self._compute_discounted_cost("image-to-video", base_cost)

            body = {
                "type": "img2video",
                "prompt": prompt_clean[:2000],
                "modelCode": m["code"],
                "imageUrl": img_urls[0],
                "references": [],
                "duration": dur,
                "ratio": None,
                "size": None,
                "resolution": res_upper,
                "params": {
                    "productScope": "vigoo",
                    "platform": "web",
                    "toolKey": "image-to-video",
                    "modelInstanceId": m["id"],
                    "parameters": {"duration": str(dur), "quality": qual},
                    "workbenchMode": "first-frame",
                    "duration": dur,
                    "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
                },
            }
            if status_cb:
                await status_cb("Запускаю генерацию видео по кадру...")
            res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
            tid = str(res.get("id") or "")
            if not tid:
                raise RuntimeError("Сервер не вернул ID задачи генерации.")
            self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur}
            return tid

        # --- MODE F: TEXT-TO-VIDEO (`text-to-video`) ---
        # If selected model has no native T2V endpoint (e.g. Seedance 2.5 / 2.0 / Wan 2.7), fall back to wan3.0-t2v
        use_t2v_code = t2v_code or "wan3.0-t2v"
        tool, m = self._find_tool_model("text-to-video", use_t2v_code)
        dur, qual, res_upper, base_cost = self._pick_matrix_params(m, duration, resolution)
        _, coin_cost = self._compute_discounted_cost("text-to-video", base_cost)
        vis_ratios = list(m.get("visibleRatios") or m.get("supportedRatios") or ["9:16", "16:9", "1:1"])
        ar = next((r for r in vis_ratios if r.lower() == str(ratio or "").lower()), vis_ratios[0])

        body = {
            "type": "text2video",
            "prompt": prompt_clean[:2000],
            "modelCode": m["code"],
            "imageUrl": None,
            "references": [],
            "duration": dur,
            "ratio": ar,
            "size": None,
            "resolution": res_upper,
            "params": {
                "productScope": "vigoo",
                "platform": "web",
                "toolKey": "text-to-video",
                "modelInstanceId": m["id"],
                "parameters": {"duration": str(dur), "quality": qual, "scale": ar},
                "duration": dur,
                "pricingExpectation": {"coinCost": coin_cost, "firstGenerationOfferApplied": False},
            },
        }
        if status_cb:
            await status_cb("Запускаю генерацию видео...")
        res = await self._api_json("POST", "/tasks", body, timeout_sec=60)
        tid = str(res.get("id") or "")
        if not tid:
            raise RuntimeError("Сервер не вернул ID задачи генерации.")
        self._task_meta[tid] = {"media": "video", "created_at": time.time(), "duration": dur}
        return tid

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {"media": "video", "created_at": time.time(), "duration": 5}
        media = meta.get("media", "video")
        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))

        d = await self._api_json("GET", f"/tasks/{task_id}", timeout_sec=30)
        st = str(d.get("status") or "").strip().lower()
        m_st = str(d.get("mediaStatus") or "").strip().lower()

        if st in ("succeeded", "completed", "success"):
            if m_st == "processing":
                return {"status": "running", "progress": 96}
            url = str(d.get("resultUrl") or "")
            if not url:
                try:
                    dl = await self._api_json("GET", f"/tasks/{task_id}/media?purpose=download", timeout_sec=25)
                    if str(dl.get("status") or "").lower() == "processing":
                        return {"status": "running", "progress": 97}
                    url = str(dl.get("url") or "")
                except Exception:
                    pass
            self._task_meta.pop(task_id, None)
            if not url:
                return {"status": "failed", "error": "Генерация завершилась без итогового файла."}
            if media == "image":
                return {"status": "succeeded", "progress": 100, "image_url": url, "imageUrl": url, "url": url}
            return {"status": "succeeded", "progress": 100, "video_url": url, "videoUrl": url, "url": url}

        if st in ("failed", "cancelled", "canceled", "error"):
            self._task_meta.pop(task_id, None)
            err = str(d.get("errorMessage") or d.get("errorCode") or "Генерация не удалась.")
            return {"status": "failed", "error": _sanitize_error(err)}

        if media == "image":
            est = min(94, 15 + int((elapsed / 18.0) * 78))
        else:
            dur = float(meta.get("duration") or 5)
            est = min(95, 8 + int((elapsed / max(90.0, dur * 14.0)) * 85))
        return {
            "status": "queued" if st in ("pending", "queued", "waiting", "retrying") else "running",
            "progress": est,
        }

    def get_full_url(self, url: str) -> str:
        u = str(url or "").strip()
        if not u:
            return ""
        if u.startswith("http://") or u.startswith("https://"):
            return u
        return f"{self.origin}/{u.lstrip('/')}"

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
