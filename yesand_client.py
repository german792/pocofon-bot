"""
YesAnd Studio (studio-staging.yesand.ai / agent-staging.inspova.ai) async client.
Supports all video models, all image models, and all reference types:
  - Image references (up to 30, plus First/Last Frame mode)
  - Video references (up to 10, auto-normalized to H.264/AAC MP4 2..30s)
  - Audio references (up to 10, MP3/WAV 2..30s)
Includes automatic Supabase JWT refresh and temporary canvas node cleanup.
"""

import asyncio
import base64
import json
import logging
import os
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiohttp

from config import BASE_DIR

logger = logging.getLogger(__name__)

SUPABASE_URL = "https://evnzrtcnsakcegzccctf.supabase.co"
SUPABASE_ANON_KEY = "sb_publishable_lqKPWm-ssuwO8sfP-cL6Lg_KESjbczf"
SUPABASE_BUCKET = "inspova-images"
SCENE_API_BASE = "https://agent-staging.inspova.ai/scene"
CORE_API_BASE = "https://core-staging.yesand.ai"
STUDIO_ORIGIN = "https://studio-staging.yesand.ai"

SESSION_CACHE_FILE = BASE_DIR / ".yesand_session.json"


def _decode_jwt_payload(jwt_str: str) -> Dict[str, Any]:
    try:
        parts = str(jwt_str or "").split(".")
        if len(parts) < 2:
            return {}
        b64 = parts[1]
        b64 += "=" * ((4 - len(b64) % 4) % 4)
        return json.loads(base64.urlsafe_b64decode(b64).decode("utf-8"))
    except Exception:
        return {}


def _parse_supabase_cookie(cookie_str: str) -> Tuple[str, str, str]:
    """Parse sb-*-auth-token.0 + .1 cookie string into (access_token, refresh_token, user_id)."""
    raw = (cookie_str or "").strip()
    if not raw:
        return "", "", ""
    parts: Dict[int, str] = {}
    for seg in raw.split(";"):
        seg = seg.strip()
        if "=" not in seg:
            continue
        k, v = seg.split("=", 1)
        k = k.strip()
        v = v.strip()
        if "auth-token." in k:
            try:
                idx = int(k.rsplit(".", 1)[-1])
                parts[idx] = v
            except Exception:
                pass
        elif "auth-token" in k and not parts:
            parts[0] = v
    if not parts:
        return "", "", ""
    joined = "".join(parts[i] for i in sorted(parts))
    if joined.startswith("base64-"):
        joined = joined[len("base64-"):]
    joined += "=" * ((4 - len(joined) % 4) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(joined).decode("utf-8"))
        at = str(data.get("access_token") or "")
        rt = str(data.get("refresh_token") or "")
        uid = str((data.get("user") or {}).get("id") or "")
        return at, rt, uid
    except Exception as e:
        logger.warning(f"[yesand] Failed to parse supabase cookie: {e}")
        return "", "", ""


