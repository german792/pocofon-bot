import asyncio
from collections import deque
import html
import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict, Any
from aiogram import Bot
from aiogram.types import FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from api_client import (
    SeedanceAPIClient,
    SeedanceV2Client,
    GrokVideoClient,
    MiniMaxClient,
    QwenImageClient,
    DaVinciClient,
    translate_server_error,
)
from loremotion_client import LoreMotionClient
from gencpu_client import GenCPUClient
from ark_client import ArkClient
from trycena_client import TrycenaClient
from uvera_client import UveraClient
from yesand_client import YesAndClient, _normalize_video_sync
from seele_client import SeeleClient
from rh_studio_client import RHStudioClient
from alteredreality_client import AlteredRealityClient
from begin_client import BeginStudioClient
from nereo_client import NereoClient
from sevenart_client import SevenArtClient
from vigoo_client import VigooClient
from digen_client import DigenClient
from rolling_client import RollingClient
from neurona_client import NeuronaClient
from flyu_client import FlyUClient
from config import (
    MODELS,
    BASE_DIR,
    DEFAULT_MODEL,
    VIDEO_REF_MODEL_KEYS,
    MAX_CONCURRENT_JOBS,
    calculate_credit_cost,
)
import image_utils
import history_manager
import daily_limits
from emoji_theme import ce, cbtn, loader_emoji
from watermark_utils import (
    apply_watermark,
    apply_watermark_image,
    extract_frame_from_video,
    extract_audio_from_video,
    remove_source_tv_watermark,
    trim_video_outro,
)

logger = logging.getLogger(__name__)

VIDEOS_DIR = BASE_DIR / "videos"
VIDEOS_DIR.mkdir(exist_ok=True)


def render_progress_bar(percent: int, width: int = 12) -> str:
    """Render a compact modern progress bar for Telegram HTML messages."""
    percent = max(0, min(100, percent))
    filled = int(round(width * percent / 100))
    empty = width - filled
    bar = "▰" * filled + "▱" * empty
    return f"{bar}  <b>{percent}%</b>"


