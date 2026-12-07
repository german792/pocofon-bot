"""
Async client for Uvera AI (https://test.uvera.ai) video generation.
Supports:
- Cookie authentication (access_token + refresh_token)
- Automatic token refresh via POST /web/auth/refresh (with rotation persistence)
- Optional automatic email/password re-login via POST /web/auth/login
- Presigned reference image & video uploads (POST /web/upload/asset/presign -> PUT)
- Video task submission (POST /web/generation/video) with automatic audio/watermark fallback
- Status polling (GET /web/generation/video/status/{task_id}) and video downloading
"""

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

UVERA_BASE_URL = os.getenv("UVERA_BASE_URL", "https://test.uvera.ai").rstrip("/")
UVERA_ACCESS_TOKEN = (os.getenv("UVERA_ACCESS_TOKEN") or "").strip()
UVERA_REFRESH_TOKEN = (os.getenv("UVERA_REFRESH_TOKEN") or "").strip()
UVERA_EMAIL = (os.getenv("UVERA_EMAIL") or "").strip()
UVERA_PASSWORD = (os.getenv("UVERA_PASSWORD") or "").strip()

SESSION_FILE = Path(__file__).resolve().parent / ".uvera_session.json"

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _detect_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    return "image/jpeg"


def _detect_video_mime(data: bytes) -> str:
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(data) >= 12 and data[4:8] == b"ftyp" and b"qt  " in data[8:16]:
        return "video/quicktime"
    return "video/mp4"


async def prepare_reference_video(
    video_bytes: bytes,
    max_sec: float = 15.0,
    min_sec: float = 2.0,
    max_dim: int = 1280,
) -> Tuple[bytes, str]:
    """Normalize a Telegram reference video for Uvera (MP4 H.264/AAC, yuv420p, 2s..15s, <=1280px).
    Returns (processed_bytes, content_type).
    """
    if not video_bytes:
        return video_bytes, "video/mp4"

    tmp_dir = Path(tempfile.mkdtemp(prefix="uvera_vref_"))
    in_path = tmp_dir / "in_ref"
    out_path = tmp_dir / "out_ref.mp4"
    try:
        in_path.write_bytes(video_bytes)
        # Probe stream metadata
        dur = 0.0
        codec = ""
        pix_fmt = ""
        vw = 0
        vh = 0
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error",
                "-select_streams", "v:0",
                "-show_entries", "stream=codec_name,pix_fmt,width,height,duration",
                "-show_entries", "format=duration",
                "-of", "json",
                str(in_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode == 0 and stdout:
                info = json.loads(stdout.decode("utf-8", "ignore"))
                streams = info.get("streams") or []
                if streams and isinstance(streams[0], dict):
                    st0 = streams[0]
                    codec = str(st0.get("codec_name") or "").lower()
                    pix_fmt = str(st0.get("pix_fmt") or "").lower()
                    vw = int(st0.get("width") or 0)
                    vh = int(st0.get("height") or 0)
                    try:
                        dur = float(st0.get("duration") or 0.0)
                    except (TypeError, ValueError):
                        pass
                if dur <= 0:
                    try:
                        dur = float((info.get("format") or {}).get("duration") or 0.0)
                    except (TypeError, ValueError):
                        pass
        except Exception as probe_err:
            logger.debug(f"[uvera] ffprobe ref_video warning: {probe_err}")

        is_mp4 = _detect_video_mime(video_bytes) == "video/mp4"
        already_clean = (
            is_mp4
            and codec == "h264"
            and pix_fmt == "yuv420p"
            and (min_sec <= dur <= max_sec)
            and (vw > 0 and vh > 0 and max(vw, vh) <= max_dim)
            and len(video_bytes) <= 25 * 1024 * 1024
        )
        if already_clean:
            return video_bytes, "video/mp4"

        vf_parts: List[str] = []
        if vw > max_dim or vh > max_dim:
            vf_parts.append(
                f"scale='if(gte(iw,ih),min({max_dim},iw),-2)':'if(gte(iw,ih),-2,min({max_dim},ih))'"
            )
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        if 0 < dur < min_sec:
            pad_sec = round(min_sec - dur + 0.15, 2)
            vf_parts.append(f"tpad=stop_mode=clone:stop_duration={pad_sec}")
        vf_parts.append("format=yuv420p")

        cmd = [
            "ffmpeg", "-y", "-v", "error",
            "-i", str(in_path),
        ]
        if dur > max_sec or dur <= 0:
            cmd.extend(["-t", f"{max_sec:.2f}"])
        cmd.extend([
            "-vf", ",".join(vf_parts),
            "-map", "0:v:0",
            "-map", "0:a:0?",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac",
            "-b:a", "128k",
            "-movflags", "+faststart",
            str(out_path),
        ])
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=90.0)
        if proc.returncode == 0 and out_path.exists() and out_path.stat().st_size > 0:
            norm = out_path.read_bytes()
            logger.info(
                f"[uvera] Normalized ref_video ({codec or '?'}, {dur:.1f}s, {len(video_bytes)}B) "
                f"-> h264 MP4 ({len(norm)}B)"
            )
            return norm, "video/mp4"
        logger.warning(f"[uvera] ref_video normalize failed (rc={proc.returncode}): {stderr.decode('utf-8', 'ignore')[-200:]}")
    except Exception as exc:
        logger.warning(f"[uvera] ref_video prepare error: {exc}")
    finally:
        for p in (in_path, out_path):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        try:
            tmp_dir.rmdir()
        except Exception:
            pass
    return video_bytes, _detect_video_mime(video_bytes)


