import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = (os.getenv("BOT_TOKEN") or "").strip()

# Google Vids Chrome Profile Automation
GOOGLE_VIDS_URL = os.getenv("GOOGLE_VIDS_URL", "https://docs.google.com/videos/u/0/").strip()
GOOGLE_VIDS_PROFILES = os.getenv("GOOGLE_VIDS_PROFILES", "").strip()
GOOGLE_VIDS_HEADLESS = os.getenv("GOOGLE_VIDS_HEADLESS", "0").strip().lower() in ("1", "true", "yes")
GOOGLE_VIDS_TIMEOUT_SEC = int(os.getenv("GOOGLE_VIDS_TIMEOUT_SEC", "420"))
GOOGLE_VIDS_CHROME_PATH = os.getenv("GOOGLE_VIDS_CHROME_PATH", "").strip()
GOOGLE_VIDS_FOR_OMNI = os.getenv("GOOGLE_VIDS_FOR_OMNI", "0").strip().lower() in ("1", "true", "yes")

# Legacy DaVinci env vars (kept only for backwards-compatible imports)
DAVINCI_API_BASE_URL = os.getenv("DAVINCI_API_BASE_URL", "https://api-dev.davinci.ai").rstrip("/")
DAVINCI_ORIGIN = os.getenv("DAVINCI_ORIGIN", "https://web-landing-444069746542.europe-west3.run.app").rstrip("/")
DAVINCI_STORAGE_BUCKET = os.getenv("DAVINCI_STORAGE_BUCKET", "davinci-web-dev.appspot.com")
DAVINCI_FIREBASE_API_KEY = os.getenv("DAVINCI_FIREBASE_API_KEY", "AIzaSyC8aJxeof2CTgI5vpgbno58TtEfH4GiTnA")
DAVINCI_DEFAULT_UID = os.getenv("DAVINCI_DEFAULT_UID", "lF0zVRP0ENh76gHK9r6BQhq0R6g1")
DAVINCI_TOKEN = (os.getenv("DAVINCI_TOKEN") or "").strip()
DAVINCI_REFRESH_TOKEN = (os.getenv("DAVINCI_REFRESH_TOKEN") or "").strip()

# Administration & Access Control
ADMIN_PASSWORD = (os.getenv("ADMIN_PASSWORD") or "").strip()
ADMIN_TELEGRAM_USERNAMES = [
    u.strip().lstrip("@").lower()
    for u in os.getenv("ADMIN_TELEGRAM_USERNAMES", "GermanUstinf,germanustinf,german792,german_ustinf").split(",")
    if u.strip()
]
KEY_SIGNING_SECRET = (os.getenv("KEY_SIGNING_SECRET") or ADMIN_PASSWORD).strip()
ADMIN_TELEGRAM_IDS = [int(x.strip()) for x in os.getenv("ADMIN_TELEGRAM_IDS", "").split(",") if x.strip().isdigit()]
CREATOR_TG_USERNAME = "@GermanUstinf"
CREATOR_TG_URL = "https://t.me/GermanUstinf"
COMMUNITY_TG_URL = "https://t.me/+GnpMk7j_aQ8wOTA6"

# Legacy Fallback Env Vars (kept for backwards-compatible imports)
PROMPTWISE_BASE_URL = os.getenv("PROMPTWISE_BASE_URL", "https://staging.promptwise.com").rstrip("/")
PROMPTWISE_COOKIE = (os.getenv("PROMPTWISE_COOKIE") or "").strip()
API_BASE_URL = os.getenv("API_BASE_URL", "https://111.229.36.38").rstrip("/")
API_EMAIL = os.getenv("API_EMAIL", "pocofon_bot_service@local.net")
API_PASSWORD = os.getenv("API_PASSWORD", "")
API_V2_BASE_URL = os.getenv("API_V2_BASE_URL", "http://39.109.117.93:8092").rstrip("/")
API_GROK_BASE_URL = os.getenv("API_GROK_BASE_URL", "http://49.233.205.130:8006").rstrip("/")
API_MINIMAX_BASE_URL = os.getenv("API_MINIMAX_BASE_URL", "http://120.55.55.62/ecommerce-poster-trio").rstrip("/")

