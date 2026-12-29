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

# Legacy Fallback Env Vars (kept for api_client.py / promptwise_client.py compatibility)
PROMPTWISE_BASE_URL = os.getenv("PROMPTWISE_BASE_URL", "https://staging.promptwise.com").rstrip("/")
PROMPTWISE_COOKIE = (os.getenv("PROMPTWISE_COOKIE") or "").strip()
API_BASE_URL = os.getenv("API_BASE_URL", "https://111.229.36.38").rstrip("/")
API_EMAIL = os.getenv("API_EMAIL", "pocofon_bot_service@local.net")
API_PASSWORD = os.getenv("API_PASSWORD", "")
API_V2_BASE_URL = os.getenv("API_V2_BASE_URL", "http://39.109.117.93:8092").rstrip("/")
API_GROK_BASE_URL = os.getenv("API_GROK_BASE_URL", "http://49.233.205.130:8006").rstrip("/")
API_MINIMAX_BASE_URL = os.getenv("API_MINIMAX_BASE_URL", "http://120.55.55.62/ecommerce-poster-trio").rstrip("/")

# =====================================================================
# MODELS — ALL 14 ACTIVE REAL MODELS (11 VIDEO + 3 IMAGE)
# =====================================================================
MODELS = {
    # ===================== VIDEO MODELS (11) =====================
    "vigoo_seedance_2_5": {
        "name": "Seedance 2.5 (30с·Видео-реф)",
        "short": "🚀 Seedance 2.5 (30с)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "dreamina-seedance-2-5-260628-r2v",
        "vigoo_t2v_code": "wan3.0-t2v",
        "vigoo_i2v_code": "dreamina-seedance-2-5-260628-i2v",
        "vigoo_kf2v_code": "dreamina-seedance-2-5-260628-kf2v",
        "vigoo_r2v_code": "dreamina-seedance-2-5-260628-r2v",
        "vigoo_videoedit_code": "dreamina-seedance-2-5-260628-videoedit",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 12,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15, 20, 25, 30],
        "duration_min": 5,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5: до 30с в 1080p, 1–2 кадра, до 12 фото-референсов и редактирование по видео-референсу",
    },
    "vigoo_seedance_2_0": {
        "name": "Seedance 2.0 (15с·Видео-реф)",
        "short": "💎 Seedance 2.0 (15с)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "dreamina-seedance-2-0-260128-r2v",
        "vigoo_t2v_code": "wan3.0-t2v",
        "vigoo_i2v_code": "dreamina-seedance-2-0-260128-i2v",
        "vigoo_kf2v_code": "dreamina-seedance-2-0-260128-kf2v",
        "vigoo_r2v_code": "dreamina-seedance-2-0-260128-r2v",
        "vigoo_videoedit_code": "dreamina-seedance-2-0-260128-videoedit",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0: 5–15с до 1080p, до 9 фото-референсов и редактирование видео",
    },
    "vigoo_seedance_2_0_fast": {
        "name": "Seedance 2.0 Fast (Видео-реф)",
        "short": "⚡ Seedance 2.0 Fast",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "dreamina-seedance-2-0-fast-260128-videoedit",
        "vigoo_t2v_code": "wan3.0-t2v",
        "vigoo_i2v_code": "dreamina-seedance-2-0-mini-260615-i2v",
        "vigoo_kf2v_code": "dreamina-seedance-2-0-mini-260615-kf2v",
        "vigoo_videoedit_code": "dreamina-seedance-2-0-fast-260128-videoedit",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 4,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Fast: быстрая генерация и редактирование по видео-референсу до 720p",
    },
    "vigoo_seedance_2_0_mini": {
        "name": "Seedance 2.0 Mini (Видео-реф)",
        "short": "💨 Seedance 2.0 Mini",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "dreamina-seedance-2-0-mini-260615-i2v",
        "vigoo_t2v_code": "wan3.0-t2v",
        "vigoo_i2v_code": "dreamina-seedance-2-0-mini-260615-i2v",
        "vigoo_kf2v_code": "dreamina-seedance-2-0-mini-260615-kf2v",
        "vigoo_videoedit_code": "dreamina-seedance-2-0-mini-260615-videoedit",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 4,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Mini: лёгкая и быстрая генерация 5–15с и видео-референсы",
    },
    "vigoo_wan_3_0": {
        "name": "Wan 3.0 (30с·Мульти-реф)",
        "short": "🌊 Wan 3.0 (30с)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "wan3.0-t2v",
        "vigoo_t2v_code": "wan3.0-t2v",
        "vigoo_i2v_code": "wan3.0-i2v",
        "vigoo_kf2v_code": "wan3.0-kf2v",
        "vigoo_r2v_code": "wan3.0-r2v",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 10,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15, 20, 25, 30],
        "duration_min": 5,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "Wan 3.0: текст, 1–2 кадра, до 10 фото-референсов и видео-референс, до 30с в 1080p",
    },
    "vigoo_wan_2_7": {
        "name": "Wan 2.7 (15с·Видео-реф)",
        "short": "🎬 Wan 2.7 (15с)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "wan2.7-i2v",
        "vigoo_t2v_code": "wan3.0-t2v",
        "vigoo_i2v_code": "wan2.7-i2v",
        "vigoo_kf2v_code": "wan2.7-i2v",
        "vigoo_r2v_code": "wan2.7-r2v",
        "vigoo_videoedit_code": "wan2.7-videoedit",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 5,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "Wan 2.7: до 15с в 1080p, до 5 фото-референсов и видео-редактор",
    },
    "vigoo_wan_2_6": {
        "name": "Wan 2.6 (15с)",
        "short": "🎞 Wan 2.6 (15с)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "wan2.6-i2v",
        "vigoo_t2v_code": "wan2.5-t2v-preview",
        "vigoo_i2v_code": "wan2.6-i2v",
        "has_audio": False,
        "multi_ref": False,
        "ref_limit": 1,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1"],
        "default_ratio": "9:16",
        "desc": "Wan 2.6: оживление кадра и генерация до 15с в 720p/1080p",
    },
    "vigoo_wan_2_5": {
        "name": "Wan 2.5 (15с)",
        "short": "✨ Wan 2.5 (15с)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "wan2.5-t2v-preview",
        "vigoo_t2v_code": "wan2.5-t2v-preview",
        "vigoo_r2v_code": "wan2.7-r2v",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 5,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "Wan 2.5: генерация по тексту и фото-референсам до 15с в 1080p",
    },
    "vigoo_minimax_h3": {
        "name": "MiniMax H3 (15с·Звук)",
        "short": "🎥 MiniMax H3 (Звук)",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "minimax-h3-t2v",
        "vigoo_t2v_code": "minimax-h3-t2v",
        "vigoo_i2v_code": "minimax-h3-i2v",
        "vigoo_kf2v_code": "minimax-h3-kf2v",
        "vigoo_r2v_code": "minimax-h3-r2v",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10, 15],
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "h3-max"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "MiniMax H3: нативный звук, 5–15с, текст, 1–2 кадра, до 9 фото и видео-референс",
    },
    "vigoo_seedance_2_5_extend": {
        "name": "Seedance 2.5 Extend (Продление)",
        "short": "⏩ Seedance 2.5 Extend",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "dreamina-seedance-2-5-260628-extend",
        "vigoo_mode": "extend",
        "vigoo_extend_code": "dreamina-seedance-2-5-260628-extend",
        "has_audio": False,
        "multi_ref": False,
        "ref_limit": 0,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10],
        "duration_min": 5,
        "duration_max": 10,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["Auto"],
        "default_ratio": "Auto",
        "desc": "Seedance 2.5 Extend: продолжение загруженного видео на +5 или +10 секунд до 1080p",
    },
    "vigoo_seedance_2_0_extend": {
        "name": "Seedance 2.0 Extend (Продление)",
        "short": "⏩ Seedance 2.0 Extend",
        "category": "video",
        "backend": "vigoo_video",
        "api_id": "dreamina-seedance-2-0-260128-extend",
        "vigoo_mode": "extend",
        "vigoo_extend_code": "dreamina-seedance-2-0-260128-extend",
        "has_audio": False,
        "multi_ref": False,
        "ref_limit": 0,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [5, 10],
        "duration_min": 5,
        "duration_max": 10,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["Auto"],
        "default_ratio": "Auto",
        "desc": "Seedance 2.0 Extend: продолжение загруженного видео на +5 или +10 секунд",
    },

    # ===================== IMAGE MODELS (3 — UNLIMITED) =====================
    "vigoo_img_qwen_2_pro": {
        "name": "Qwen Image 2.0 Pro (2K)",
        "short": "👑 Qwen Image 2.0 Pro",
        "category": "image",
        "backend": "vigoo_image",
        "api_id": "qwen-image-2.0-pro-t2i",
        "vigoo_t2i_code": "qwen-image-2.0-pro-t2i",
        "vigoo_t2i_id": "a1fa7bb8-9b3a-49d5-8912-cac302b481f4",
        "vigoo_i2i_code": "qwen-image-2.0-pro",
        "ref_limit": 3,
        "min_ref_images": 0,
        "resolutions": ["2K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "21:9"],
        "default_ratio": "1:1",
        "desc": "Qwen Image 2.0 Pro: Ultra HD 2048px генерация с текстом и редактирование до 3 фото",
    },
    "vigoo_img_wan_2_7_pro": {
        "name": "Wan 2.7 Image Pro",
        "short": "🎨 Wan 2.7 Image Pro",
        "category": "image",
        "backend": "vigoo_image",
        "api_id": "wan2.7-image-pro-t2i",
        "vigoo_t2i_code": "wan2.7-image-pro-t2i",
        "vigoo_i2i_code": "wan2.7-image-pro",
        "ref_limit": 9,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K"],
        "default_resolution": "1K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "Wan 2.7 Image Pro: профессиональная генерация и редактирование по 1–9 фото-референсам",
    },
    "vigoo_img_wan_2_7": {
        "name": "Wan 2.7 Image",
        "short": "✨ Wan 2.7 Image",
        "category": "image",
        "backend": "vigoo_image",
        "api_id": "wan2.7-image-t2i",
        "vigoo_t2i_code": "wan2.7-image-t2i",
        "vigoo_i2i_code": "wan2.7-image",
        "ref_limit": 9,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "Wan 2.7 Image: быстрая генерация и стилизация по 1–9 фото-референсам",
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
DEFAULT_VIDEO_REF_MODEL = "vigoo_seedance_2_5" if "vigoo_seedance_2_5" in VIDEO_REF_MODEL_KEYS else (VIDEO_REF_MODEL_KEYS[0] if VIDEO_REF_MODEL_KEYS else "vigoo_seedance_2_5")
IMAGE_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "image" and not v.get("hidden")
]
SEELE_ENABLE_3D = False
MODEL_3D_KEYS = []
TEXT_MODEL_KEYS = []
VOICE_MODEL_KEYS = []
MUSIC_MODEL_KEYS = []

VOICE_MODEL_KEY = ""
MUSIC_MODEL_KEY = ""
MOTION_MODEL_KEY = ""
MOTION_MODEL_KEYS = []

VOICES = [
    {"id": "LxN8dyndjhJGesWKq1RH", "name": "Savannah", "emoji": "👩"},
]
DEFAULT_VOICE_ID = VOICES[0]["id"]

MUSIC_GENRES = [{"key": "", "label": "Авто"}]
MUSIC_DURATIONS = [{"key": "30", "label": "30с"}]
MUSIC_MOODS = [{"key": "", "label": "Авто"}]
MUSIC_THEMES = [{"key": "", "label": "Авто"}]

DEFAULT_MODEL = "vigoo_seedance_2_5"
DEFAULT_IMAGE_MODEL = "vigoo_img_qwen_2_pro"
DEFAULT_3D_MODEL = ""
DEFAULT_TEXT_MODEL = ""
DEFAULT_DURATION = 5
DEFAULT_RESOLUTION = "720p"
DEFAULT_IMAGE_RESOLUTION = "2K"
DEFAULT_RATIO = "9:16"
DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_AUDIO = True

MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "5"))

DURATION_OPTIONS = [5, 10, 15, 20, 25, 30]
RESOLUTION_OPTIONS = ["480p", "720p", "1080p", "h3-max"]
IMAGE_RESOLUTION_OPTIONS = ["1K", "2K"]
RATIO_OPTIONS = ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "Auto"]
IMAGE_RATIO_OPTIONS = ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "21:9", "Auto"]