def _format_uvera_ref_prompt(prompt: str, image_count: int, has_video: bool) -> str:
    """Normalize @Video1 / @Image1 mentions to Uvera's [@Video1] / [@Image1] syntax."""
    text = (prompt or "").strip()
    if not text:
        text = "Follow [@Video1]" if has_video else "Cinematic video"

    # Convert bare @Video1 / @video -> [@Video1] (without double-wrapping [@Video1])
    text = re.sub(r"(?<!\[)@video(\d+)\b", lambda m: f"[@Video{m.group(1)}]", text, flags=re.I)
    text = re.sub(r"(?<!\[)@video\b", "[@Video1]", text, flags=re.I)
    text = re.sub(r"(?<!\[)@image(\d+)\b", lambda m: f"[@Image{m.group(1)}]", text, flags=re.I)
    text = re.sub(r"(?<!\[)@image\b", "[@Image1]", text, flags=re.I)

    if has_video and "[@Video1]" not in text:
        if image_count > 0 and "[@Image1]" not in text:
            img_tags = ", ".join(f"[@Image{i}]" for i in range(1, min(image_count, 9) + 1))
            text = f"Use {img_tags} as visual/character reference and [@Video1] as motion/video reference. {text}"
        else:
            text = f"Use [@Video1] as the video reference. {text}"
    return text


def _translate_uvera_error(code: Any, msg: str) -> str:
    try:
        code_int = int(code)
    except Exception:
        code_int = -1

    clean_msg = (msg or "").strip()
    if code_int in (20001, 20002):
        return "Сессия Uvera истекла. Обновите UVERA_REFRESH_TOKEN / UVERA_ACCESS_TOKEN (или задайте UVERA_EMAIL + UVERA_PASSWORD)."
    if code_int == 50001:
        return "Недостаточно кредитов (ucoins) на аккаунте Uvera."
    if code_int == 10004:
        return "На аккаунте уже выполняется конфликтующая генерация. Повторите через несколько секунд."
    if code_int == 40024:
        return "Запрос отклонён модерацией контента. Измените текст промпта или референсы."
    if clean_msg:
        return f"{clean_msg} (code {code_int})" if code_int > 0 else clean_msg
    return f"Ошибка сервера Uvera (code {code_int})"