# =====================================================================
# MODELS — 15 LIVE WORKING MODELS (5 VIDEO + 7 IMAGE + 3 MUSIC)
# =====================================================================
MODELS = {
    # ===================== VIDEO MODELS (5) =====================
    "flyu_seedance_2_5": {
        "name": "Seedance 2.5 (30с·Фото+Видео+Аудио)",
        "short": "🚀 Seedance 2.5 (30с·Мульти-реф)",
        "category": "video",
        "backend": "flyu_video",
        "api_id": "seedance2.5",
        "omit_i2v_ratio": True,
        "has_audio": True,
        "multi_ref": True,
        "support_flf": True,
        "ref_limit": 30,
        "video_ref": True,
        "video_ref_working": True,
        "max_ref_video_sec": 30,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5: 4–30с в 1080p со звуком, 1–2 кадра, до 30 фото-, 10 видео- и 10 аудио-референсов",
    },
    "flyu_seedance_2_0": {
        "name": "Seedance 2.0 (4K·15с·Мульти-реф)",
        "short": "💎 Seedance 2.0 (4K·15с)",
        "category": "video",
        "backend": "flyu_video",
        "api_id": "seedance2.0",
        "has_audio": True,
        "multi_ref": True,
        "support_flf": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "max_ref_video_sec": 15,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p", "4K"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0: 4–15с до 4K со звуком, 1–2 кадра, до 9 фото-, 3 видео- и 3 аудио-референсов",
    },
    "neurona_seedance_2_5_edit": {
        "name": "Seedance 2.5 Edit (Видео-реф)",
        "short": "🎬 Seedance 2.5 Edit (V2V)",
        "category": "video",
        "backend": "neurona_video",
        "api_id": "seedance-2.5-edit",
        "neurona_endpoint": "/generation/seedance",
        "neurona_task": "editing",
        "has_audio": True,
        "multi_ref": True,
        "support_flf": False,
        "ref_limit": 10,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5],
        "duration_min": 5,
        "duration_max": 5,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p", "4K"],
        "default_resolution": "720p",
        "ratios": ["Auto"],
        "default_ratio": "Auto",
        "desc": "Seedance 2.5 Edit: редактирование исходного видео с сохранением длительности + до 10 фото",
    },
    "neurona_seedance_2_5_extend": {
        "name": "Seedance 2.5 Extend (Продление)",
        "short": "⏩ Seedance 2.5 Extend",
        "category": "video",
        "backend": "neurona_video",
        "api_id": "seedance-2.5-extend",
        "neurona_endpoint": "/generation/seedance",
        "neurona_task": "extension",
        "has_audio": True,
        "multi_ref": True,
        "support_flf": False,
        "ref_limit": 10,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p", "4K"],
        "default_resolution": "720p",
        "ratios": ["Auto"],
        "default_ratio": "Auto",
        "desc": "Seedance 2.5 Extend: продление загруженного видео на 4–30с до 4K",
    },
    "neurona_kling_v4": {
        "name": "Kling v4 (4K·30с·Видео-реф)",
        "short": "🔥 Kling v4 (4K·Видео-реф)",
        "category": "video",
        "backend": "neurona_video",
        "api_id": "kling-v4",
        "neurona_endpoint": "/generation/kling-fal",
        "has_audio": True,
        "multi_ref": True,
        "support_flf": False,
        "ref_limit": 10,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(3, 31)),
        "duration_min": 3,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["720p", "1080p", "4K"],
        "default_resolution": "1080p",
        "ratios": ["Auto", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
        "default_ratio": "Auto",
        "desc": "Kling v4 V2V Edit: редактирование видео 3–30с в 720p/1080p/4K + до 10 фото-референсов",
    },

    # ===================== IMAGE MODELS (7) =====================
    "rolling_img_seedream_5_lite": {
        "name": "Seedream 5.0 Lite (4K·14 реф)",
        "short": "👑 Seedream 5.0 Lite (4K)",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "bytedance/seedream-5.0-lite",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "Auto"],
        "default_ratio": "1:1",
        "desc": "Seedream 5.0 Lite: до 4K разрешения и до 14 фото-референсов",
    },
    "rolling_img_seedream_5_flash": {
        "name": "Seedream 5.0 Flash (2K·10 реф)",
        "short": "⚡ Seedream 5.0 Flash (2K)",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "bytedance/seedream-5.0-flash",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "Auto"],
        "default_ratio": "1:1",
        "desc": "Seedream 5.0 Flash: быстрая генерация и редактирование до 2K и до 10 фото",
    },
    "rolling_img_seedream_5_5": {
        "name": "Seedream 5.5 (2K·10 реф)",
        "short": "💎 Seedream 5.5 (2K)",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "bytedance/seedream-5.5",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "Auto"],
        "default_ratio": "1:1",
        "desc": "Seedream 5.5: новое поколение фотореализма до 2K и до 10 фото-референсов",
    },
    "rolling_img_nano_banana_3": {
        "name": "Nano Banana 3 (4K·14 реф)",
        "short": "🍌 Nano Banana 3 (4K)",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "google/gemini-nano-banana-3",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "Nano Banana 3: флагман до 4K, идеальный текст и до 14 фото-референсов",
    },
    "rolling_img_gemini_3_pro": {
        "name": "Gemini 3 Pro Image (4K·14 реф)",
        "short": "🌟 Gemini 3 Pro Image (4K)",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "google/gemini-3-pro-image",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "Gemini 3 Pro Image: студийная точность до 4K и до 14 фото-референсов",
    },
    "rolling_img_gpt_2_6_flare": {
        "name": "GPT Image 2.6 Flare (10 реф)",
        "short": "🤖 GPT Image 2.6 Flare",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "openai/gpt-image-2.6-flare-rev",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "Auto"],
        "default_ratio": "1:1",
        "desc": "GPT Image 2.6 Flare: яркий стиль, точный промпт и до 10 фото-референсов",
    },
    "rolling_img_gpt_2_6_sunburst": {
        "name": "GPT Image 2.6 Sunburst (10 реф)",
        "short": "☀️ GPT Image 2.6 Sunburst",
        "category": "image",
        "backend": "rolling_image",
        "api_id": "openai/gpt-image-2.6-sunburst-rev",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "Auto"],
        "default_ratio": "1:1",
        "desc": "GPT Image 2.6 Sunburst: фотореализм, дизайн и до 10 фото-референсов",
    },

    # ===================== MUSIC MODELS (3) =====================
    "flyu_suno_v6": {
        "name": "Suno v6 (Музыка)",
        "short": "🎵 Suno v6",
        "category": "music",
        "backend": "flyu_music",
        "api_id": "suno v6",
        "audio_type": "music",
        "durations": [30, 60, 120, 180],
        "default_duration": 60,
        "desc": "Suno v6: генерация полноценных песен и инструментальных треков",
    },
    "flyu_suno_v6_wild": {
        "name": "Suno v6 Wild (Экспериментальная)",
        "short": "🎸 Suno v6 Wild",
        "category": "music",
        "backend": "flyu_music",
        "api_id": "suno v6-wild",
        "audio_type": "music",
        "durations": [30, 60, 120, 180],
        "default_duration": 60,
        "desc": "Suno v6 Wild: креативная генерация треков с необычными аранжировками",
    },
    "flyu_suno_v6_mini": {
        "name": "Suno v6 Mini (Быстрая)",
        "short": "⚡ Suno v6 Mini",
        "category": "music",
        "backend": "flyu_music",
        "api_id": "suno v6-mini",
        "audio_type": "music",
        "durations": [30, 60, 120],
        "default_duration": 30,
        "desc": "Suno v6 Mini: быстрая генерация музыки и битов",
    },
}