async def _video_has_audio(video_path: Path) -> bool:
    """Return True if the media file contains at least one audio stream."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=codec_type",
            "-of", "csv=p=0",
            str(video_path),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
        return proc.returncode == 0 and bool(stdout.decode("utf-8", "ignore").strip())
    except Exception:
        return False


def _quote(text: str, limit: int = 500) -> str:
    """Prompt as a collapsible blockquote (keeps cards short on a phone screen)."""
    text = (text or "").strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + "…"
    return f"<blockquote expandable>{html.escape(text)}</blockquote>"


def _telegram_photo_ready(path: Path) -> Path:
    """Telegram отклоняет фото тяжелее ~10 МБ или с суммой сторон больше 10000 px.
    Большие 2K/4K результаты переводим в JPEG нужного размера; маленькие не трогаем."""
    from PIL import Image
    with Image.open(path) as src:
        w, h = src.size
        small_enough = path.stat().st_size <= 9_500_000 and max(w, h) <= 4096 and (w + h) <= 9500
        if small_enough:
            return path
        im = src.convert("RGB")
    scale = min(1.0, 2560 / max(w, h), 9000 / (w + h))
    if scale < 1.0:
        im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
    out = path.with_name(path.stem + ".tg.jpg")
    for q in (95, 90, 85, 80, 75):
        im.save(out, "JPEG", quality=q, optimize=True)
        if out.stat().st_size <= 9_500_000:
            break
    return out


RESULT_EFFECT_ID = "5046509860389126442"  # 🎉 message effect (private chats only)
SPINNER_FRAMES = ("🌑", "🌒", "🌓", "🌔", "🌕", "🌖", "🌗", "🌘")


async def _make_cover(video_path) -> Optional[Path]:
    """Grab a nice poster frame (~1 s in) so the video looks good in the chat list."""
    try:
        cover = Path(str(video_path)).with_suffix(".cover.jpg")
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-loglevel", "error", "-ss", "1", "-i", str(video_path),
            "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", str(cover),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=20)
        if cover.exists() and cover.stat().st_size > 0:
            return cover
    except Exception as e:
        logger.debug(f"cover extraction failed: {e}")
    return None


def _result_keyboard(user_id: int, kind: str = "video", extra_rows=None) -> InlineKeyboardMarkup:
    """Buttons under a finished result: quick way to start the next generation."""
    rows = list(extra_rows or [])
    if kind == "image":
        rows.append([
            cbtn("Ещё фото", callback_data=f"open_menu:image:{user_id}", icon_key="wand", fallback_emoji="🖼", style="success"),
            cbtn("В видео", callback_data=f"open_menu:video:{user_id}", icon_key="rocket", fallback_emoji="🎬", style="primary"),
        ])
    elif kind == "3d":
        rows.append([
            cbtn("Ещё 3D", callback_data=f"open_menu:3d:{user_id}", icon_key="cube", fallback_emoji="🧊", style="success"),
            cbtn("Видео", callback_data=f"open_menu:video:{user_id}", icon_key="rocket", fallback_emoji="🎬", style="primary"),
        ])
    else:
        rows.append([
            cbtn("Ещё видео", callback_data=f"open_menu:video:{user_id}", icon_key="rocket", fallback_emoji="🎬", style="success"),
            cbtn("Фото", callback_data=f"open_menu:image:{user_id}", icon_key="wand", fallback_emoji="🖼", style="primary"),
        ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def estimate_progress(elapsed: int, duration: int, status: str, server_progress: Optional[float] = None) -> int:
    """Calculate smooth estimated progress percentage based on elapsed seconds and server progress."""
    if status == "queued" and elapsed <= 12:
        return min(10, max(2, elapsed // 2))
    target_sec = 140 + max(0, max(5, duration) - 5) * 10
    if elapsed <= target_sec * 0.85:
        pct = int((elapsed / (target_sec * 0.85)) * 85)
        est = max(6, min(85, pct))
    else:
        overtime = elapsed - target_sec * 0.85
        extra = int(12 * (1 - 1 / (1 + overtime / 90.0)))
        est = min(97, 85 + extra)

    if server_progress is not None and server_progress > 0:
        srv_pct = min(98, int(server_progress)) if server_progress > 1 else min(98, int(server_progress * 100))
        return max(est, srv_pct)
    return est


@dataclass(eq=False)
class GenerationJob:
    user_id: int
    chat_id: int
    status_message_id: int
    model_key: str
    prompt: str
    duration: int
    resolution: str
    ratio: str
    generate_audio: bool
    image_bytes: Optional[bytes]
    user_name: str = ""
    reply_to_message_id: Optional[int] = None
    ref_images: List[bytes] = field(default_factory=list)
    ref_mode: str = "ref"
    audio_bytes: Optional[bytes] = None
    ref_video: Optional[bytes] = None
    voice_id: str = ""
    voice_mode: str = "tts"
    music_lyrics_mode: str = "auto"
    music_lyrics: str = ""
    music_specs: Dict[str, str] = field(default_factory=dict)
    motion_orient: str = "image"
    watermark_id: str = ""
    show_watermark_username: Optional[bool] = None
    is_admin: bool = False
    job_id: str = field(default_factory=lambda: f"tg_{uuid.uuid4().hex[:12]}")

    def get_all_ref_images(self) -> List[bytes]:
        if self.ref_images:
            return self.ref_images
        if self.image_bytes:
            return [self.image_bytes]
        return []


class GenerationQueue:
    def __init__(
        self,
        bot: Bot,
        api_client: Optional[SeedanceAPIClient] = None,
        v2_client: Optional[SeedanceV2Client] = None,
        grok_client: Optional[GrokVideoClient] = None,
        minimax_client: Optional[MiniMaxClient] = None,
        qwen_client: Optional[QwenImageClient] = None,
        davinci_client: Optional[DaVinciClient] = None,
        loremotion_client: Optional[LoreMotionClient] = None,
        gencpu_client: Optional[GenCPUClient] = None,
        ark_client: Optional[ArkClient] = None,
        trycena_client: Optional[TrycenaClient] = None,
        uvera_client: Optional[UveraClient] = None,
        yesand_client: Optional[YesAndClient] = None,
        seele_client: Optional[SeeleClient] = None,
        rh_studio_client: Optional[RHStudioClient] = None,
        ar_client: Optional[AlteredRealityClient] = None,
        begin_client: Optional[BeginStudioClient] = None,
        nereo_client: Optional[NereoClient] = None,
        sevenart_client: Optional[SevenArtClient] = None,
        vigoo_client: Optional[VigooClient] = None,
        digen_client: Optional[DigenClient] = None,
        rolling_client: Optional[RollingClient] = None,
        neurona_client: Optional[NeuronaClient] = None,
        flyu_client: Optional[FlyUClient] = None,
    ):
        self.bot = bot
        self.loremotion_client = loremotion_client or LoreMotionClient()
        self.gencpu_client = gencpu_client or GenCPUClient()
        self.ark_client = ark_client or ArkClient()
        self.trycena_client = trycena_client or TrycenaClient()
        self.uvera_client = uvera_client or UveraClient()
        self.yesand_client = yesand_client or YesAndClient()
        self.seele_client = seele_client or SeeleClient()
        self.rh_studio_client = rh_studio_client or RHStudioClient()
        self.ar_client = ar_client or AlteredRealityClient()
        self.begin_client = begin_client or BeginStudioClient()
        self.nereo_client = nereo_client or NereoClient()
        self.sevenart_client = sevenart_client or SevenArtClient()
        self.vigoo_client = vigoo_client or VigooClient()
        self.digen_client = digen_client or DigenClient()
        self.rolling_client = rolling_client or RollingClient()
        self.neurona_client = neurona_client or NeuronaClient()
        self.flyu_client = flyu_client or FlyUClient()
        self.api_client = api_client
        self.v2_client = v2_client
        self.grok_client = grok_client
        self.minimax_client = minimax_client
        self.qwen_client = qwen_client
        self.davinci_client = davinci_client or self.loremotion_client
        self.queue: asyncio.Queue[GenerationJob] = asyncio.Queue()
        self.waiting_queue: deque[GenerationJob] = deque()
        self.worker_tasks: List[asyncio.Task] = []
        self.is_running = False
        self.active_regular_count: int = 0
        self.active_regular_users: set[int] = set()
        self.active_admin_count: int = 0
        self.max_concurrent_jobs = MAX_CONCURRENT_JOBS
        self._dispatch_lock = asyncio.Lock()
        self._last_msg_text: dict[int, str] = {}

    @property
    def active_count(self) -> int:
        return self.active_regular_count + self.active_admin_count

    def start(self):
        """Initialize queue runner (max concurrent regular slots + admin priority bypass)."""
        if not self.is_running:
            self.is_running = True
            logger.info(
                f"GenerationQueue started (max_concurrent_jobs={self.max_concurrent_jobs}, admin bypass enabled)."
            )

    async def stop(self):
        """Stop all active tasks and clear pending queue cleanly."""
        self.is_running = False
        self.waiting_queue.clear()
        for t in list(self.worker_tasks):
            t.cancel()
        for t in list(self.worker_tasks):
            try:
                await t
            except asyncio.CancelledError:
                pass
        self.worker_tasks.clear()
        self.active_regular_count = 0
        self.active_regular_users.clear()
        self.active_admin_count = 0

    def get_queue_size(self) -> int:
        """Returns number of jobs currently waiting in queue."""
        return len(self.waiting_queue)

    def get_active_regular_count(self) -> int:
        return self.active_regular_count

    def _spawn_job_task(self, job: GenerationJob, is_admin_bypass: bool) -> None:
        task = asyncio.create_task(self._run_job(job, is_admin_bypass=is_admin_bypass))
        self.worker_tasks.append(task)
        task.add_done_callback(lambda t: self.worker_tasks.remove(t) if t in self.worker_tasks else None)

    async def add_job(self, job: GenerationJob) -> int:
        """Schedule job: admins run immediately without queue; regular users share max_concurrent_jobs slots.
        Returns 0 if started immediately, or 1-based queue position if waiting."""
        queue_pos = 0
        async with self._dispatch_lock:
            if job.is_admin:
                self.active_admin_count += 1
                self._spawn_job_task(job, is_admin_bypass=True)
                logger.info(
                    f"[queue] admin user={job.user_id} started immediately (bypass, active_regular={self.active_regular_count}/{self.max_concurrent_jobs}, waiting={len(self.waiting_queue)})"
                )
            elif (
                self.active_regular_count < self.max_concurrent_jobs
                and job.user_id not in self.active_regular_users
            ):
                self.active_regular_count += 1
                self.active_regular_users.add(job.user_id)
                self._spawn_job_task(job, is_admin_bypass=False)
                logger.info(
                    f"[queue] user={job.user_id} started immediately (slot {self.active_regular_count}/{self.max_concurrent_jobs})"
                )
            else:
                self.waiting_queue.append(job)
                queue_pos = len(self.waiting_queue)
                logger.info(
                    f"[queue] user={job.user_id} queued at pos #{queue_pos} (active_regular={self.active_regular_count}/{self.max_concurrent_jobs})"
                )

        if queue_pos > 0:
            await self._update_status(job, self.format_waiting_message(job, queue_pos))
        return queue_pos

    async def _dispatch_next(self) -> None:
        """Start queued regular jobs while free slots remain (max 1 active per regular user, max_concurrent_jobs total)."""
        to_refresh: List[tuple[int, GenerationJob]] = []
        async with self._dispatch_lock:
            while self.active_regular_count < self.max_concurrent_jobs and self.waiting_queue:
                picked_idx = -1
                for idx, cand in enumerate(self.waiting_queue):
                    if cand.user_id not in self.active_regular_users:
                        picked_idx = idx
                        break
                if picked_idx < 0:
                    break
                next_job = self.waiting_queue[picked_idx]
                del self.waiting_queue[picked_idx]
                self.active_regular_count += 1
                self.active_regular_users.add(next_job.user_id)
                self._spawn_job_task(next_job, is_admin_bypass=False)
                logger.info(
                    f"[queue] dispatched waiting user={next_job.user_id} (slot {self.active_regular_count}/{self.max_concurrent_jobs}, remaining_waiting={len(self.waiting_queue)})"
                )
            for idx, waiting_job in enumerate(self.waiting_queue):
                to_refresh.append((idx + 1, waiting_job))

        if to_refresh:
            for pos, waiting_job in to_refresh:
                asyncio.create_task(
                    self._update_status(waiting_job, self.format_waiting_message(waiting_job, pos))
                )

    def format_waiting_message(self, job: GenerationJob, position: int) -> str:
        """Render clean status card while a job waits in the FIFO queue."""
        model_info = MODELS.get(job.model_key, MODELS[DEFAULT_MODEL])
        model_name = html.escape(str(model_info["name"]))
        backend = model_info["backend"]
        dur_label = "Авто" if job.duration == -1 else f"{job.duration} сек"
        ref_count = len(job.get_all_ref_images())
        user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""

        chips = []
        if backend in ("promptwise_image", "davinci_image", "qwen_image", "yesand_image", "seele_image", "begin_image", "nereo_image", "sevenart_image", "vigoo_image", "digen_image", "rolling_image", "neurona_image", "flyu_image"):
            res_part = f"{job.resolution} · " if job.resolution and model_info.get("resolutions") else ""
            chips.append(f"{res_part}{job.ratio}")
        elif backend in ("digen_voice", "promptwise_voice", "davinci_voice", "flyu_voice"):
            chips.append("Голос")
        elif backend in ("promptwise_audio", "davinci_music", "nereo_music", "sevenart_music", "flyu_music"):
            chips.append("Музыка")
        else:
            parts = [dur_label]
            if job.resolution and model_info.get("resolutions"):
                parts.append(job.resolution)
            if job.ratio and model_info.get("ratios"):
                parts.append(job.ratio)
            chips.append(" · ".join(parts))
        if ref_count > 0:
            chips.append(f"{ce('pin', '📎')} {ref_count}")
        if job.ref_video:
            chips.append(f"{ce('console', '🎞')} видео-реф")
        chips_line = "  ·  ".join(chips)
        same_user_busy = (
            job.user_id in self.active_regular_users
            and self.active_regular_count < self.max_concurrent_jobs
        )
        wait_note = (
            "Ваша предыдущая генерация ещё выполняется · эта задача стартует автоматически сразу после неё."
            if same_user_busy
            else f"Занято слотов: {min(self.max_concurrent_jobs, self.active_regular_count)}/{self.max_concurrent_jobs} · генерация начнётся автоматически, как только освободится место."
        )

        return (
            f"⏳ <b>Вы в очереди: позиция #{position}</b>\n"
            f"{user_line}\n"
            f"{_quote(job.prompt)}\n"
            f"<b>{model_name}</b>  ·  {chips_line}\n\n"
            f"<i>{wait_note}</i>"
        )

    async def _run_job(self, job: GenerationJob, is_admin_bypass: bool = False):
        try:
            await self._process_job(job)
        except Exception as e:
            if MODELS.get(job.model_key, {}).get("category", "video") == "video":
                daily_limits.refund_video(job.user_id)
            logger.error(f"Error processing job for user {job.user_id}: {e}", exc_info=True)
            err_safe = re.sub(
                r"\b(FlyUClient|NeuronaClient|RollingClient|DigenClient|VigooClient|SevenArtClient|NereoClient|BeginStudioClient|SeeleClient|AlteredRealityClient|RHStudioClient|YesAndClient|UveraClient|TrycenaClient|flyu(?:\.ai)?|tools518(?:\.cn)?|art-neurona(?:\.com)?|neurona|rolling(?:\.actor)?|digen|vigoo|7art|genescape|nereo|beginstudio|seeles|alteredreality|yesand|uvera)\b",
                "сервер",
                str(e),
                flags=re.IGNORECASE,
            )
            await self._update_status(
                job,
                f"{ce('alert', '❌')} <b>Произошла ошибка при генерации:</b>\n{html.escape(err_safe[:260])}\nПопробуйте повторить запрос."
            )
        finally:
            self._last_msg_text.pop(job.status_message_id, None)
            if is_admin_bypass:
                async with self._dispatch_lock:
                    self.active_admin_count = max(0, self.active_admin_count - 1)
            else:
                async with self._dispatch_lock:
                    self.active_regular_users.discard(job.user_id)
                    self.active_regular_count = max(0, self.active_regular_count - 1)
                await self._dispatch_next()

    async def _update_status(self, job: GenerationJob, text: str):
        """Safely edit status message in Telegram, skipping identical text."""
        if self._last_msg_text.get(job.status_message_id) == text:
            return
        try:
            await asyncio.wait_for(
                self.bot.edit_message_text(
                    chat_id=job.chat_id,
                    message_id=job.status_message_id,
                    text=text,
                    parse_mode="HTML",
                    request_timeout=12.0,
                ),
                timeout=15.0,
            )
            self._last_msg_text[job.status_message_id] = text
        except Exception as e:
            logger.warning(f"Could not edit status message: {e}")

    def _format_progress_message(self, job: GenerationJob, pct: int, elapsed: int, stage: str) -> str:
        model_info = MODELS.get(job.model_key, MODELS[DEFAULT_MODEL])
        model_name = html.escape(str(model_info["name"]))
        backend = model_info["backend"]
        dur_label = "Авто" if job.duration == -1 else f"{job.duration} сек"
        bar = render_progress_bar(pct)
        safe_stage = html.escape(str(stage))
        ref_count = len(job.get_all_ref_images())
        cost = calculate_credit_cost(job.model_key, job.duration, job.resolution)
        user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""

        chips = []
        if backend in ("promptwise_image", "davinci_image", "qwen_image", "yesand_image", "seele_image", "begin_image", "nereo_image", "sevenart_image", "vigoo_image", "digen_image", "rolling_image", "neurona_image", "flyu_image"):
            head = f"{ce('nova', '🖼')} <b>{model_name}</b> · создаю изображение"
            res_part = f"{job.resolution} · " if job.resolution and model_info.get("resolutions") else ""
            chips.append(f"{res_part}{job.ratio}")
        elif backend == "seele_3d":
            head = f"{ce('cube', '🧊')} <b>{model_name}</b> · создаю 3D-модель"
        elif backend in ("promptwise_voice", "davinci_voice", "digen_voice", "flyu_voice"):
            head = f"{ce('voice', '🎙')} <b>{model_name}</b> · озвучиваю текст"
        elif backend in ("promptwise_audio", "davinci_music", "nereo_music", "sevenart_music", "flyu_music"):
            is_sfx = model_info.get("audio_type") == "sfx"
            head = f"{ce('mega', '🔊' if is_sfx else '🎵')} <b>{model_name}</b> · {'создаю звуковой эффект' if is_sfx else 'создаю трек'}"
            if job.duration and job.duration > 0:
                chips.append(f"{job.duration} сек")
            else:
                m_specs = job.music_specs or {}
                if m_specs.get("duration") == "120":
                    chips.append("2 мин")
                elif m_specs.get("duration") == "180":
                    chips.append("3 мин")
        elif backend in ("promptwise_motion", "davinci_motion"):
            head = f"{ce('rocket', '🕺')} <b>{model_name}</b> · переношу движение"
            chips.append(f"{job.resolution}")
        else:
            head = f"{ce('rocket', '🎬')} <b>{model_name}</b> · создаю видео"
            parts = [dur_label]
            if job.resolution and model_info.get("resolutions"):
                parts.append(job.resolution)
            if job.ratio and model_info.get("ratios"):
                parts.append(job.ratio)
            chips.append(" · ".join(parts))
            if backend == "minimax":
                chips.append(f"{ce('mega', '🔊')} музыка")
            elif model_info.get("has_audio"):
                chips.append(f"{ce('mega', '🔊')} звук" if job.generate_audio else f"{ce('ban', '🔇')} без звука")
        if ref_count > 0:
            chips.append(f"{ce('pin', '📎')} {ref_count}")
        if job.ref_video:
            chips.append(f"{ce('console', '🎞')} видео-реф")
        if cost > 0:
            chips.append(f"{ce('card', '💳')} ~{cost} кр.")
        chips_line = "   ".join(chips)

        spinner = loader_emoji(stage, elapsed)
        return (
            f"{head}\n"
            f"{user_line}\n"
            f"{_quote(job.prompt)}\n"
            f"{bar}\n"
            f"<i>{spinner} {safe_stage} · {elapsed} с</i>\n\n"
            f"{chips_line}"
        )

    def _get_client_for_backend(self, backend: str):
        if backend in ("flyu_video", "flyu_image", "flyu_music", "flyu_voice"):
            return self.flyu_client
        if backend in ("neurona_video", "neurona_image"):
            return self.neurona_client
        if backend in ("rolling_video", "rolling_image"):
            return self.rolling_client
        if backend in ("digen_video", "digen_image", "digen_voice"):
            return self.digen_client
        if backend in ("vigoo_video", "vigoo_image"):
            return self.vigoo_client
        if backend in ("sevenart_video", "sevenart_image", "sevenart_music"):
            return self.sevenart_client
        if backend in ("nereo_video", "nereo_image", "nereo_music"):
            return self.nereo_client
        if backend in ("begin_video", "begin_image"):
            return self.begin_client
        if backend == "alteredreality":
            return self.ar_client
        if backend == "rh_studio":
            return self.rh_studio_client
        if backend in ("seele_video", "seele_image", "seele_3d"):
            return self.seele_client
        if backend in ("yesand_video", "yesand_image"):
            return self.yesand_client
        if backend == "uvera":
            return self.uvera_client
        if backend == "trycena":
            return self.trycena_client
        if backend in ("ark_video", "ark_image", "ark_text"):
            return self.ark_client
        if backend in ("loremotion", "loremotion_image"):
            return self.loremotion_client
        if backend in ("gencpu", "gencpu_image"):
            return self.gencpu_client
        if backend in ("davinci", "davinci_image", "davinci_voice", "davinci_music", "davinci_motion"):
            return self.davinci_client
        if backend == "v2":
            return self.v2_client
        if backend == "grok":
            return self.grok_client
        if backend == "minimax":
            return self.minimax_client
        if backend == "qwen_image":
            return self.qwen_client
        return self.api_client or self.loremotion_client

    async def _process_job(self, job: GenerationJob):
        model_info = MODELS.get(job.model_key, MODELS[DEFAULT_MODEL])
        model_name = model_info["name"]
        dur_label = "Авто" if job.duration == -1 else f"{job.duration} сек"
        ref_count = len(job.get_all_ref_images())

        init_stage = (
            "👑 Без очереди · Отправка задачи на сервер..."
            if (job.is_admin and self.active_regular_count >= self.max_concurrent_jobs)
            else "Отправка задачи на сервер..."
        )
        await self._update_status(
            job,
            self._format_progress_message(job, pct=2, elapsed=0, stage=init_stage)
        )

        history_manager.log_task_start(
            task_id=job.job_id,
            source="telegram",
            user_id=str(job.user_id),
            username=str(job.user_id),
            model_key=job.model_key,
            model_name=model_name,
            category=model_info.get("category", "video"),
            prompt=job.prompt,
            duration=job.duration if job.duration > 0 else 5,
            resolution=job.resolution,
            ratio=job.ratio,
            has_audio=job.generate_audio,
        )

        media_url, error_raw, total_elapsed, backend = await self._execute_task(job, model_info)

        if not media_url:
            if model_info.get("category", "video") == "video":
                daily_limits.refund_video(job.user_id)
            history_manager.fail_task(job.job_id, error_raw, total_elapsed)
            error_friendly = translate_server_error(error_raw)
            await self._update_status(
                job,
                f"{ce('alert', '❌')} <b>Генерация не удалась ({model_name}):</b>\n{error_friendly}"
            )
            return

        client = self._get_client_for_backend(backend)
        direct_link = client.get_full_url(media_url)
        history_manager.complete_task(
            job.job_id,
            direct_link,
            model_info.get("category", "video"),
            total_elapsed,
        )

        # --- BRANCH 0: TEXT / LLM GENERATION ---
        if backend == "ark_text":
            reply_text = str(media_url or "").strip()
            if len(reply_text) > 3600:
                reply_text = reply_text[:3597] + "..."
            user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""
            msg_html = (
                f"{ce('idea', '💬')} <b>{html.escape(str(model_name))}</b>  ·  {ce('shot', '⚡')} {total_elapsed} с\n"
                f"{user_line}\n"
                f"{html.escape(reply_text)}"
            )
            await self._update_status(job, msg_html)
            return

        # --- BRANCH 0.5: 3D / WORLD GENERATION ---
        if backend == "seele_3d":
            payload_3d: Dict[str, Any] = {}
            try:
                parsed = json.loads(str(media_url or "{}"))
                if isinstance(parsed, dict):
                    payload_3d = parsed
            except Exception:
                if str(media_url or "").startswith("http"):
                    payload_3d = {"urls": [str(media_url)], "summary": ""}

            artifact_urls = [u for u in (payload_3d.get("urls") or []) if isinstance(u, str) and u.startswith("http")]
            summary_txt = str(payload_3d.get("summary") or "").strip()
            user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""
            ref_part = f"  ·  {ce('pin', '📎')} {ref_count}" if ref_count > 0 else ""
            base_caption = (
                f"{ce('cube', '🧊')} <b>3D-генерация готова</b>\n"
                f"{user_line}\n"
                f"{_quote(job.prompt)}\n"
                f"<b>{html.escape(str(model_name))}</b>{ref_part}  ·  {ce('shot', '⚡')} {total_elapsed} с"
            )
            if summary_txt:
                clean_sum = translate_server_error(summary_txt)[:500]
                base_caption += f"\n\n<i>{html.escape(clean_sum)}</i>"

            kb_3d = _result_keyboard(job.user_id, "3d")
            sent_any = False
            ts = int(asyncio.get_event_loop().time())

            await self._update_status(
                job,
                self._format_progress_message(
                    job,
                    pct=99,
                    elapsed=total_elapsed,
                    stage="Скачиваю 3D-файлы с сервера...",
                ),
            )

            for idx, art_url in enumerate(artifact_urls[:6]):
                try:
                    raw_bytes = await asyncio.wait_for(client.download_media(art_url), timeout=180.0)
                except Exception as dl_err:
                    logger.warning(f"3D artifact download failed ({idx+1}): {dl_err}")
                    continue
                if not raw_bytes:
                    continue

                url_path = art_url.split("?", 1)[0].lower()
                ext = ".glb"
                for cand in (".glb", ".gltf", ".obj", ".fbx", ".usdz", ".stl", ".ply", ".splat", ".spz", ".zip", ".png", ".jpg", ".jpeg", ".webp", ".mp4"):
                    if url_path.endswith(cand):
                        ext = cand
                        break
                tmp_path = VIDEOS_DIR / f"3d_{job.user_id}_{ts}_{idx+1}{ext}"
                tmp_path.write_bytes(raw_bytes)
                cap = base_caption if not sent_any else None
                markup = kb_3d if not sent_any else None
                try:
                    if ext in (".png", ".jpg", ".jpeg", ".webp"):
                        send_p = await asyncio.to_thread(_telegram_photo_ready, tmp_path)
                        await self.bot.send_photo(
                            chat_id=job.chat_id,
                            photo=FSInputFile(str(send_p), filename=f"3d_preview_{idx+1}{send_p.suffix}"),
                            caption=cap,
                            parse_mode="HTML",
                            reply_to_message_id=job.reply_to_message_id,
                            allow_sending_without_reply=True,
                            reply_markup=markup,
                        )
                        if send_p != tmp_path:
                            send_p.unlink(missing_ok=True)
                    elif ext == ".mp4":
                        await self.bot.send_video(
                            chat_id=job.chat_id,
                            video=FSInputFile(str(tmp_path), filename=f"3d_preview_{idx+1}.mp4"),
                            caption=cap,
                            parse_mode="HTML",
                            supports_streaming=True,
                            reply_to_message_id=job.reply_to_message_id,
                            allow_sending_without_reply=True,
                            reply_markup=markup,
                        )
                    else:
                        await self.bot.send_document(
                            chat_id=job.chat_id,
                            document=FSInputFile(str(tmp_path), filename=f"model_{job.user_id}_{idx+1}{ext}"),
                            caption=cap,
                            parse_mode="HTML",
                            reply_to_message_id=job.reply_to_message_id,
                            allow_sending_without_reply=True,
                            reply_markup=markup,
                        )
                    sent_any = True
                except Exception as send_err:
                    logger.warning(f"3D artifact send failed ({ext}): {send_err}")
                finally:
                    tmp_path.unlink(missing_ok=True)

            if sent_any:
                try:
                    await self.bot.delete_message(chat_id=job.chat_id, message_id=job.status_message_id)
                except Exception:
                    await self._update_status(
                        job,
                        f"{ce('party', '🎉')} <b>3D-генерация завершена!</b>\n<i>Файлы отправлены выше ☝️</i>",
                    )
            else:
                await self._update_status(
                    job,
                    base_caption + "\n\n<i>Файлы 3D-сцены не вернулись с сервера. Попробуйте уточнить промпт.</i>",
                )
            return

        # --- BRANCH 1: IMAGE GENERATION ---
        if backend in ("promptwise_image", "davinci_image", "qwen_image", "loremotion_image", "gencpu_image", "ark_image", "yesand_image", "seele_image", "begin_image", "nereo_image", "sevenart_image", "vigoo_image", "digen_image", "rolling_image", "neurona_image", "flyu_image"):
            ts = int(asyncio.get_event_loop().time())
            temp_file = VIDEOS_DIR / f"{job.model_key}_{job.user_id}_{ts}.png"
            raw_file = VIDEOS_DIR / f"raw_{job.model_key}_{job.user_id}_{ts}.png"

            await self._update_status(
                job,
                self._format_progress_message(
                    job,
                    pct=99,
                    elapsed=total_elapsed,
                    stage="Скачиваю изображение с сервера..."
                )
            )

            temp_file = None
            img_bytes = None
            for dl_attempt in range(1, 4):
                try:
                    logger.info(f"Downloading image from {direct_link} (attempt {dl_attempt})...")
                    img_bytes = await asyncio.wait_for(client.download_image(media_url), timeout=120.0)
                    if img_bytes:
                        break
                except Exception as dl_err:
                    logger.warning(f"Image download attempt {dl_attempt} failed: {dl_err}")
                    await asyncio.sleep(2)
            if img_bytes:
                raw_file.write_bytes(img_bytes)
                temp_file = raw_file
                try:
                    wm_out = VIDEOS_DIR / f"{job.model_key}_{job.user_id}_{ts}.png"
                    wm_ok = await apply_watermark_image(
                        raw_file,
                        wm_out,
                        username=job.user_name,
                        watermark_id=job.watermark_id or None,
                        user_id=job.user_id,
                        show_username=job.show_watermark_username,
                    )
                    if wm_ok and wm_out.exists() and wm_out.stat().st_size > 0:
                        raw_file.unlink(missing_ok=True)
                        temp_file = wm_out
                except Exception as wm_err:
                    logger.warning(f"Watermark skipped: {wm_err}")

            await self._update_status(
                job,
                self._format_progress_message(
                    job,
                    pct=100,
                    elapsed=total_elapsed,
                    stage="Отправляю изображение в Telegram..."
                )
            )

            user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""
            ref_part = f"  ·  {ce('pin', '📎')} {ref_count}" if ref_count > 0 else ""
            caption = (
                f"{ce('spark', '🖼')} <b>Изображение готово</b>\n"
                f"{user_line}\n"
                f"{_quote(job.prompt)}\n"
                f"<b>{html.escape(str(model_name))}</b>  ·  {job.resolution} · {job.ratio}{ref_part}  ·  {ce('shot', '⚡')} {total_elapsed} с"
            )

            if not (temp_file and temp_file.exists()):
                await self._update_status(
                    job,
                    f"{ce('alert', '❌')} <b>Изображение не получилось забрать с сервера.</b>\nПопробуйте ещё раз: баланс не списан, если генерация не прошла."
                )
                return

            grid_kb = _result_keyboard(
                job.user_id, "image",
                extra_rows=[[cbtn("Наложить толстую сетку", callback_data=f"grid_gen:{job.user_id}", icon_key="grid", fallback_emoji="🔲")]],
            )
            try:
                send_path = await asyncio.to_thread(_telegram_photo_ready, temp_file)
            except Exception as prep_err:
                logger.warning(f"Photo prep failed, sending as is: {prep_err}")
                send_path = temp_file

            sent_ok = False
            for attempt in range(1, 3):
                try:
                    await self.bot.send_photo(
                        chat_id=job.chat_id,
                        photo=FSInputFile(str(send_path), filename=f"image_{job.user_id}{send_path.suffix}"),
                        caption=caption,
                        parse_mode="HTML",
                        reply_to_message_id=job.reply_to_message_id,
                        allow_sending_without_reply=True,
                        reply_markup=grid_kb,
                    )
                    sent_ok = True
                    break
                except Exception as upload_err:
                    logger.warning(f"send_photo attempt {attempt} failed: {upload_err}")
                    await asyncio.sleep(2)
            if not sent_ok:
                # Telegram не принял как фото (слишком большой): шлём файлом без сжатия
                try:
                    await self.bot.send_document(
                        chat_id=job.chat_id,
                        document=FSInputFile(str(send_path), filename=f"image_{job.user_id}{send_path.suffix}"),
                        caption=caption,
                        parse_mode="HTML",
                        reply_to_message_id=job.reply_to_message_id,
                        allow_sending_without_reply=True,
                        reply_markup=grid_kb,
                    )
                    sent_ok = True
                except Exception as doc_err:
                    logger.error(f"send_document failed too: {doc_err}")

            for p in {temp_file, send_path, raw_file}:
                try:
                    if p and p.exists():
                        p.unlink()
                except Exception:
                    pass

            if not sent_ok:
                await self._update_status(
                    job,
                    f"{ce('alert', '❌')} <b>Не удалось отправить изображение.</b>\nПопробуйте ещё раз, можно взять меньшее разрешение."
                )
                return

            try:
                await self.bot.delete_message(chat_id=job.chat_id, message_id=job.status_message_id)
            except Exception:
                await self._update_status(
                    job,
                    f"{ce('party', '🎉')} <b>Генерация завершена!</b>\n<i>Изображение отправлено сообщением выше ☝️</i>"
                )
            return

        # --- BRANCH 2: AUDIO GENERATION (Voice TTS / Music / SFX) ---
        if backend in ("promptwise_voice", "promptwise_audio", "davinci_voice", "davinci_music", "nereo_music", "sevenart_music", "digen_voice", "flyu_music", "flyu_voice"):
            audio_type = model_info.get("audio_type") or ("music" if backend in ("davinci_music", "promptwise_audio", "nereo_music", "sevenart_music") else "tts")
            is_sfx = audio_type == "sfx"
            is_music = audio_type == "music"
            prefix = "sfx" if is_sfx else ("music" if is_music else "voice")
            provider_label = str(model_name)
            done_title = "Звуковой эффект готов" if is_sfx else ("Трек готов" if is_music else "Озвучка готова")
            done_icon = ce("mega", "🔊" if is_sfx else "🎵") if (is_music or is_sfx) else ce("voice", "🎙")

            ts = int(asyncio.get_event_loop().time())
            audio_file = VIDEOS_DIR / f"{prefix}_{job.user_id}_{ts}.mp3"

            await self._update_status(
                job,
                self._format_progress_message(
                    job,
                    pct=99,
                    elapsed=total_elapsed,
                    stage=f"Скачиваю аудиодорожку ({provider_label})..."
                )
            )

            try:
                audio_bytes = await client.download_audio(media_url)
                audio_file.write_bytes(audio_bytes)
            except Exception as dl_err:
                logger.error(f"Audio download failed: {dl_err}", exc_info=True)
                await self._update_status(
                    job,
                    f"{ce('alert', '❌')} <b>Ошибка загрузки аудиофайла с сервера ({html.escape(provider_label)}).</b>"
                )
                return

            await self._update_status(
                job,
                self._format_progress_message(
                    job,
                    pct=100,
                    elapsed=total_elapsed,
                    stage=f"Отправляю {'звук' if is_sfx else ('трек' if is_music else 'озвучку')} в Telegram..."
                )
            )

            user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""
            caption = (
                f"{done_icon} <b>{done_title}</b>\n"
                f"{user_line}\n"
                f"{_quote(job.prompt)}\n"
                f"<b>{html.escape(str(model_name))}</b>  ·  {ce('shot', '⚡')} {total_elapsed} с"
            )

            audio_input = FSInputFile(str(audio_file), filename=f"{prefix}_{job.user_id}.mp3")
            for attempt in range(1, 3):
                try:
                    await self.bot.send_audio(
                        chat_id=job.chat_id,
                        audio=audio_input,
                        caption=caption,
                        title=(job.prompt[:40] or provider_label),
                        performer=f"Poco AI • {provider_label}",
                        parse_mode="HTML",
                        reply_to_message_id=job.reply_to_message_id,
                        allow_sending_without_reply=True,
                    )
                    break
                except Exception as upload_err:
                    logger.warning(f"send_audio attempt {attempt} failed: {upload_err}")
                    await asyncio.sleep(2)

            try:
                audio_file.unlink(missing_ok=True)
            except Exception:
                pass

            try:
                await self.bot.delete_message(chat_id=job.chat_id, message_id=job.status_message_id)
            except Exception:
                pass
            return

        # --- BRANCH 3: VIDEO GENERATION ---
        ts = int(asyncio.get_event_loop().time())
        temp_file = VIDEOS_DIR / f"{job.model_key}_{job.user_id}_{ts}.mp4"

        await self._update_status(
            job,
            self._format_progress_message(
                job,
                pct=99,
                elapsed=total_elapsed,
                stage="Скачиваю видео с сервера..."
            )
        )

        try:
            logger.info(f"Downloading video from {direct_link}...")
            video_bytes = await client.download_video(media_url)
            if str(media_url).startswith("file://"):
                try:
                    Path(str(media_url)[7:]).unlink(missing_ok=True)
                except Exception:
                    pass
            raw_file = VIDEOS_DIR / f"raw_{job.model_key}_{job.user_id}_{ts}.mp4"
            raw_file.write_bytes(video_bytes)
            logger.info(f"Saved raw video to {raw_file} ({len(video_bytes)} bytes)")

            # Trim trailing ~3s watermark/outro splash on vigoo_video before applying our POCO AI watermark
            if backend == "vigoo_video":
                await self._update_status(
                    job,
                    self._format_progress_message(
                        job,
                        pct=99,
                        elapsed=total_elapsed,
                        stage="Вырезаю заставку в конце видео..."
                    )
                )
                trimmed_file = VIDEOS_DIR / f"trim_{job.model_key}_{job.user_id}_{ts}.mp4"
                try:
                    if await trim_video_outro(
                        raw_file,
                        trimmed_file,
                        requested_duration=int(job.duration or 0),
                        outro_seconds=3.15,
                    ):
                        raw_file.unlink(missing_ok=True)
                        raw_file = trimmed_file
                except Exception as trim_err:
                    logger.warning(f"Outro trim skipped: {trim_err}")
                    trimmed_file.unlink(missing_ok=True)

            # Strip source top-right TV badge on workspace-generated videos before applying our watermark
            if backend == "seele_video" and not job.ref_video and (model_info.get("workspace_only") or int(job.duration or 0) > 15):
                await self._update_status(
                    job,
                    self._format_progress_message(
                        job,
                        pct=99,
                        elapsed=total_elapsed,
                        stage="Очищаю исходную метку с видео..."
                    )
                )
                cleaned_file = VIDEOS_DIR / f"clean_{job.model_key}_{job.user_id}_{ts}.mp4"
                try:
                    if await remove_source_tv_watermark(raw_file, cleaned_file):
                        raw_file.unlink(missing_ok=True)
                        raw_file = cleaned_file
                except Exception as clean_err:
                    logger.warning(f"Source TV watermark cleanup skipped: {clean_err}")
                    cleaned_file.unlink(missing_ok=True)

            strip_gemini = bool(model_info.get("strip_gemini_watermark") or backend == "google_vids")
            if strip_gemini:
                await self._update_status(
                    job,
                    self._format_progress_message(
                        job,
                        pct=99,
                        elapsed=total_elapsed,
                        stage="Убираю знак Gemini и накладываю водянку..."
                    )
                )

            logger.info("Applying watermark and audio to video...")
            temp_audio_ref: Optional[Path] = None
            audio_for_mux = job.audio_bytes
            if not audio_for_mux and job.ref_video and not await _video_has_audio(raw_file):
                audio_for_mux = await extract_audio_from_video(job.ref_video)
            if audio_for_mux:
                use_ref_audio = not (job.ref_video and await _video_has_audio(raw_file))
                if use_ref_audio:
                    temp_audio_ref = VIDEOS_DIR / f"ref_audio_{job.user_id}_{ts}.mp3"
                    temp_audio_ref.write_bytes(audio_for_mux)

            try:
                wm_ok = await apply_watermark(
                    raw_file,
                    temp_file,
                    username=job.user_name,
                    audio_ref_path=temp_audio_ref,
                    target_duration=job.duration,
                    watermark_id=job.watermark_id or None,
                    user_id=job.user_id,
                    show_username=job.show_watermark_username,
                    strip_gemini_watermark=strip_gemini,
                )
            finally:
                if temp_audio_ref and temp_audio_ref.exists():
                    temp_audio_ref.unlink(missing_ok=True)

            if not wm_ok or not temp_file.exists() or temp_file.stat().st_size == 0:
                logger.warning("Watermarking failed or skipped, falling back to raw video.")
                temp_file = raw_file
            else:
                raw_file.unlink(missing_ok=True)
                logger.info(f"Watermarked video ready at {temp_file} ({temp_file.stat().st_size} bytes)")
        except Exception as dl_err:
            logger.error(f"Download failed: {dl_err}", exc_info=True)
            await self._update_status(
                job,
                f"{ce('alert', '❌')} <b>Ошибка загрузки видео</b>\n\n"
                "Не удалось получить видеофайл с сервера генерации. Пожалуйста, попробуйте повторить запрос позже.",
            )
            return

        await self._update_status(
            job,
            self._format_progress_message(
                job,
                pct=100,
                elapsed=total_elapsed,
                stage="Отправляю файл в Telegram..."
            )
        )

        try:
            await self.bot.send_chat_action(chat_id=job.chat_id, action="upload_video")
        except Exception:
            pass

        user_line = f"{ce('astro', '👤')} {job.user_name}\n" if job.user_name else ""
        ref_part = f"  ·  {ce('pin', '📎')} {ref_count}" if ref_count > 0 else ""
        caption = (
            f"{ce('party', '🎬')} <b>Видео готово</b>\n"
            f"{user_line}\n"
            f"{_quote(job.prompt)}\n"
            f"<b>{html.escape(str(model_name))}</b>  ·  {dur_label} · {job.resolution} · {job.ratio}{ref_part}  ·  {ce('shot', '⚡')} {total_elapsed} с"
        )

        video_input = FSInputFile(str(temp_file), filename=f"video_{job.user_id}.mp4")

        sent_successfully = False
        cover_path = await _make_cover(temp_file)
        for attempt in range(1, 3):
            try:
                logger.info(f"Sending video to Telegram (attempt {attempt})...")
                # First attempt: with poster frame and 🎉 effect (private chats). Fallback: plain send.
                extra: Dict[str, Any] = {}
                if attempt == 1:
                    if cover_path:
                        extra["cover"] = FSInputFile(str(cover_path))
                    if job.chat_id > 0:
                        extra["message_effect_id"] = RESULT_EFFECT_ID
                await asyncio.wait_for(
                    self.bot.send_video(
                        chat_id=job.chat_id,
                        video=video_input,
                        caption=caption,
                        parse_mode="HTML",
                        supports_streaming=True,
                        request_timeout=90.0,
                        reply_to_message_id=job.reply_to_message_id,
                        allow_sending_without_reply=True,
                        reply_markup=_result_keyboard(
                            job.user_id,
                            "video",
                            extra_rows=[[cbtn("Наложить сетку", callback_data=f"vgrid_gen:{job.user_id}", icon_key="grid", fallback_emoji="🔲")]],
                        ),
                        **extra,
                    ),
                    timeout=95.0
                )
                sent_successfully = True
                logger.info("Video successfully sent to user.")
                break
            except Exception as upload_err:
                logger.warning(f"send_video attempt {attempt} failed: {upload_err}")
                await asyncio.sleep(2)

        try:
            temp_file.unlink(missing_ok=True)
            if cover_path:
                cover_path.unlink(missing_ok=True)
        except Exception:
            pass

        if sent_successfully:
            try:
                await self.bot.delete_message(chat_id=job.chat_id, message_id=job.status_message_id)
            except Exception:
                pass
        else:
            logger.error("Could not upload video to Telegram after retries.")
            await self._update_status(
                job,
                f"{ce('warn', '⚠️')} <b>Видео сгенерировано</b>, но из-за временной сетевой ошибки Telegram не удалось передать файл в чат.\n\n"
                "Пожалуйста, повторите генерацию через несколько секунд."
            )

    async def _execute_task(self, job: GenerationJob, model_info: dict):
        """Submit and poll single task on the selected backend. Returns (media_url, error_raw, elapsed, actual_backend)."""
        backend = model_info["backend"]
        grok_retried_alt_channel = False
        grok_current_channel = model_info.get("channel", "auto")
        all_refs = job.get_all_ref_images()

        try:
            if backend == "flyu_video":
                submit_start = asyncio.get_event_loop().time()

                async def _fu_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _fu_v_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "9:16") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                aud_b = job.audio_bytes if model_info.get("audio_ref") else None

                task_id = await self.flyu_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_fu_v_status,
                )

            elif backend == "flyu_image":
                submit_start = asyncio.get_event_loop().time()

                async def _fu_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _fu_i_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "1:1") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                task_id = await self.flyu_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "1K"),
                    ref_images=prepared_refs,
                    status_cb=_fu_i_status,
                )

            elif backend == "flyu_voice":
                submit_start = asyncio.get_event_loop().time()

                async def _fu_a_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=10, elapsed=el, stage=stage_text),
                    )

                task_id = await self.flyu_client.create_voice_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    audio_bytes=job.audio_bytes,
                    status_cb=_fu_a_status,
                )

            elif backend == "flyu_music":
                submit_start = asyncio.get_event_loop().time()

                async def _fu_m_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=10, elapsed=el, stage=stage_text),
                    )

                is_inst = (job.music_lyrics_mode == "instrumental")
                task_id = await self.flyu_client.create_music_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration and job.duration > 0 else 60,
                    instrumental=is_inst,
                    lyrics=job.music_lyrics or "",
                    status_cb=_fu_m_status,
                )

            elif backend == "neurona_video":
                submit_start = asyncio.get_event_loop().time()

                async def _nr_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _nr_v_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "9:16") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                ref_vid = job.ref_video if model_info.get("video_ref") else None

                task_id = await self.neurona_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    ref_mode=job.ref_mode,
                    status_cb=_nr_v_status,
                )

            elif backend == "neurona_image":
                submit_start = asyncio.get_event_loop().time()

                async def _nr_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _nr_i_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "1:1") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                task_id = await self.neurona_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "1K"),
                    ref_images=prepared_refs,
                    status_cb=_nr_i_status,
                )

            elif backend == "rolling_video":
                submit_start = asyncio.get_event_loop().time()

                async def _rl_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _rl_v_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "9:16") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                aud_b = job.audio_bytes if model_info.get("audio_ref") else None

                task_id = await self.rolling_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_rl_v_status,
                )

            elif backend == "rolling_image":
                submit_start = asyncio.get_event_loop().time()

                async def _rl_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _rl_i_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "1:1") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                task_id = await self.rolling_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "2K"),
                    ref_images=prepared_refs,
                    status_cb=_rl_i_status,
                )

            elif backend == "digen_video":
                submit_start = asyncio.get_event_loop().time()

                async def _dg_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _dg_v_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "9:16") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                aud_b = job.audio_bytes if model_info.get("audio_ref") else None

                task_id = await self.digen_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_dg_v_status,
                )

            elif backend == "digen_image":
                submit_start = asyncio.get_event_loop().time()

                async def _dg_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _dg_i_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "1:1") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                task_id = await self.digen_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "2K"),
                    ref_images=prepared_refs,
                    status_cb=_dg_i_status,
                )

            elif backend == "digen_voice":
                submit_start = asyncio.get_event_loop().time()

                async def _dg_a_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=10, elapsed=el, stage=stage_text),
                    )

                task_id = await self.digen_client.create_voice_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    audio_bytes=job.audio_bytes,
                    status_cb=_dg_a_status,
                )

            elif backend == "vigoo_video":
                submit_start = asyncio.get_event_loop().time()

                async def _vg_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _vg_v_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "9:16") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                aud_b = job.audio_bytes if model_info.get("audio_ref") else None

                task_id = await self.vigoo_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_vg_v_status,
                )

            elif backend == "vigoo_image":
                submit_start = asyncio.get_event_loop().time()

                async def _vg_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _vg_i_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "1:1") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                task_id = await self.vigoo_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "2K"),
                    ref_images=prepared_refs,
                    status_cb=_vg_i_status,
                )

            elif backend == "sevenart_video":
                submit_start = asyncio.get_event_loop().time()

                async def _sa_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _sa_v_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "9:16") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                aud_b = job.audio_bytes if model_info.get("audio_ref") else None

                task_id = await self.sevenart_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_sa_v_status,
                )

            elif backend == "sevenart_image":
                submit_start = asyncio.get_event_loop().time()

                async def _sa_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                valid_refs = [b for b in all_refs if b]
                if len(valid_refs) >= 3:
                    await _sa_i_status(f"Подготавливаю референсы ({len(valid_refs)})...")
                prepared_refs = (
                    list(
                        await asyncio.gather(
                            *(asyncio.to_thread(image_utils.prepare_user_image, b, job.ratio or "1:1") for b in valid_refs)
                        )
                    )
                    if valid_refs
                    else []
                )

                task_id = await self.sevenart_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "2K"),
                    ref_images=prepared_refs,
                    status_cb=_sa_i_status,
                )

            elif backend == "sevenart_music":
                submit_start = asyncio.get_event_loop().time()

                async def _sa_m_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                is_inst = str(job.music_lyrics_mode or "").lower() == "instrumental"
                task_id = await self.sevenart_client.create_music_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    instrumental=is_inst,
                    lyrics=job.music_lyrics or "",
                    status_cb=_sa_m_status,
                )

            elif backend == "nereo_video":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "9:16") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _nereo_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                if ref_vid:
                    await _nereo_v_status("Подготавливаю видео-референс...")
                    ref_vid = await asyncio.to_thread(_normalize_video_sync, ref_vid)

                aud_b = job.audio_bytes if model_info.get("audio_ref") else None
                if not aud_b and model_info.get("nereo_special") == "lipsync" and job.ref_video:
                    await _nereo_v_status("Извлекаю аудиодорожку из видео...")
                    aud_b = await extract_audio_from_video(job.ref_video)

                task_id = await self.nereo_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_nereo_v_status,
                )

            elif backend == "nereo_image":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "1:1") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _nereo_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                task_id = await self.nereo_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or str(model_info.get("default_ratio") or "1:1"),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "2K"),
                    ref_images=prepared_refs,
                    status_cb=_nereo_i_status,
                )

            elif backend == "nereo_music":
                submit_start = asyncio.get_event_loop().time()

                async def _nereo_m_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                is_inst = str(job.music_lyrics_mode or "").lower() == "instrumental"
                task_id = await self.nereo_client.create_music_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    instrumental=is_inst,
                    lyrics=job.music_lyrics or "",
                    status_cb=_nereo_m_status,
                )

            elif backend == "begin_video":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "9:16") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _begin_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                ref_vid = job.ref_video if model_info.get("video_ref") else None
                if ref_vid:
                    await _begin_v_status("Подготавливаю видео-референс...")
                    ref_vid = await asyncio.to_thread(_normalize_video_sync, ref_vid)

                aud_b = job.audio_bytes if model_info.get("audio_ref") else None
                if not aud_b and model_info.get("begin_omnihuman") and job.ref_video:
                    await _begin_v_status("Извлекаю аудиодорожку из видео...")
                    aud_b = await extract_audio_from_video(job.ref_video)

                task_id = await self.begin_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else int(model_info.get("default_duration") or 5),
                    resolution=job.resolution or str(model_info.get("default_resolution") or "720p"),
                    ratio=job.ratio or str(model_info.get("default_ratio") or "9:16"),
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=aud_b,
                    ref_mode=job.ref_mode,
                    status_cb=_begin_v_status,
                )

            elif backend == "begin_image":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "1:1") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _begin_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                task_id = await self.begin_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or "1:1",
                    resolution=job.resolution or str(model_info.get("default_resolution") or "2K"),
                    ref_images=prepared_refs,
                    status_cb=_begin_i_status,
                )

            elif backend == "alteredreality":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "9:16") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _ar_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                ref_vid = job.ref_video
                if ref_vid:
                    await _ar_status("Подготавливаю видео-референс...")
                    ref_vid = await asyncio.to_thread(_normalize_video_sync, ref_vid)

                task_id = await self.ar_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution or "720p",
                    ratio=job.ratio or "9:16",
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    status_cb=_ar_status,
                )

            elif backend == "rh_studio":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "9:16") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _rh_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                ref_vid = job.ref_video
                if ref_vid:
                    await _rh_status("Подготавливаю видео-референс...")
                    ref_vid = await asyncio.to_thread(_normalize_video_sync, ref_vid)

                task_id = await self.rh_studio_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 6,
                    ratio=job.ratio or "9:16",
                    ref_images=prepared_refs,
                    ref_video=ref_vid,
                    audio_bytes=job.audio_bytes if model_info.get("audio_ref") else None,
                    status_cb=_rh_status,
                )

            elif backend == "seele_video":
                s_refs = list(all_refs)
                if not s_refs and job.ref_video and not model_info.get("video_ref") and int(model_info.get("ref_limit") or 0) > 0:
                    v_frame = await extract_frame_from_video(job.ref_video)
                    if v_frame:
                        s_refs = [v_frame]
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "16:9") for b in s_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _seele_v_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                ref_video_url: Optional[str] = None
                norm_vid_bytes: Optional[bytes] = None
                if job.ref_video and model_info.get("video_ref"):
                    await _seele_v_status("Подготавливаю видео-референс...")
                    norm_vid_bytes = await asyncio.to_thread(_normalize_video_sync, job.ref_video)
                    if not (model_info.get("workspace_only") or int(job.duration or 5) > 15):
                        await _seele_v_status("Загружаю видео-референс на сервер...")
                        ref_video_url = await self.seele_client.upload_public_media(
                            norm_vid_bytes,
                            filename="ref.mp4",
                            content_type="video/mp4",
                            allow_data_url_fallback=False,
                        )

                task_id = await self.seele_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    ref_images=prepared_refs,
                    ref_video=norm_vid_bytes,
                    ref_video_url=ref_video_url,
                    ref_mode=job.ref_mode,
                    status_cb=_seele_v_status,
                )

            elif backend == "seele_image":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "1:1") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _seele_i_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=8, elapsed=el, stage=stage_text),
                    )

                task_id = await self.seele_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or "1:1",
                    resolution=job.resolution or "1K",
                    ref_images=prepared_refs,
                    status_cb=_seele_i_status,
                )

            elif backend == "seele_3d":
                prepared_refs = [
                    image_utils.prepare_user_image(b, "1:1") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _seele_3d_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=6, elapsed=el, stage=stage_text),
                    )

                task_id = await self.seele_client.create_3d_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ref_images=prepared_refs,
                    status_cb=_seele_3d_status,
                )

            elif backend == "yesand_video":
                ya_refs = list(all_refs)
                if not ya_refs and job.ref_video and not model_info.get("video_ref") and int(model_info.get("ref_limit") or 0) > 0:
                    v_frame = await extract_frame_from_video(job.ref_video)
                    if v_frame:
                        ya_refs = [v_frame]
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "9:16") for b in ya_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _yesand_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                task_id = await self.yesand_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=job.ref_video if model_info.get("video_ref") else None,
                    ref_audio=job.audio_bytes if model_info.get("audio_ref") else None,
                    ref_mode=job.ref_mode,
                    status_cb=_yesand_status,
                )

            elif backend == "yesand_image":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "1:1") for b in all_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _yesand_img_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=5, elapsed=el, stage=stage_text),
                    )

                task_id = await self.yesand_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or "1:1",
                    resolution=job.resolution or "1K",
                    ref_images=prepared_refs,
                    status_cb=_yesand_img_status,
                )

            elif backend == "uvera":
                uvera_refs = list(all_refs)
                if not uvera_refs and job.ref_video and not model_info.get("video_ref") and int(model_info.get("ref_limit") or 0) > 0:
                    v_frame = await extract_frame_from_video(job.ref_video)
                    if v_frame:
                        uvera_refs = [v_frame]
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "16:9") for b in uvera_refs if b
                ]
                submit_start = asyncio.get_event_loop().time()

                async def _uvera_status(stage_text: str) -> None:
                    el = max(0, int(asyncio.get_event_loop().time() - submit_start))
                    await self._update_status(
                        job,
                        self._format_progress_message(job, pct=4, elapsed=el, stage=stage_text),
                    )

                task_id = await self.uvera_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_video=job.ref_video if model_info.get("video_ref") else None,
                    status_cb=_uvera_status,
                )

            elif backend == "trycena":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                ]
                task_id = await self.trycena_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_mode=job.ref_mode,
                )

            elif backend == "ark_text":
                start_ts = asyncio.get_event_loop().time()
                prepared_refs = [
                    image_utils.prepare_user_image(b, "1:1") for b in all_refs if b
                ]
                reply_text = await self.ark_client.create_chat_completion(
                    model_info=model_info,
                    prompt=job.prompt,
                    ref_images=prepared_refs,
                )
                elapsed = max(1, int(asyncio.get_event_loop().time() - start_ts))
                return reply_text, "", elapsed, "ark_text"

            elif backend == "ark_image":
                start_ts = asyncio.get_event_loop().time()
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "1:1") for b in all_refs if b
                ]
                img_url = await self.ark_client.create_image_url(
                    model_info=model_info,
                    prompt=job.prompt,
                    ratio=job.ratio or "1:1",
                    ref_images=prepared_refs,
                )
                elapsed = max(1, int(asyncio.get_event_loop().time() - start_ts))
                return img_url, "", elapsed, "ark_image"

            elif backend == "ark_video":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                ]
                task_id = await self.ark_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_mode=job.ref_mode,
                )

            elif backend in ("loremotion", "loremotion_image"):
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or ("1:1" if backend == "loremotion_image" else "16:9"))
                    for b in all_refs if b
                ]
                task_id = await self.loremotion_client.create_render_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 5,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    ref_images=prepared_refs,
                    ref_mode=job.ref_mode,
                )

            elif backend in ("gencpu", "gencpu_image"):
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or ("1:1" if backend == "gencpu_image" else "16:9"))
                    for b in all_refs if b
                ]
                task_id = await self.gencpu_client.create_batch_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 8,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    ref_images=prepared_refs,
                )

            elif backend == "google_vids":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                ]
                start_ts = asyncio.get_event_loop().time()
                last_ui_ts = 0.0

                async def _gvids_progress(pct: int, stage: str):
                    nonlocal last_ui_ts
                    now = asyncio.get_event_loop().time()
                    if now - last_ui_ts < 2.0 and pct < 90:
                        return
                    last_ui_ts = now
                    await self._update_status(
                        job,
                        self._format_progress_message(
                            job,
                            pct=pct,
                            elapsed=int(now - start_ts),
                            stage=stage,
                        ),
                    )

                clip_path = await self.google_vids_client.generate_video(
                    prompt=job.prompt,
                    duration=job.duration if job.duration > 0 else 8,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_mode=job.ref_mode,
                    ref_video=job.ref_video,
                    on_progress=_gvids_progress,
                )
                total_elapsed = max(1, int(asyncio.get_event_loop().time() - start_ts))
                return f"file://{clip_path}", "", total_elapsed, "google_vids"

            elif backend == "promptwise":
                if not all_refs and job.ref_video and not model_info.get("video_ref"):
                    v_frame = await extract_frame_from_video(job.ref_video)
                    if v_frame:
                        all_refs = [v_frame]

                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                ]
                logger.info(
                    f"Submitting PromptWise video task ({model_info['api_id']}) with {len(prepared_refs)} ref(s) for user {job.user_id}"
                )
                task_id = await self.promptwise_client.create_video_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    duration=job.duration,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_mode=job.ref_mode,
                    ref_video=job.ref_video,
                    audio_bytes=job.audio_bytes,
                )

            elif backend == "promptwise_motion":
                imgs = [b for b in all_refs if b]
                if not imgs or not job.ref_video:
                    raise RuntimeError("Для Motion Control нужны фото персонажа и видео с движением")
                task_id = await self.promptwise_client.create_motion_control_task(
                    image_bytes=imgs[0],
                    video_bytes=job.ref_video,
                    prompt=job.prompt,
                    resolution=job.resolution,
                    character_orientation=job.motion_orient,
                    model_id=model_info.get("api_id", "kling-3.0-motion-control"),
                )
                logger.info(f"[promptwise/motion] user={job.user_id} orient={job.motion_orient} res={job.resolution}")

            elif backend == "promptwise_image":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio or "1:1") for b in all_refs if b
                ]
                task_id = await self.promptwise_client.create_image_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    ref_images=prepared_refs,
                )

            elif backend in ("promptwise_voice", "promptwise_audio"):
                task_id = await self.promptwise_client.create_audio_task(
                    model_info=model_info,
                    prompt=job.prompt,
                    voice_id=job.voice_id or None,
                    duration_seconds=job.duration if job.duration and job.duration > 0 else None,
                )

            elif backend == "davinci":
                # Only extract a fallback start-frame photo for models WITHOUT native inputVideos
                # support; otherwise sending the video's first frame as @Image1 confuses video_edit.
                if not all_refs and job.ref_video and not model_info.get("video_ref"):
                    v_frame = await extract_frame_from_video(job.ref_video)
                    if v_frame:
                        all_refs = [v_frame]
                if not job.audio_bytes and job.ref_video:
                    v_audio = await extract_audio_from_video(job.ref_video)
                    if v_audio:
                        job.audio_bytes = v_audio

                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio) for b in all_refs if b
                ]
                logger.info(f"Submitting DaVinci video task with {len(prepared_refs)} reference image(s) for user {job.user_id}")
                task_id = await self.davinci_client.create_video_task(
                    model_id=model_info["api_id"],
                    prompt=job.prompt,
                    duration=job.duration,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    ref_images=prepared_refs,
                    ref_mode=job.ref_mode,
                    ref_video=job.ref_video,
                    audio_bytes=job.audio_bytes,
                )

            elif backend == "davinci_motion":
                imgs = [b for b in all_refs if b]
                if not imgs or not job.ref_video:
                    raise RuntimeError("Для Motion Control нужны фото персонажа и видео с движением")
                task_id = await self.davinci_client.create_motion_control_task(
                    image_bytes=imgs[0],
                    video_bytes=job.ref_video,
                    resolution=job.resolution,
                    model_id=model_info.get("api_id", "klingMotionControl3"),
                    character_orientation=job.motion_orient,
                )
                logger.info(f"[motion] user={job.user_id} orient={job.motion_orient} res={job.resolution}")

            elif backend == "davinci_image":
                prepared_refs = [
                    image_utils.prepare_user_image(b, job.ratio) for b in all_refs if b
                ]
                task_id = await self.davinci_client.create_image_task(
                    model_key=model_info["api_id"],
                    prompt=job.prompt,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    ref_images=prepared_refs,
                )

            elif backend == "davinci_voice":
                voice_kwargs = {"voice_id": job.voice_id} if job.voice_id else {}
                task_id = await self.davinci_client.create_voice_task(
                    prompt=job.prompt,
                    audio_bytes=job.audio_bytes if job.voice_mode == "changer" else None,
                    **voice_kwargs,
                )

            elif backend == "davinci_music":
                lmode = None if (job.music_lyrics_mode or "auto") == "auto" else job.music_lyrics_mode
                task_id = await self.davinci_client.create_music_task(
                    prompt=job.prompt,
                    model_key=model_info.get("api_id", "googleLyria3Pro"),
                    lyrics_type=lmode,
                    lyrics=job.music_lyrics or None,
                    spec_options=job.music_specs or None,
                )

            elif backend == "v2":
                img_bytes = (
                    image_utils.prepare_user_image(job.image_bytes, job.ratio)
                    if job.image_bytes
                    else None
                )
                task_id = await self.v2_client.create_task(
                    model_api_id=model_info["api_id"],
                    prompt=job.prompt,
                    duration=job.duration,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    image_bytes=img_bytes
                )
            elif backend == "grok":
                img_bytes = (
                    image_utils.prepare_user_image(job.image_bytes, job.ratio)
                    if job.image_bytes
                    else None
                )
                try:
                    task_id = await self.grok_client.create_task(
                        prompt=job.prompt,
                        duration=job.duration,
                        resolution=job.resolution,
                        ratio=job.ratio,
                        channel=grok_current_channel,
                        image_bytes=img_bytes
                    )
                except Exception as grok_sub_err:
                    logger.warning(f"Grok submit failed ({grok_sub_err}), falling back to Seedance 2.0 Fast...")
                    backend = "v2"
                    task_id = await self.v2_client.create_task(
                        model_api_id="doubao-seedance-2-0-fast-260128",
                        prompt=job.prompt,
                        duration=job.duration,
                        resolution=job.resolution,
                        ratio=job.ratio,
                        image_bytes=img_bytes
                    )
            elif backend == "minimax":
                style = model_info.get("style", "minimalist-hero")
                task_id = await self.minimax_client.create_task(
                    prompt=job.prompt,
                    duration=15,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    style=style,
                    image_bytes=job.image_bytes
                )
            elif backend == "qwen_image":
                task_id = await self.qwen_client.create_task(
                    prompt=job.prompt,
                    image_bytes=job.image_bytes
                )
            else:
                img_bytes = (
                    image_utils.prepare_user_image(job.image_bytes, job.ratio)
                    if job.image_bytes
                    else image_utils.generate_text_seed_image(job.ratio)
                )
                task_id = await self.api_client.create_task(
                    prompt=job.prompt,
                    duration=job.duration,
                    resolution=job.resolution,
                    ratio=job.ratio,
                    generate_audio=job.generate_audio,
                    image_bytes=img_bytes
                )
        except Exception as e:
            logger.error(f"Failed to submit task ({backend}): {e}")
            return None, str(e), 0, backend

        logger.info(f"Task created with ID {task_id} on {backend} ({model_info['name']}) for user {job.user_id}")

        media_url = None
        error_raw = None
        start_time = asyncio.get_event_loop().time()
        consecutive_poll_errors = 0
        poll_count = 0
        pw_retried_same = False
        pw_retried_fallback = False
        uvera_retried_same = False
        uvera_tried_keys = {job.model_key}

        client = self._get_client_for_backend(backend)
        poll_sleep = (
            3
            if backend in (
                "promptwise_image", "promptwise_voice", "promptwise_audio",
                "grok", "minimax", "qwen_image", "davinci_image", "davinci_voice", "davinci_music",
                "yesand_image", "seele_image", "begin_image", "nereo_image", "nereo_music",
                "sevenart_image", "sevenart_music", "vigoo_image", "digen_image", "digen_voice", "rolling_image", "neurona_image", "flyu_image", "flyu_music", "flyu_voice",
            )
            else 5
        )

        while True:
            await asyncio.sleep(0.1 if (poll_count == 0 and backend == "seele_image") else poll_sleep)
            poll_count += 1
            elapsed = int(asyncio.get_event_loop().time() - start_time)

            try:
                task_info = await asyncio.wait_for(client.get_task(task_id), timeout=25.0)
                consecutive_poll_errors = 0
            except Exception as poll_exc:
                consecutive_poll_errors += 1
                logger.warning(f"Polling warning for {task_id} ({consecutive_poll_errors}/20): {poll_exc}")
                if consecutive_poll_errors >= 20:
                    error_raw = f"Потеряно соединение с сервером: {poll_exc}"
                    break
                continue

            status = str(task_info.get("status") or "").strip().lower()
            srv_progress = task_info.get("progress")
            logger.info(f"Task {task_id} status: {status} ({elapsed}s)")

            if status in ("succeeded", "completed", "done"):
                if backend in ("promptwise_image", "qwen_image", "davinci_image", "loremotion_image", "gencpu_image", "ark_image", "yesand_image", "seele_image", "begin_image", "nereo_image", "sevenart_image", "vigoo_image", "digen_image", "rolling_image", "neurona_image", "flyu_image"):
                    media_url = (
                        task_info.get("imageUrl")
                        or task_info.get("image_url")
                        or task_info.get("videoUrl")
                        or task_info.get("video_url")
                    )
                elif backend == "seele_3d":
                    media_url = json.dumps(
                        {
                            "urls": task_info.get("artifact_urls") or ([task_info["url"]] if task_info.get("url") else []),
                            "summary": task_info.get("summary") or "",
                        },
                        ensure_ascii=False,
                    )
                elif backend in ("promptwise_voice", "promptwise_audio", "davinci_voice", "davinci_music", "nereo_music", "sevenart_music", "digen_voice", "flyu_music", "flyu_voice"):
                    media_url = (
                        task_info.get("audioUrl")
                        or task_info.get("audio_url")
                        or task_info.get("videoUrl")
                        or task_info.get("video_url")
                    )
                else:
                    media_url = task_info.get("videoUrl") or task_info.get("video_url")
                break
            elif status in ("failed", "error", "cancelled"):
                err_str = str(task_info.get("error", "Неизвестная ошибка"))
                logger.warning(f"Task {task_id} failed on {backend} ({model_info['name']}): {err_str}")
                err_low = err_str.lower()
                if backend == "uvera" and any(
                    k in err_low
                    for k in (
                        "authenticationerror",
                        "api key status is not active",
                        "service error",
                        "服务错误",
                        "渠道暂不可用",
                        "content.type",
                        "invalid value: `video`",
                        "temporarily unavailable",
                        "service unavailable",
                        "502",
                        "503",
                        "504",
                    )
                ):
                    # Skip retrying the same model if video_ref is attached on a non-working model (go straight to MiniMax)
                    can_retry_same = (not job.ref_video) or (job.model_key in VIDEO_REF_MODEL_KEYS)
                    if can_retry_same and not uvera_retried_same:
                        uvera_retried_same = True
                        logger.warning(
                            f"Uvera upstream error on {model_info['name']} ({err_str[:120]}), retrying {model_info['name']} once..."
                        )
                        try:
                            await self._update_status(
                                job,
                                self._format_progress_message(
                                    job,
                                    pct=15,
                                    elapsed=elapsed,
                                    stage=f"Повторный запуск {model_info['name']} на другом слоте сервера...",
                                ),
                            )
                            prepared_refs = [
                                image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                            ]
                            task_id = await self.uvera_client.create_video_task(
                                model_info=model_info,
                                prompt=job.prompt,
                                duration=job.duration if job.duration > 0 else 5,
                                resolution=job.resolution,
                                ratio=job.ratio,
                                generate_audio=job.generate_audio,
                                ref_images=prepared_refs,
                                ref_video=job.ref_video if model_info.get("video_ref") else None,
                            )
                            continue
                        except Exception as retry_err:
                            logger.warning(f"Uvera same-model retry on {job.model_key} failed: {retry_err}")

                    if job.ref_video:
                        candidates = list(VIDEO_REF_MODEL_KEYS)
                    else:
                        candidates = ["seedance_2_0_fast", "kling_4_0", "minimax_h3"]
                    fb_key = next((k for k in candidates if k in MODELS and k not in uvera_tried_keys), None)
                    if fb_key:
                        uvera_tried_keys.add(fb_key)
                        fb_info = MODELS[fb_key]
                        logger.warning(
                            f"Uvera upstream error on {model_info['name']} ({err_str[:120]}), "
                            f"falling back to {fb_info['name']}..."
                        )
                        try:
                            await self._update_status(
                                job,
                                self._format_progress_message(
                                    job,
                                    pct=15,
                                    elapsed=elapsed,
                                    stage=f"Сервер {model_info['name']} недоступен, переключаю на {fb_info['name']}...",
                                ),
                            )
                            prepared_refs = [
                                image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                            ]
                            task_id = await self.uvera_client.create_video_task(
                                model_info=fb_info,
                                prompt=job.prompt,
                                duration=job.duration if job.duration > 0 else 5,
                                resolution=job.resolution,
                                ratio=job.ratio,
                                generate_audio=job.generate_audio,
                                ref_images=prepared_refs,
                                ref_video=job.ref_video if fb_info.get("video_ref") else None,
                            )
                            model_info = fb_info
                            job.model_key = fb_key
                            continue
                        except Exception as fb_err:
                            logger.warning(f"Uvera fallback to {fb_key} failed: {fb_err}")

                if backend == "promptwise" and any(
                    k in err_str.lower()
                    for k in ("temporarily unavailable", "service unavailable", "overloaded", "502", "503", "504", "timed out")
                ):
                    prepared_refs = [
                        image_utils.prepare_user_image(b, job.ratio or "16:9") for b in all_refs if b
                    ]
                    if not pw_retried_same:
                        pw_retried_same = True
                        logger.warning(f"Transient error on {model_info['api_id']} ({err_str}), retrying once...")
                        await asyncio.sleep(2)
                        try:
                            task_id = await self.promptwise_client.create_video_task(
                                model_info=model_info,
                                prompt=job.prompt,
                                duration=job.duration,
                                resolution=job.resolution,
                                ratio=job.ratio,
                                generate_audio=job.generate_audio,
                                ref_images=prepared_refs,
                                ref_mode=job.ref_mode,
                                ref_video=job.ref_video,
                                audio_bytes=job.audio_bytes,
                            )
                            continue
                        except Exception as retry_err:
                            logger.warning(f"Same-model retry failed: {retry_err}")

                    if not pw_retried_fallback:
                        pw_retried_fallback = True
                        fb_map = {
                            "seedance_2_5_flash": "seedance_2_5",
                            "seedance_2_5": "seedance_2_5_flash" if job.duration > 15 else "seedance_2_0_fast",
                            "seedance_2_0_pro": "seedance_2_0_fast",
                            "kling_4_0": "kling_3_0_pro",
                            "veo_3_1": "veo_3_1_fast",
                        }
                        fb_key = fb_map.get(job.model_key)
                        if fb_key and fb_key in MODELS:
                            fb_info = MODELS[fb_key]
                            logger.warning(f"Falling back from {job.model_key} to {fb_key} after transient error...")
                            try:
                                task_id = await self.promptwise_client.create_video_task(
                                    model_info=fb_info,
                                    prompt=job.prompt,
                                    duration=job.duration,
                                    resolution=job.resolution,
                                    ratio=job.ratio,
                                    generate_audio=job.generate_audio,
                                    ref_images=prepared_refs,
                                    ref_mode=job.ref_mode,
                                    ref_video=job.ref_video,
                                    audio_bytes=job.audio_bytes,
                                )
                                model_info = fb_info
                                continue
                            except Exception as fb_err:
                                logger.warning(f"Fallback to {fb_key} failed: {fb_err}")

                if backend == "grok" and any(k in err_str for k in ("额度", "配额", "账号池", "Лимит запросов", "недоступен")):
                    img_bytes = image_utils.prepare_user_image(job.image_bytes, job.ratio) if job.image_bytes else None
                    if not grok_retried_alt_channel:
                        grok_retried_alt_channel = True
                        alt_ch = "console" if grok_current_channel in ("auto", "web") else "web"
                        try:
                            task_id = await self.grok_client.create_task(
                                prompt=job.prompt,
                                duration=job.duration,
                                resolution=job.resolution,
                                ratio=job.ratio,
                                channel=alt_ch,
                                image_bytes=img_bytes
                            )
                            grok_current_channel = alt_ch
                            continue
                        except Exception as alt_err:
                            logger.warning(f"Grok alt channel '{alt_ch}' failed: {alt_err}")

                    try:
                        backend = "v2"
                        client = self.v2_client
                        poll_sleep = 5
                        task_id = await self.v2_client.create_task(
                            model_api_id="doubao-seedance-2-0-fast-260128",
                            prompt=job.prompt,
                            duration=job.duration,
                            resolution=job.resolution,
                            ratio=job.ratio,
                            image_bytes=img_bytes
                        )
                        continue
                    except Exception as fb_v2_err:
                        logger.error(f"Fallback to Seedance 2.0 Fast failed: {fb_v2_err}")

                error_raw = err_str
                break

            if poll_count == 1 or poll_count % 2 == 0:
                if backend in ("promptwise_image", "qwen_image", "davinci_image", "yesand_image", "seele_image", "begin_image", "nereo_image", "sevenart_image", "vigoo_image", "digen_image", "rolling_image", "neurona_image", "flyu_image"):
                    pct = min(95, max(15, elapsed * 4))
                    stage = task_info.get("stage", f"Генерация изображения ({model_info['name']})...")
                elif backend == "seele_3d":
                    pct = min(95, max(12, int(srv_progress) if isinstance(srv_progress, (int, float)) and srv_progress > 1 else elapsed * 2))
                    stage = task_info.get("stage", f"Генерация 3D-сцены ({model_info['name']})...")
                elif backend in ("promptwise_voice", "davinci_voice", "digen_voice", "flyu_voice"):
                    pct = min(95, max(25, elapsed * 10))
                    stage = task_info.get("stage", f"Синтез речи ({model_info['name']})...")
                elif backend in ("promptwise_audio", "davinci_music", "nereo_music", "sevenart_music", "flyu_music"):
                    pct = min(95, max(20, elapsed * 4))
                    is_sfx = model_info.get("audio_type") == "sfx"
                    stage = task_info.get("stage", f"{'Генерация звукового эффекта' if is_sfx else 'Генерация музыки'} ({model_info['name']})...")
                else:
                    pct = estimate_progress(elapsed, job.duration, status, srv_progress)
                    if status == "queued" and elapsed <= 18:
                        stage = "Запуск на сервере..."
                    elif pct < 35:
                        stage = "Анализ сцены и генерация начальных кадров..."
                    elif pct < 75:
                        stage = "Рендеринг движений и деталей..."
                    else:
                        stage = "Финальная сборка и постобработка видео..."

                await self._update_status(
                    job,
                    self._format_progress_message(job, pct=pct, elapsed=elapsed, stage=stage)
                )

            if elapsed > 3600:
                error_raw = "Превышено максимальное время генерации (60 минут)"
                break

        return media_url, error_raw, int(asyncio.get_event_loop().time() - start_time), backend

    async def deliver_latest_from_davinci(
        self,
        chat_id: int,
        user_id: int,
        user_name: str,
        reply_to_message_id: int,
        count: int = 1,
    ) -> int:
        """Download, watermark, and send the latest completed DaVinci video/image items to Telegram."""
        items = await self.davinci_client.get_latest_completed(count=max(1, min(5, count)))
        sent = 0
        for idx, it in enumerate(items):
            media_url = it["url"]
            media_type = it["mediaType"]
            model_name = it["model_name"]
            prompt = it["prompt"]
            dur = it["duration"]
            res = it["resolution"]
            dim = it["dimension"]
            ts = int(asyncio.get_event_loop().time()) + idx

            if media_type == "IMAGE":
                raw_file = VIDEOS_DIR / f"raw_last_{user_id}_{ts}.png"
                out_file = VIDEOS_DIR / f"last_{user_id}_{ts}.png"
                img_bytes = await self.davinci_client.download_image(media_url)
                raw_file.write_bytes(img_bytes)
                wm_ok = await apply_watermark_image(raw_file, out_file, user_id=user_id)
                if not wm_ok or not out_file.exists() or out_file.stat().st_size == 0:
                    out_file = raw_file
                else:
                    raw_file.unlink(missing_ok=True)

                caption = (
                    f"{ce('wand', '🖼')} <b>Изображение готово</b>\n\n"
                    f"{_quote(prompt)}\n"
                    f"<b>{html.escape(str(model_name))}</b>  ·  {res} · {dim}"
                )
                await self.bot.send_photo(
                    chat_id=chat_id,
                    photo=FSInputFile(str(out_file), filename=f"image_{user_id}.png"),
                    caption=caption,
                    parse_mode="HTML",
                    reply_to_message_id=reply_to_message_id,
                    allow_sending_without_reply=True,
                )
                out_file.unlink(missing_ok=True)
                sent += 1
            else:
                raw_file = VIDEOS_DIR / f"raw_last_{user_id}_{ts}.mp4"
                out_file = VIDEOS_DIR / f"last_{user_id}_{ts}.mp4"
                vid_bytes = await self.davinci_client.download_video(media_url)
                raw_file.write_bytes(vid_bytes)
                wm_ok = await apply_watermark(raw_file, out_file, user_id=user_id)
                if not wm_ok or not out_file.exists() or out_file.stat().st_size == 0:
                    out_file = raw_file
                else:
                    raw_file.unlink(missing_ok=True)

                caption = (
                    f"{ce('rocket', '🎬')} <b>Видео готово</b>\n\n"
                    f"{_quote(prompt)}\n"
                    f"<b>{html.escape(str(model_name))}</b>  ·  {dur} сек · {res} · {dim}"
                )
                await self.bot.send_video(
                    chat_id=chat_id,
                    video=FSInputFile(str(out_file), filename=f"video_{user_id}.mp4"),
                    caption=caption,
                    parse_mode="HTML",
                    supports_streaming=True,
                    request_timeout=90.0,
                    reply_to_message_id=reply_to_message_id,
                    allow_sending_without_reply=True,
                )
                out_file.unlink(missing_ok=True)
                sent += 1
        return sent
