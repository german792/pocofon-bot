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
# MODELS — ALL 13 ACTIVE MODELS (6 VIDEO + 7 IMAGE)
# =====================================================================
MODELS = {
    # ===================== VIDEO MODELS (6) =====================
    "neurona_seedance_2_5": {
        "name": "Seedance 2.5 (4K·30с·Мульти-реф)",
        "short": "🚀 Seedance 2.5 (4K·30с)",
        "category": "video",
        "backend": "neurona_video",
        "api_id": "seedance-2.5",
        "neurona_endpoint": "/generation/seedance",
        "neurona_task": "reference",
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
        "ratios": ["Auto", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5: до 30с в 4K со звуком, до 10 фото-референсов и видео-референс",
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
        "desc": "Kling v4 V2V Edit: редактирование видео 3–30с в 720p/1080p/4K + до 10 фото-референсов (@Image1..10)",
    },
    "neurona_kling_3_omni": {
        "name": "Kling 3.0 Omni (4K·Видео-реф)",
        "short": "💎 Kling 3.0 Omni (V2V)",
        "category": "video",
        "backend": "neurona_video",
        "api_id": "kling-3.0-omni",
        "neurona_endpoint": "/generation/kling-omni",
        "neurona_video_role": "base_video",
        "has_audio": True,
        "multi_ref": True,
        "support_flf": False,
        "ref_limit": 4,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(3, 16)),
        "duration_min": 3,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["720p", "1080p", "4K"],
        "default_resolution": "720p",
        "ratios": ["Auto"],
        "default_ratio": "Auto",
        "desc": "Kling 3.0 Omni: редактирование видео с сохранением монтажа и звука + до 4 фото-референсов",
    },
    "neurona_flux_3_video": {
        "name": "FLUX 3 Video (4K·20с·Звук)",
        "short": "🌊 FLUX 3 Video (4K·20с)",
        "category": "video",
        "backend": "neurona_video",
        "api_id": "flux-3-video",
        "neurona_endpoint": "/generation/flux-3-video",
        "has_audio": True,
        "multi_ref": False,
        "support_flf": True,
        "ref_limit": 2,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(5, 21)),
        "duration_min": 5,
        "duration_max": 20,
        "default_duration": 5,
        "resolutions": ["720p", "1080p", "2K", "4K"],
        "default_resolution": "720p",
        "ratios": ["Auto", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"],
        "default_ratio": "9:16",
        "desc": "FLUX 3 Video: 5–20с до 4K со звуком по тексту или 1–2 кадрам",
    },

    # ===================== IMAGE MODELS (7) =====================
    "neurona_img_flux_3": {
        "name": "FLUX 3 Image (4K·10 реф)",
        "short": "👑 FLUX 3 Image (4K·10 реф)",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-3-image",
        "neurona_endpoint": "/generation/flux-3-image",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "1.5K", "2K", "4K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX 3 Image: генерация и редактирование до 4K и до 10 фото-референсов",
    },
    "neurona_img_flux_2_pro": {
        "name": "FLUX.2 Pro (8 реф)",
        "short": "🌊 FLUX.2 Pro (8 реф)",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-2-pro",
        "neurona_endpoint": "/generation/flux-2",
        "ref_limit": 8,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX.2 Pro: реалистичная генерация и редактирование до 8 фото-референсов",
    },
    "neurona_img_flux_2_max": {
        "name": "FLUX.2 Max (8 реф)",
        "short": "💎 FLUX.2 Max (8 реф)",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-2-max",
        "neurona_endpoint": "/generation/flux-2",
        "ref_limit": 8,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX.2 Max: максимальное сохранение лица и деталей до 8 фото-референсов",
    },
    "neurona_img_flux_2_flex": {
        "name": "FLUX.2 Flex (8 реф)",
        "short": "🎛 FLUX.2 Flex (8 реф)",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-2-flex",
        "neurona_endpoint": "/generation/flux-2",
        "ref_limit": 8,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX.2 Flex: точная стилизация и контроль до 8 фото-референсов",
    },
    "neurona_img_kontext_pro": {
        "name": "FLUX.1 Kontext Pro (4 реф)",
        "short": "🎨 FLUX.1 Kontext Pro",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-kontext-pro",
        "neurona_endpoint": "/generation/flux-kontext",
        "ref_limit": 4,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX.1 Kontext Pro: контекстное редактирование до 4 фото-референсов",
    },
    "neurona_img_kontext_max": {
        "name": "FLUX.1 Kontext Max (4 реф)",
        "short": "✨ FLUX.1 Kontext Max",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-kontext-max",
        "neurona_endpoint": "/generation/flux-kontext",
        "ref_limit": 4,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX.1 Kontext Max: максимальное качество контекстного редактирования до 4 фото",
    },
    "neurona_img_flux_1_1_pro": {
        "name": "FLUX 1.1 Pro (T2I)",
        "short": "🖼 FLUX 1.1 Pro",
        "category": "image",
        "backend": "neurona_image",
        "api_id": "flux-pro-1.1",
        "neurona_endpoint": "/generation/flux-pro",
        "ref_limit": 0,
        "min_ref_images": 0,
        "resolutions": ["1K"],
        "default_resolution": "1K",
        "ratios": ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX 1.1 Pro: классическая генерация изображений с нуля по тексту",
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
    "neurona_seedance_2_5"
    if "neurona_seedance_2_5" in VIDEO_REF_MODEL_KEYS
    else (VIDEO_REF_MODEL_KEYS[0] if VIDEO_REF_MODEL_KEYS else "neurona_seedance_2_5")
)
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
    {"id": "default", "name": "Studio", "emoji": "🎙"},
]
DEFAULT_VOICE_ID = VOICES[0]["id"]

MUSIC_GENRES = [{"key": "", "label": "Авто"}]
MUSIC_DURATIONS = [{"key": "30", "label": "30с"}]
MUSIC_MOODS = [{"key": "", "label": "Авто"}]
MUSIC_THEMES = [{"key": "", "label": "Авто"}]

DEFAULT_MODEL = "neurona_seedance_2_5"
DEFAULT_IMAGE_MODEL = "neurona_img_flux_3"
DEFAULT_3D_MODEL = ""
DEFAULT_TEXT_MODEL = ""
DEFAULT_DURATION = 5
DEFAULT_RESOLUTION = "720p"
DEFAULT_IMAGE_RESOLUTION = "1K"
DEFAULT_RATIO = "9:16"
DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_AUDIO = True

MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "5"))

DURATION_OPTIONS = list(range(3, 31))
RESOLUTION_OPTIONS = ["480p", "720p", "1080p", "2K", "4K"]
IMAGE_RESOLUTION_OPTIONS = ["1K", "1.5K", "2K", "4K"]
RATIO_OPTIONS = ["Auto", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"]
IMAGE_RATIO_OPTIONS = ["Auto", "1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"]