def calculate_credit_cost(model_key: str, duration: int = 5, resolution: str = "720p", generate_audio: bool = True) -> int:
    """Return estimated credit cost for UI display."""
    return 0


COMPACT_MODEL_LABELS = {k: v["short"] for k, v in MODELS.items()}


def get_model_grid_label(model_key: str) -> str:
    """Return a concise button label for dense model grids."""
    if model_key in COMPACT_MODEL_LABELS:
        return COMPACT_MODEL_LABELS[model_key]
    m = MODELS.get(model_key, {})
    return m.get("short") or m.get("name") or model_key


VIDEO_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "video" and not v.get("hidden")
]
VIDEO_REF_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "video" and v.get("video_ref") and v.get("video_ref_working", True) and not v.get("hidden")
]
DEFAULT_VIDEO_REF_MODEL = (
    "flyu_seedance_2_5"
    if "flyu_seedance_2_5" in VIDEO_REF_MODEL_KEYS
    else (VIDEO_REF_MODEL_KEYS[0] if VIDEO_REF_MODEL_KEYS else "flyu_seedance_2_5")
)
IMAGE_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "image" and not v.get("hidden")
]
SEELE_ENABLE_3D = False
MODEL_3D_KEYS = []
TEXT_MODEL_KEYS = []
VOICE_MODEL_KEYS = []
MUSIC_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "music" and not v.get("hidden")
]

VOICE_MODEL_KEY = ""
MUSIC_MODEL_KEY = MUSIC_MODEL_KEYS[0] if MUSIC_MODEL_KEYS else ""
MOTION_MODEL_KEY = ""
MOTION_MODEL_KEYS = []

VOICES = [
    {"id": "default", "name": "Studio", "emoji": "🎙"},
]
DEFAULT_VOICE_ID = VOICES[0]["id"]

MUSIC_GENRES = [{"key": "", "label": "Авто"}]
MUSIC_DURATIONS = [{"key": "30", "label": "30с"}, {"key": "60", "label": "60с"}, {"key": "120", "label": "2 мин"}, {"key": "180", "label": "3 мин"}]
MUSIC_MOODS = [{"key": "", "label": "Авто"}]
MUSIC_THEMES = [{"key": "", "label": "Авто"}]

DEFAULT_MODEL = "flyu_seedance_2_5"
DEFAULT_IMAGE_MODEL = "rolling_img_seedream_5_lite"
DEFAULT_3D_MODEL = ""
DEFAULT_TEXT_MODEL = ""
DEFAULT_DURATION = 5
DEFAULT_RESOLUTION = "720p"
DEFAULT_IMAGE_RESOLUTION = "2K"
DEFAULT_RATIO = "9:16"
DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_AUDIO = True

MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "5"))

DURATION_OPTIONS = list(range(3, 31))
RESOLUTION_OPTIONS = ["480p", "720p", "1080p", "4K"]
IMAGE_RESOLUTION_OPTIONS = ["1K", "2K", "4K"]
RATIO_OPTIONS = ["Auto", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"]
IMAGE_RATIO_OPTIONS = ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"]