def _normalize_video_sync(video_bytes: bytes, max_sec: float = 29.5, min_pixels: int = 480000) -> bytes:
    """Normalize arbitrary Telegram video bytes to clean H.264/AAC MP4:
    - Guarantees pixel count >= min_pixels (Seedance r2v requires >= 407,696 px)
    - Caps longest side to 1280px with even dimensions
    - Guarantees duration within [2.2s, max_sec]
    """
    if not video_bytes:
        return video_bytes
    import math
    with tempfile.TemporaryDirectory() as td:
        in_p = Path(td) / "in.mp4"
        out_p = Path(td) / "out.mp4"
        in_p.write_bytes(video_bytes)

        # Probe source dimensions & duration
        w, h, dur = 0, 0, 0.0
        try:
            pr = subprocess.run(
                [
                    "ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height:stream_tags=rotate:format=duration",
                    "-of", "json", str(in_p),
                ],
                capture_output=True,
                timeout=15,
            )
            if pr.returncode == 0:
                info = json.loads(pr.stdout.decode("utf-8", "ignore") or "{}")
                st = (info.get("streams") or [{}])[0]
                w = int(st.get("width") or 0)
                h = int(st.get("height") or 0)
                rot = (st.get("tags") or {}).get("rotate")
                if rot is not None and abs(int(round(float(rot)))) % 180 == 90:
                    w, h = h, w
                dur = float((info.get("format") or {}).get("duration") or 0.0)
        except Exception:
            pass

        vf_parts: List[str] = []
        if w > 0 and h > 0:
            tw, th = w, h
            if tw * th < min_pixels:
                factor = math.sqrt(min_pixels / float(tw * th))
                tw = int(math.ceil(tw * factor))
                th = int(math.ceil(th * factor))
            if max(tw, th) > 1280:
                factor = 1280.0 / float(max(tw, th))
                tw = max(2, int(round(tw * factor)))
                th = max(2, int(round(th * factor)))
            # Round UP to even numbers so tw*th stays >= min_pixels
            tw = tw + (tw % 2)
            th = th + (th % 2)
            vf_parts.append(f"scale={tw}:{th}:flags=lanczos")
        else:
            vf_parts.append(
                "scale='if(lt(iw*ih,480000),ceil(iw*sqrt(480000/(iw*ih))/2)*2,min(1280,trunc(iw/2)*2))':"
                "'if(lt(iw*ih,480000),ceil(ih*sqrt(480000/(iw*ih))/2)*2,min(1280,trunc(ih/2)*2))':flags=lanczos"
            )

        if 0.0 < dur < 2.2:
            pad_sec = round(2.3 - dur, 2)
            vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_sec}")

        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(in_p),
            "-t", str(max_sec),
            "-vf", ",".join(vf_parts),
            "-map", "0:v:0",
            "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            str(out_p),
        ]
        try:
            rc = subprocess.run(cmd, timeout=90, capture_output=True).returncode
            if rc == 0 and out_p.exists() and out_p.stat().st_size > 1000:
                return out_p.read_bytes()
        except Exception as e:
            logger.warning(f"[yesand] FFmpeg video normalize fallback: {e}")
    return video_bytes


def _normalize_audio_sync(audio_bytes: bytes, max_sec: float = 29.5) -> bytes:
    """Ensure audio bytes are clean MP3 within [2.0s, max_sec]."""
    if not audio_bytes:
        return audio_bytes
    with tempfile.TemporaryDirectory() as td:
        in_p = Path(td) / "in.audio"
        out_p = Path(td) / "out.mp3"
        in_p.write_bytes(audio_bytes)
        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(in_p),
            "-t", str(max_sec),
            "-vn", "-c:a", "libmp3lame", "-b:a", "160k",
            str(out_p),
        ]
        try:
            rc = subprocess.run(cmd, timeout=60, capture_output=True).returncode
            if rc == 0 and out_p.exists() and out_p.stat().st_size > 500:
                return out_p.read_bytes()
        except Exception as e:
            logger.warning(f"[yesand] FFmpeg audio normalize fallback: {e}")
    return audio_bytes