class UveraClient:
    """Async client for test.uvera.ai video generation."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        access_token: Optional[str] = None,
        refresh_token: Optional[str] = None,
        email: Optional[str] = None,
        password: Optional[str] = None,
        session_file: Optional[Path] = None,
    ):
        self.base_url = (base_url or os.getenv("UVERA_BASE_URL") or UVERA_BASE_URL).rstrip("/")
        self.email = (email if email is not None else (os.getenv("UVERA_EMAIL") or UVERA_EMAIL)).strip()
        self.password = (password if password is not None else (os.getenv("UVERA_PASSWORD") or UVERA_PASSWORD)).strip()
        self.session_file = session_file or SESSION_FILE

        env_at = (access_token if access_token is not None else (os.getenv("UVERA_ACCESS_TOKEN") or UVERA_ACCESS_TOKEN)).strip()
        env_rt = (refresh_token if refresh_token is not None else (os.getenv("UVERA_REFRESH_TOKEN") or UVERA_REFRESH_TOKEN)).strip()

        saved_at, saved_rt = self._load_saved_tokens()
        # Prefer explicit args / env tokens unless saved tokens match a newer rotation of the same env token
        self.access_token: str = env_at or saved_at
        self.refresh_token: str = env_rt or saved_rt
        if saved_rt and (not env_rt or self._saved_source_matches(env_rt)):
            self.refresh_token = saved_rt
            if saved_at:
                self.access_token = saved_at
        self._env_seed_rt = env_rt
        self._lock = asyncio.Lock()

    def _load_saved_tokens(self) -> Tuple[str, str]:
        try:
            if self.session_file.exists():
                data = json.loads(self.session_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return str(data.get("access_token") or "").strip(), str(data.get("refresh_token") or "").strip()
        except Exception as exc:
            logger.debug(f"[uvera] Could not load session file: {exc}")
        return "", ""

    def _saved_source_matches(self, env_rt: str) -> bool:
        try:
            if self.session_file.exists():
                data = json.loads(self.session_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return str(data.get("seed_refresh_token") or "").strip() == env_rt
        except Exception:
            pass
        return False

    def _save_tokens(self) -> None:
        try:
            payload = {
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
                "seed_refresh_token": self._env_seed_rt,
            }
            tmp = self.session_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(self.session_file)
        except Exception as exc:
            logger.debug(f"[uvera] Could not persist session file: {exc}")
        self._sync_tokens_to_github_secrets_async()

    def _sync_tokens_to_github_secrets_async(self) -> None:
        """On GitHub Actions, persist rotated tokens back to encrypted Repo Secrets via `gh` CLI."""
        if os.getenv("GITHUB_ACTIONS", "").lower() != "true":
            return
        gh_pat = (os.getenv("GH_PAT") or "").strip()
        repo = (os.getenv("GITHUB_REPOSITORY") or "").strip()
        if not gh_pat or not repo or not self.refresh_token:
            return
        if not shutil.which("gh"):
            return

        rt_snapshot = self.refresh_token
        at_snapshot = self.access_token

        def _worker():
            env = os.environ.copy()
            env["GH_TOKEN"] = gh_pat
            for name, val in (("UVERA_REFRESH_TOKEN", rt_snapshot), ("UVERA_ACCESS_TOKEN", at_snapshot)):
                if not val:
                    continue
                try:
                    proc = subprocess.run(
                        ["gh", "secret", "set", name, "--repo", repo],
                        input=val,
                        text=True,
                        capture_output=True,
                        timeout=20,
                        env=env,
                    )
                    if proc.returncode == 0:
                        logger.info(f"[uvera] Synced rotated {name} to GitHub Secrets ({repo}).")
                    else:
                        logger.debug(f"[uvera] gh secret set {name} returned {proc.returncode}: {proc.stderr[:120]}")
                except Exception as exc:
                    logger.debug(f"[uvera] Could not sync {name} to GitHub Secrets: {exc}")

        threading.Thread(target=_worker, daemon=True).start()

    def update_tokens(self, access_token: str = "", refresh_token: str = "") -> None:
        """Update session cookies at runtime (e.g. via admin /token command)."""
        if access_token:
            self.access_token = access_token.strip()
        if refresh_token:
            self.refresh_token = refresh_token.strip()
            self._env_seed_rt = self.refresh_token
        self._save_tokens()

    def get_full_url(self, url_or_path: str) -> str:
        raw = str(url_or_path or "").strip()
        if not raw:
            return ""
        if raw.startswith(("http://", "https://")):
            return raw
        return f"{self.base_url}/{raw.lstrip('/')}"

    def _cookie_header(self) -> str:
        parts: List[str] = []
        if self.access_token:
            parts.append(f"access_token={self.access_token}")
        if self.refresh_token:
            parts.append(f"refresh_token={self.refresh_token}")
        return "; ".join(parts)

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        h: Dict[str, str] = {
            "Accept": "application/json",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/create/short/free",
            "User-Agent": _DEFAULT_UA,
        }
        cookie = self._cookie_header()
        if cookie:
            h["Cookie"] = cookie
        if extra:
            h.update(extra)
        return h

    def _capture_cookies(self, resp: httpx.Response) -> bool:
        """Capture any updated access_token / refresh_token cookies from response."""
        updated = False
        new_at = resp.cookies.get("access_token")
        new_rt = resp.cookies.get("refresh_token")

        # Also inspect raw Set-Cookie headers in case of path/domain scoping
        for sc in resp.headers.get_list("set-cookie"):
            pair = sc.split(";", 1)[0]
            if "=" not in pair:
                continue
            k, v = pair.split("=", 1)
            k = k.strip()
            v = v.strip()
            if k == "access_token" and v and not new_at:
                new_at = v
            elif k == "refresh_token" and v and not new_rt:
                new_rt = v

        if new_at and new_at != self.access_token:
            self.access_token = new_at
            updated = True
        if new_rt and new_rt != self.refresh_token:
            self.refresh_token = new_rt
            updated = True
        if updated:
            self._save_tokens()
        return updated

    async def _login_with_password(self) -> bool:
        """Re-authenticate via POST /web/auth/login if UVERA_EMAIL and UVERA_PASSWORD are set."""
        if not self.email or not self.password:
            return False
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"{self.base_url}/web/auth/login",
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Origin": self.base_url,
                    "Referer": f"{self.base_url}/create/short/free",
                    "User-Agent": _DEFAULT_UA,
                },
                json={"email": self.email, "password": self.password},
            )
            self._capture_cookies(resp)
            if resp.status_code < 400:
                try:
                    body = resp.json()
                    if isinstance(body, dict):
                        data = body.get("data") or {}
                        if isinstance(data, dict):
                            if data.get("access_token"):
                                self.access_token = str(data["access_token"]).strip()
                            if data.get("refresh_token"):
                                self.refresh_token = str(data["refresh_token"]).strip()
                            self._save_tokens()
                        if body.get("code") == 0 and (self.access_token or self.refresh_token):
                            logger.info("[uvera] Re-authenticated via email/password successfully.")
                            return True
                except Exception:
                    pass
        return False

    async def _refresh_session(self, failed_access_token: str = "") -> None:
        """Refresh access_token using refresh_token, with password login fallback."""
        async with self._lock:
            # Another concurrent request already refreshed the token while we waited on the lock
            if failed_access_token and self.access_token and self.access_token != failed_access_token:
                return

            if self.refresh_token:
                async with httpx.AsyncClient(timeout=25.0) as client:
                    resp = await client.post(
                        f"{self.base_url}/web/auth/refresh",
                        headers=self._headers({"Content-Type": "application/json"}),
                        json={},
                    )
                    got_cookies = self._capture_cookies(resp)
                    body: Dict[str, Any] = {}
                    try:
                        body = resp.json()
                    except Exception:
                        pass
                    if resp.status_code < 400 and isinstance(body, dict) and body.get("code") == 0:
                        data = body.get("data") or {}
                        body_updated = False
                        if isinstance(data, dict):
                            at_body = str(data.get("access_token") or "").strip()
                            rt_body = str(data.get("refresh_token") or "").strip()
                            if at_body and at_body != self.access_token:
                                self.access_token = at_body
                                body_updated = True
                            if rt_body and rt_body != self.refresh_token:
                                self.refresh_token = rt_body
                                body_updated = True
                            if body_updated:
                                self._save_tokens()
                        if got_cookies or body_updated or self.access_token:
                            logger.info("[uvera] Refreshed session cookies successfully.")
                            return

            if await self._login_with_password():
                return

            raise RuntimeError(
                "Сессия Uvera не активна или истекла. Задайте актуальный UVERA_REFRESH_TOKEN "
                "(и/или UVERA_ACCESS_TOKEN, либо UVERA_EMAIL + UVERA_PASSWORD)."
            )

    async def _request_json(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
        timeout: float = 45.0,
    ) -> Dict[str, Any]:
        """Make an authenticated /web/* request with automatic refresh-and-retry on 20001/20002."""
        if not self.access_token and not self.refresh_token and not (self.email and self.password):
            raise RuntimeError(
                "Не настроена авторизация Uvera (UVERA_REFRESH_TOKEN / UVERA_ACCESS_TOKEN / UVERA_EMAIL)."
            )

        if not self.access_token:
            await self._refresh_session()

        url = f"{self.base_url}{path}"
        extra = {"Content-Type": "application/json"} if json_body is not None else None

        async with httpx.AsyncClient(timeout=timeout) as client:
            used_at = self.access_token
            resp = await client.request(method, url, headers=self._headers(extra), json=json_body)
            self._capture_cookies(resp)

            need_refresh = resp.status_code == 401
            data: Dict[str, Any] = {}
            if resp.content:
                try:
                    parsed = resp.json()
                    if isinstance(parsed, dict):
                        data = parsed
                except Exception:
                    pass
            if data.get("code") in (20001, 20002):
                need_refresh = True

            if need_refresh:
                await self._refresh_session(failed_access_token=used_at)
                resp = await client.request(method, url, headers=self._headers(extra), json=json_body)
                self._capture_cookies(resp)
                data = {}
                if resp.content:
                    try:
                        parsed = resp.json()
                        if isinstance(parsed, dict):
                            data = parsed
                    except Exception:
                        pass

            if resp.status_code >= 400 and not data:
                raise RuntimeError(f"Ошибка сервера Uvera ({resp.status_code}): {resp.text[:200]}")
            return data

    async def get_video_models(self) -> List[Dict[str, Any]]:
        """Fetch live active video models from GET /web/video-models."""
        res = await self._request_json("GET", "/web/video-models", timeout=25.0)
        if res.get("code") != 0:
            raise RuntimeError(_translate_uvera_error(res.get("code"), str(res.get("msg") or "")))
        data = res.get("data") or {}
        models = data.get("models") if isinstance(data, dict) else []
        return models if isinstance(models, list) else []

    async def get_balance(self) -> Dict[str, Any]:
        """Fetch current account credit balance from GET /web/wallet/balance."""
        res = await self._request_json("GET", "/web/wallet/balance", timeout=20.0)
        if res.get("code") != 0:
            raise RuntimeError(_translate_uvera_error(res.get("code"), str(res.get("msg") or "")))
        data = res.get("data")
        return data if isinstance(data, dict) else {}

    async def upload_reference_asset(
        self,
        data: bytes,
        content_type: str = "image/jpeg",
        folder: str = "storyboard",
    ) -> str:
        """Presign and upload a reference image or video, returning its public_url."""
        presign = await self._request_json(
            "POST",
            "/web/upload/asset/presign",
            json_body={
                "folder": folder,
                "content_type": content_type,
                "size": len(data),
            },
            timeout=30.0,
        )
        if presign.get("code") != 0:
            raise RuntimeError(
                f"Ошибка загрузки референса: {_translate_uvera_error(presign.get('code'), str(presign.get('msg') or ''))}"
            )
        pdata = presign.get("data") or {}
        upload_url = str(pdata.get("upload_url") or pdata.get("uploadUrl") or "").strip()
        public_url = str(pdata.get("public_url") or pdata.get("publicUrl") or "").strip()
        if not upload_url or not public_url:
            raise RuntimeError("Сервер Uvera не вернул ссылку для загрузки референса.")

        async with httpx.AsyncClient(timeout=120.0) as client:
            put_resp = await client.put(
                upload_url,
                headers={"Content-Type": content_type},
                content=data,
            )
            if put_resp.status_code >= 400:
                raise RuntimeError(f"Не удалось загрузить файл референса ({put_resp.status_code}).")
        return public_url

    async def create_video_task(
        self,
        model_info: Dict[str, Any],
        prompt: str,
        duration: int = 5,
        resolution: str = "720p",
        ratio: str = "16:9",
        generate_audio: bool = True,
        ref_images: Optional[List[bytes]] = None,
        ref_video: Optional[bytes] = None,
        watermark: bool = False,
        status_cb: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> str:
        """Submit POST /web/generation/video and return task_id."""
        model_id = str(model_info.get("api_id") or "seedance-2-fast")
        allowed_durs = model_info.get("durations") or [5]
        dur = int(duration or allowed_durs[0])
        if dur not in allowed_durs:
            dur = min(allowed_durs, key=lambda d: abs(d - dur))

        allowed_res = list(model_info.get("resolutions") or ["720p"])
        res = str(resolution or allowed_res[0]).strip().lower()
        if res not in allowed_res:
            res = "720p" if "720p" in allowed_res else allowed_res[0]

        allowed_ratios = list(model_info.get("ratios") or ["16:9", "9:16", "1:1"])
        rat = str(ratio or "16:9").strip()
        if rat == "auto" or rat not in allowed_ratios:
            rat = "16:9" if "16:9" in allowed_ratios else allowed_ratios[0]

        imgs = [b for b in (ref_images or []) if b]
        max_refs = int(model_info.get("ref_limit") or 0)
        if model_info.get("requires_image") and not imgs:
            raise RuntimeError(f"Для модели {model_info.get('name', model_id)} требуется прикрепить фото-референс.")

        uploaded_images: List[str] = []
        if imgs and max_refs > 0:
            if status_cb:
                try:
                    await status_cb(f"Загрузка фото-референсов ({min(len(imgs), max_refs)} шт.)...")
                except Exception:
                    pass
            for img_bytes in imgs[:max_refs]:
                mime = _detect_image_mime(img_bytes)
                url = await self.upload_reference_asset(img_bytes, content_type=mime)
                uploaded_images.append(url)

        uploaded_video: Optional[str] = None
        if ref_video and model_info.get("video_ref"):
            if status_cb:
                try:
                    await status_cb("Подготовка и загрузка видео-референса...")
                except Exception:
                    pass
            norm_video, vmime = await prepare_reference_video(ref_video, max_sec=15.0, min_sec=2.0)
            uploaded_video = await self.upload_reference_asset(norm_video, content_type=vmime)

        final_prompt = _format_uvera_ref_prompt(
            prompt=prompt,
            image_count=len(uploaded_images),
            has_video=bool(uploaded_video),
        )

        payload: Dict[str, Any] = {
            "prompt": final_prompt,
            "image_urls": uploaded_images if uploaded_images else None,
            "video_url": uploaded_video,
            "duration": dur,
            "ratio": rat,
            "resolution": res,
            "generate_audio": bool(generate_audio),
            "model": model_id,
            "watermark": bool(watermark),
            "render_session_id": None,
        }

        async def _submit_with_queue_wait(body: Dict[str, Any]) -> Dict[str, Any]:
            """Submit task; if Uvera reports 10004 (another task in progress), wait and retry."""
            max_wait_attempts = 45  # ~6 minutes
            for attempt in range(max_wait_attempts):
                res_json = await self._request_json("POST", "/web/generation/video", json_body=body, timeout=60.0)
                if res_json.get("code") != 10004:
                    return res_json
                if attempt == 0 or attempt % 2 == 0:
                    logger.info(f"[uvera] Account busy (10004), waiting for previous task ({attempt + 1}/{max_wait_attempts})...")
                    if status_cb:
                        try:
                            await status_cb(f"Очередь на сервере (ждём завершения предыдущего видео)...")
                        except Exception:
                            pass
                await asyncio.sleep(8.0)
            return await self._request_json("POST", "/web/generation/video", json_body=body, timeout=60.0)

        resp_data = await _submit_with_queue_wait(payload)

        # Retry without audio if blocked by audio safety/copyright (mirrors Uvera frontend behavior)
        if resp_data.get("code") != 0 and payload["generate_audio"]:
            err_msg = str(resp_data.get("msg") or "").lower()
            if any(k in err_msg for k in ("audio", "copyright", "voice", "sound", "音频")):
                logger.warning(f"[uvera] Audio rejected for {model_id}, retrying with generate_audio=False...")
                payload["generate_audio"] = False
                resp_data = await _submit_with_queue_wait(payload)

        # Retry with watermark=True if tier does not allow watermark=False
        if resp_data.get("code") != 0 and not payload["watermark"]:
            err_msg = str(resp_data.get("msg") or "").lower()
            if any(k in err_msg for k in ("watermark", "tier", "upgrade", "水印")):
                logger.warning(f"[uvera] watermark=False rejected for {model_id}, retrying with watermark=True...")
                payload["watermark"] = True
                resp_data = await _submit_with_queue_wait(payload)

        # Only retry video-only if backend specifically rejected combining image_urls + video_url
        # (never drop image_urls on 10004 busy, 50001 credits, 40024 moderation, or 20001/20002 auth)
        if (
            resp_data.get("code") not in (0, 10004, 50001, 40024, 20001, 20002)
            and payload.get("video_url")
            and payload.get("image_urls")
        ):
            logger.warning(f"[uvera] Combined image_urls + video_url rejected ({resp_data.get('msg')}), retrying video_url only...")
            payload["image_urls"] = None
            resp_data = await _submit_with_queue_wait(payload)

        if resp_data.get("code") != 0:
            raise RuntimeError(_translate_uvera_error(resp_data.get("code"), str(resp_data.get("msg") or "")))

        data = resp_data.get("data") or {}
        task_id = str(
            (data.get("task_id") if isinstance(data, dict) else None)
            or (data.get("taskId") if isinstance(data, dict) else None)
            or (data.get("id") if isinstance(data, dict) else None)
            or ""
        ).strip()
        if not task_id:
            raise RuntimeError(f"Сервер Uvera не вернул ID задачи генерации ({str(resp_data)[:200]}).")
        return task_id

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        """Poll GET /web/generation/video/status/{task_id}."""
        res = await self._request_json("GET", f"/web/generation/video/status/{task_id}", timeout=25.0)
        if res.get("code") != 0:
            if res.get("code") in (20001, 20002):
                return {"status": "failed", "error": _translate_uvera_error(res.get("code"), str(res.get("msg") or ""))}
            return {"status": "processing", "progress": 0.25}

        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        st = str(data.get("status") or "processing").strip().lower()

        if st in ("completed", "succeeded", "done"):
            vurl = str(data.get("video_url") or data.get("videoUrl") or "").strip()
            full = self.get_full_url(vurl)
            if not full:
                return {"status": "failed", "error": "Генерация завершилась, но ссылка на видео не получена."}
            return {"status": "succeeded", "videoUrl": full, "video_url": full, "progress": 1.0}

        if st in ("failed", "error", "cancelled", "timeout"):
            err = str(
                data.get("error_message")
                or data.get("error")
                or res.get("msg")
                or "Генерация завершилась с ошибкой."
            ).strip()
            return {"status": "failed", "error": err}

        if st in ("pending", "queued"):
            return {"status": "queued", "progress": 0.1}

        return {"status": "processing", "progress": 0.5}

    async def download_video(self, url_or_path: str) -> bytes:
        full_url = self.get_full_url(url_or_path)
        async with httpx.AsyncClient(timeout=180.0, follow_redirects=True) as client:
            if ".uvera.ai" in full_url:
                if not self.access_token:
                    await self._refresh_session()
                # Mint CloudFront signed cookies (Path=/media, /hls/ai, /thumb, /media-raw)
                cookie_ep = "/web/stream/media-raw-cookie" if "/media-raw" in full_url else "/web/stream/free-cookie"
                rc = await client.get(f"{self.base_url}{cookie_ep}", headers=self._headers())
                self._capture_cookies(rc)
                need_refresh = rc.status_code == 401
                if not need_refresh and rc.content:
                    try:
                        if rc.json().get("code") in (20001, 20002):
                            need_refresh = True
                    except Exception:
                        pass
                if need_refresh:
                    await self._refresh_session(failed_access_token=self.access_token)
                    rc = await client.get(f"{self.base_url}{cookie_ep}", headers=self._headers())
                    self._capture_cookies(rc)

                resp = await client.get(
                    full_url,
                    headers={
                        "Referer": f"{self.base_url}/create/short/free",
                        "Origin": self.base_url,
                        "User-Agent": _DEFAULT_UA,
                    },
                )
            else:
                resp = await client.get(full_url, headers={"User-Agent": _DEFAULT_UA})

            resp.raise_for_status()
            return resp.content