class YesAndClient:
    """Async client for YesAnd Studio (studio-staging.yesand.ai)."""

    def __init__(
        self,
        access_token: Optional[str] = None,
        refresh_token: Optional[str] = None,
        cookie: Optional[str] = None,
        project_id: Optional[str] = None,
    ):
        self.access_token: str = (access_token or os.getenv("YESAND_ACCESS_TOKEN") or "").strip()
        self.refresh_token: str = (refresh_token or os.getenv("YESAND_REFRESH_TOKEN") or "").strip()
        self.user_id: str = ""
        self.project_id: str = (project_id or os.getenv("YESAND_PROJECT_ID") or "canvas-261211-f7fce0").strip()

        raw_cookie = (cookie or os.getenv("YESAND_COOKIE") or "").strip()
        if raw_cookie and (not self.access_token or not self.refresh_token):
            c_at, c_rt, c_uid = _parse_supabase_cookie(raw_cookie)
            if not self.access_token and c_at:
                self.access_token = c_at
            if not self.refresh_token and c_rt:
                self.refresh_token = c_rt
            if c_uid:
                self.user_id = c_uid

        self._load_cached_session()
        if self.access_token and not self.user_id:
            self.user_id = str(_decode_jwt_payload(self.access_token).get("sub") or "")

        self._auth_lock = asyncio.Lock()
        self._session: Optional[aiohttp.ClientSession] = None
        self._keepalive_task: Optional[asyncio.Task] = None
        # job_id -> {project_id, node_id, kind, created_at}
        self._task_meta: Dict[str, Dict[str, Any]] = {}

    def _load_cached_session(self) -> None:
        if not SESSION_CACHE_FILE.exists():
            return
        try:
            data = json.loads(SESSION_CACHE_FILE.read_text(encoding="utf-8"))
            c_at = str(data.get("access_token") or "").strip()
            c_rt = str(data.get("refresh_token") or "").strip()
            c_exp = int(_decode_jwt_payload(c_at).get("exp") or 0)
            cur_exp = int(_decode_jwt_payload(self.access_token).get("exp") or 0)
            if c_at and c_exp >= cur_exp:
                self.access_token = c_at
                if c_rt:
                    self.refresh_token = c_rt
                if data.get("user_id"):
                    self.user_id = str(data["user_id"])
                if data.get("project_id") and not os.getenv("YESAND_PROJECT_ID"):
                    self.project_id = str(data["project_id"])
        except Exception:
            pass

    def _save_cached_session(self) -> None:
        try:
            SESSION_CACHE_FILE.write_text(
                json.dumps(
                    {
                        "access_token": self.access_token,
                        "refresh_token": self.refresh_token,
                        "user_id": self.user_id,
                        "project_id": self.project_id,
                        "updated_at": int(time.time()),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass
        self._sync_tokens_to_github_async(self.access_token, self.refresh_token)

    def _sync_tokens_to_github_async(self, access_token: str, refresh_token: str) -> None:
        """Persist rotated Supabase tokens back to GitHub Actions Secrets so restarts never reuse an old RT."""
        gh_pat = (os.getenv("GH_PAT") or "").strip()
        gh_repo = (os.getenv("GITHUB_REPOSITORY") or "german792/pocofon-bot2").strip()
        if not gh_pat or not gh_repo or not access_token or not refresh_token:
            return
        import threading

        def _worker():
            try:
                import urllib.request
                from nacl import encoding as nacl_encoding, public as nacl_public

                headers = {
                    "Authorization": f"Bearer {gh_pat}",
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "poco-bot-yesand-sync",
                }
                pk_req = urllib.request.Request(
                    f"https://api.github.com/repos/{gh_repo}/actions/secrets/public-key",
                    headers=headers,
                )
                with urllib.request.urlopen(pk_req, timeout=10) as r:
                    pk = json.loads(r.read().decode("utf-8"))
                pub_key = nacl_public.PublicKey(pk["key"].encode("utf-8"), nacl_encoding.Base64Encoder())
                for name, val in (
                    ("YESAND_ACCESS_TOKEN", access_token),
                    ("YESAND_REFRESH_TOKEN", refresh_token),
                ):
                    sealed = nacl_public.SealedBox(pub_key).encrypt(val.encode("utf-8"))
                    payload = json.dumps({
                        "encrypted_value": base64.b64encode(sealed).decode("utf-8"),
                        "key_id": pk["key_id"],
                    }).encode("utf-8")
                    put_req = urllib.request.Request(
                        f"https://api.github.com/repos/{gh_repo}/actions/secrets/{name}",
                        data=payload,
                        method="PUT",
                        headers={**headers, "Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(put_req, timeout=10):
                        pass
                logger.info("[yesand] Synced rotated tokens to GitHub Actions Secrets.")
            except Exception as e:
                logger.warning(f"[yesand] GitHub Secrets sync failed: {e}")

        threading.Thread(target=_worker, daemon=True).start()

    def update_tokens(
        self,
        access_token: Optional[str] = None,
        refresh_token: Optional[str] = None,
        cookie: Optional[str] = None,
    ) -> None:
        if cookie:
            c_at, c_rt, c_uid = _parse_supabase_cookie(cookie)
            if c_at:
                self.access_token = c_at
            if c_rt:
                self.refresh_token = c_rt
            if c_uid:
                self.user_id = c_uid
        if access_token:
            self.access_token = access_token.strip()
            sub = _decode_jwt_payload(self.access_token).get("sub")
            if sub:
                self.user_id = str(sub)
        if refresh_token:
            self.refresh_token = refresh_token.strip()
        self._save_cached_session()

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=180, connect=20)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def close(self) -> None:
        if self._keepalive_task and not self._keepalive_task.done():
            self._keepalive_task.cancel()
        if self._session and not self._session.closed:
            await self._session.close()

    def start_keepalive(self, interval_sec: int = 2400) -> None:
        """Proactively refresh Supabase JWT every 40 minutes and sync to GitHub Secrets
        so the session never expires even during idle hours or 5h25m runner relays.
        """
        if self._keepalive_task and not self._keepalive_task.done():
            return

        async def _loop():
            # Refresh soon after startup if token is already within 15 min of expiry
            await asyncio.sleep(5)
            while True:
                try:
                    if self.refresh_token and self._token_expiring_soon(margin_sec=900):
                        await self.refresh_access_token(force=True)
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.warning(f"[yesand] Keepalive refresh note: {e}")
                try:
                    await asyncio.sleep(interval_sec)
                except asyncio.CancelledError:
                    break

        try:
            self._keepalive_task = asyncio.create_task(_loop())
            logger.info("[yesand] Background token keep-alive started (every 40 min).")
        except RuntimeError:
            pass

    def _token_expiring_soon(self, margin_sec: int = 240) -> bool:
        if not self.access_token:
            return True
        exp = int(_decode_jwt_payload(self.access_token).get("exp") or 0)
        if exp <= 0:
            return False
        return time.time() >= (exp - margin_sec)

    async def refresh_access_token(self, force: bool = False) -> bool:
        async with self._auth_lock:
            if not force and not self._token_expiring_soon():
                return True
            if not self.refresh_token:
                return False
            sess = await self._get_session()
            url = f"{SUPABASE_URL}/auth/v1/token?grant_type=refresh_token"
            headers = {
                "apikey": SUPABASE_ANON_KEY,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "Mozilla/5.0",
            }
            try:
                async with sess.post(url, json={"refresh_token": self.refresh_token}, headers=headers) as resp:
                    text = await resp.text()
                    if resp.status == 200:
                        data = json.loads(text)
                        new_at = str(data.get("access_token") or "")
                        new_rt = str(data.get("refresh_token") or "")
                        if new_at:
                            self.access_token = new_at
                            if new_rt:
                                self.refresh_token = new_rt
                            uid = (data.get("user") or {}).get("id") or _decode_jwt_payload(new_at).get("sub")
                            if uid:
                                self.user_id = str(uid)
                            self._save_cached_session()
                            logger.info("[yesand] Supabase access_token refreshed successfully.")
                            return True
                    logger.warning(f"[yesand] Token refresh failed (HTTP {resp.status}): {text[:250]}")
            except Exception as e:
                logger.warning(f"[yesand] Token refresh error: {e}")
            return False

    async def _ensure_auth(self) -> str:
        if self._token_expiring_soon():
            await self.refresh_access_token()
        if not self.access_token:
            raise RuntimeError("Сессия генерации не настроена. Обратитесь к администратору.")
        return self.access_token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        base: str = SCENE_API_BASE,
        json_body: Optional[Dict[str, Any]] = None,
        retry_auth: bool = True,
    ) -> Any:
        tok = await self._ensure_auth()
        sess = await self._get_session()
        url = f"{base}{path}" if path.startswith("/") else path
        headers = {
            "Authorization": f"Bearer {tok}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0",
            "Origin": STUDIO_ORIGIN,
            "Referer": f"{STUDIO_ORIGIN}/",
        }
        async with sess.request(method, url, json=json_body, headers=headers) as resp:
            text = await resp.text()
            if resp.status == 401 and retry_auth and await self.refresh_access_token(force=True):
                return await self._request(method, path, base=base, json_body=json_body, retry_auth=False)
            if resp.status not in (200, 201, 202, 204):
                detail = text[:400]
                try:
                    j = json.loads(text)
                    d = j.get("detail") or j.get("error") or j.get("message")
                    if isinstance(d, str):
                        detail = d
                    elif isinstance(d, dict):
                        detail = d.get("message") or json.dumps(d, ensure_ascii=False)
                except Exception:
                    pass
                raise RuntimeError(f"Ошибка сервера генерации (HTTP {resp.status}): {detail}")
            if not text.strip():
                return {}
            return json.loads(text)

    async def _ensure_project_id(self) -> str:
        if self.project_id:
            return self.project_id
        try:
            projs = await self._request("GET", "/projects")
            if isinstance(projs, list) and projs:
                self.project_id = str(projs[0]["id"])
                self._save_cached_session()
                return self.project_id
        except Exception as e:
            logger.warning(f"[yesand] Could not list projects: {e}")
        created = await self._request("POST", "/projects/blank", base=CORE_API_BASE, json_body={})
        self.project_id = str(created.get("id") or created.get("slug") or "")
        if not self.project_id:
            raise RuntimeError("Не удалось инициализировать рабочую сессию генерации.")
        self._save_cached_session()
        return self.project_id

    async def upload_media(
        self,
        data: bytes,
        kind: str = "image",
        mime: Optional[str] = None,
        ext: Optional[str] = None,
    ) -> str:
        """Upload image/video/audio bytes to Supabase Storage and register with YesAnd."""
        tok = await self._ensure_auth()
        uid = self.user_id or str(_decode_jwt_payload(tok).get("sub") or "anon")

        if kind == "video":
            mime = mime or "video/mp4"
            ext = ext or "mp4"
        elif kind == "audio":
            mime = mime or "audio/mpeg"
            ext = ext or "mp3"
        else:
            mime = mime or "image/jpeg"
            ext = ext or "jpg"

        obj_path = f"{uid}/{int(time.time() * 1000)}-{uuid.uuid4().hex[:10]}.{ext}"
        upload_url = f"{SUPABASE_URL}/storage/v1/object/{SUPABASE_BUCKET}/{obj_path}"
        sess = await self._get_session()
        headers = {
            "Authorization": f"Bearer {tok}",
            "apikey": SUPABASE_ANON_KEY,
            "Content-Type": mime,
            "x-upsert": "false",
            "cache-control": "3600",
            "User-Agent": "Mozilla/5.0",
        }
        async with sess.post(upload_url, data=data, headers=headers) as resp:
            text = await resp.text()
            if resp.status == 401 and await self.refresh_access_token(force=True):
                return await self.upload_media(data, kind=kind, mime=mime, ext=ext)
            if resp.status not in (200, 201):
                raise RuntimeError(f"Ошибка загрузки файла-референса (HTTP {resp.status}).")

        public_url = f"{SUPABASE_URL}/storage/v1/object/public/{SUPABASE_BUCKET}/{obj_path}"
        reg = await self._request("POST", "/uploads/register", json_body={"url": public_url, "kind": kind})
        return str((reg or {}).get("url") or public_url)

    def _fit_resolution(self, model_info: dict, resolution: Optional[str]) -> Optional[str]:
        allowed = list(model_info.get("resolutions") or [])
        if not allowed:
            return None
        req = str(resolution or "").strip().lower()
        for a in allowed:
            if a.lower() == req:
                return a
        return str(model_info.get("default_resolution") or allowed[0])

    def _fit_ratio(self, model_info: dict, ratio: Optional[str]) -> str:
        allowed = list(model_info.get("ratios") or ["16:9", "9:16", "1:1"])
        req = str(ratio or "").strip()
        if req in allowed:
            return req
        return str(model_info.get("default_ratio") or allowed[0])

    def _fit_duration(self, model_info: dict, duration: int) -> int:
        min_d = int(model_info.get("duration_min") or 0)
        max_d = int(model_info.get("duration_max") or 0)
        if min_d > 0 and max_d >= min_d:
            d = int(duration or model_info.get("default_duration") or 5)
            return max(min_d, min(max_d, d))
        allowed = list(model_info.get("durations") or [5])
        d = int(duration or allowed[0])
        if d in allowed:
            return d
        return min(allowed, key=lambda x: abs(x - d))

    async def create_video_task(
        self,
        model_info: dict,
        prompt: str,
        duration: int = 5,
        resolution: str = "720p",
        ratio: str = "16:9",
        generate_audio: bool = True,
        ref_images: Optional[List[bytes]] = None,
        ref_video: Optional[bytes] = None,
        ref_audio: Optional[bytes] = None,
        ref_mode: str = "ref",
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        proj_id = await self._ensure_project_id()
        api_model = str(model_info.get("api_id") or "seedance-2-5")
        modes = list(model_info.get("yesand_modes") or ["refs", "frames"])

        # Decide mode ("refs" vs "frames")
        if "refs" not in modes:
            mode = "frames"
        elif ref_mode in ("frames", "first_last", "start_end") and "frames" in modes and not ref_video and not ref_audio:
            mode = "frames"
        else:
            mode = "refs"

        # Upload image references
        uploaded_refs: List[Dict[str, Any]] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        max_imgs = 2 if mode == "frames" else int(model_info.get("ref_limit") or 0)
        if raw_imgs and max_imgs > 0:
            raw_imgs = raw_imgs[:max_imgs]
            if status_cb:
                await status_cb(f"Загружаю фото-референсы ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs):
                mime = "image/png" if img_b[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
                ext = "png" if mime == "image/png" else "jpg"
                url = await self.upload_media(img_b, kind="image", mime=mime, ext=ext)
                label = ("First frame" if idx == 0 else "Last frame") if mode == "frames" else f"Image {idx + 1}"
                uploaded_refs.append({"url": url, "label": label})

        # Upload video reference
        uploaded_videos: List[Dict[str, Any]] = []
        if ref_video and mode == "refs" and model_info.get("video_ref"):
            if status_cb:
                await status_cb("Подготавливаю и загружаю видео-референс...")
            norm_vid = await asyncio.to_thread(_normalize_video_sync, ref_video, 29.5)
            v_url = await self.upload_media(norm_vid, kind="video", mime="video/mp4", ext="mp4")
            uploaded_videos.append({"url": v_url, "label": "Video 1"})

        # Upload audio reference
        uploaded_audios: List[Dict[str, Any]] = []
        if ref_audio and mode == "refs" and model_info.get("audio_ref"):
            if status_cb:
                await status_cb("Загружаю аудио-референс...")
            norm_aud = await asyncio.to_thread(_normalize_audio_sync, ref_audio, 29.5)
            a_url = await self.upload_media(norm_aud, kind="audio", mime="audio/mpeg", ext="mp3")
            uploaded_audios.append({"url": a_url, "label": "Audio 1"})

        if status_cb:
            await status_cb("Запускаю генерацию на сервере...")

        node = await self._request("POST", f"/projects/{proj_id}/free", json_body={"ep": 1, "kind": "video", "x": 100, "y": 100})
        node_id = str(node["id"])

        params: Dict[str, Any] = {
            "ratio": self._fit_ratio(model_info, ratio),
            "duration": self._fit_duration(model_info, duration),
            "mode": mode,
        }
        res_val = self._fit_resolution(model_info, resolution)
        if res_val:
            params["resolution"] = res_val
        if model_info.get("has_audio"):
            params["sound"] = bool(generate_audio)
        if model_info.get("yesand_format"):
            params["format"] = model_info["yesand_format"]

        patch_body: Dict[str, Any] = {
            "ep": 1,
            "prompt": (prompt or "").strip(),
            "model": api_model,
            "params": params,
            "refs": uploaded_refs,
            "videos": uploaded_videos,
            "audios": uploaded_audios,
        }
        try:
            await self._request("PATCH", f"/projects/{proj_id}/free/{node_id}", json_body=patch_body)
            job = await self._request(
                "POST",
                f"/projects/{proj_id}/jobs",
                json_body={
                    "kind": "free_generate",
                    "params": {
                        "ep": 1,
                        "node": node_id,
                        "confirm": True,
                        "max_credits": 5000,
                    },
                },
            )
        except Exception:
            asyncio.create_task(self._cleanup_node(proj_id, node_id))
            raise

        job_id = str(job["id"])
        self._task_meta[job_id] = {
            "project_id": proj_id,
            "node_id": node_id,
            "kind": "video",
            "created_at": time.time(),
        }
        return job_id

    async def create_image_task(
        self,
        model_info: dict,
        prompt: str,
        ratio: str = "1:1",
        resolution: str = "1K",
        ref_images: Optional[List[bytes]] = None,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        proj_id = await self._ensure_project_id()
        api_model = str(model_info.get("api_id") or "nano-banana-2")

        uploaded_refs: List[Dict[str, Any]] = []
        raw_imgs = [b for b in (ref_images or []) if b]
        max_imgs = int(model_info.get("ref_limit") or 0)
        if raw_imgs and max_imgs > 0:
            raw_imgs = raw_imgs[:max_imgs]
            if status_cb:
                await status_cb(f"Загружаю референс-фото ({len(raw_imgs)})...")
            for idx, img_b in enumerate(raw_imgs):
                mime = "image/png" if img_b[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
                ext = "png" if mime == "image/png" else "jpg"
                url = await self.upload_media(img_b, kind="image", mime=mime, ext=ext)
                uploaded_refs.append({"url": url, "label": f"Image {idx + 1}"})

        if model_info.get("min_ref_images", 0) > 0 and len(uploaded_refs) < int(model_info["min_ref_images"]):
            raise RuntimeError(
                f"Модель {model_info.get('name', api_model)} требует минимум {model_info['min_ref_images']} фото-референс."
            )

        if status_cb:
            await status_cb("Создаю задачу генерации фото...")

        node = await self._request("POST", f"/projects/{proj_id}/free", json_body={"ep": 1, "kind": "image", "x": 100, "y": 100})
        node_id = str(node["id"])

        params: Dict[str, Any] = {
            "ratio": self._fit_ratio(model_info, ratio),
            "mode": "refs",
        }
        res_val = self._fit_resolution(model_info, resolution)
        if res_val:
            params["resolution"] = res_val

        patch_body: Dict[str, Any] = {
            "ep": 1,
            "prompt": (prompt or "").strip(),
            "model": api_model,
            "params": params,
            "refs": uploaded_refs,
            "videos": [],
            "audios": [],
        }
        try:
            await self._request("PATCH", f"/projects/{proj_id}/free/{node_id}", json_body=patch_body)
            job = await self._request(
                "POST",
                f"/projects/{proj_id}/jobs",
                json_body={
                    "kind": "free_generate",
                    "params": {
                        "ep": 1,
                        "node": node_id,
                        "confirm": True,
                        "max_credits": 2000,
                    },
                },
            )
        except Exception:
            asyncio.create_task(self._cleanup_node(proj_id, node_id))
            raise

        job_id = str(job["id"])
        self._task_meta[job_id] = {
            "project_id": proj_id,
            "node_id": node_id,
            "kind": "image",
            "created_at": time.time(),
        }
        return job_id

    async def _cleanup_node(self, proj_id: str, node_id: str) -> None:
        try:
            await self._request("DELETE", f"/projects/{proj_id}/free/{node_id}?ep=1")
        except Exception:
            pass

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        meta = self._task_meta.get(task_id) or {}
        proj_id = meta.get("project_id") or await self._ensure_project_id()
        jobs = await self._request("GET", f"/projects/{proj_id}/jobs?limit=30")
        cur = None
        if isinstance(jobs, list):
            for j in jobs:
                if str(j.get("id")) == str(task_id):
                    cur = j
                    break

        if cur is None:
            return {"status": "running", "progress": 10}

        st = str(cur.get("status") or "").lower()
        result = cur.get("result") or {}
        if st == "succeeded":
            node_id = meta.get("node_id")
            if node_id:
                asyncio.create_task(self._cleanup_node(proj_id, node_id))
            self._task_meta.pop(task_id, None)
            vid_url = result.get("video") or result.get("video_url") or ""
            img_url = result.get("image") or result.get("image_url") or result.get("poster") or ""
            return {
                "status": "succeeded",
                "progress": 100,
                "video_url": vid_url,
                "videoUrl": vid_url,
                "image_url": img_url,
                "imageUrl": img_url,
                "url": vid_url or img_url,
            }

        if st in ("failed", "canceled", "cancelled", "error"):
            node_id = meta.get("node_id")
            if node_id:
                asyncio.create_task(self._cleanup_node(proj_id, node_id))
            self._task_meta.pop(task_id, None)
            err = str(cur.get("error") or "Генерация не удалась на сервере")
            if "\nTraceback" in err:
                err = err.split("\nTraceback", 1)[0].strip()
            return {"status": "failed", "error": err}

        elapsed = max(0.0, time.time() - float(meta.get("created_at") or time.time()))
        if st == "queued":
            pct = min(20, 6 + int(elapsed * 1.2))
            return {"status": "queued", "progress": pct}
        est = 25.0 if meta.get("kind") == "image" else 85.0
        pct = min(94, 18 + int((elapsed / est) * 74))
        return {"status": "running", "progress": pct}

    get_task_status = get_task

    def get_full_url(self, media_url: str) -> str:
        return str(media_url or "")

    async def download_media(self, url: str) -> bytes:
        sess = await self._get_session()
        headers = {"User-Agent": "Mozilla/5.0"}
        if "inspova.ai" in url:
            tok = await self._ensure_auth()
            headers["Authorization"] = f"Bearer {tok}"
        async with sess.get(url, headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"Ошибка скачивания результата (HTTP {resp.status}).")
            return await resp.read()

    async def download_video(self, url: str) -> bytes:
        return await self.download_media(url)

    async def download_image(self, url: str) -> bytes:
        return await self.download_media(url)
