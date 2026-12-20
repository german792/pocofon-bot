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
# MODELS (ONLY ACTIVE MODELS FROM THE NEW STUDIO PROVIDER)
# =====================================================================
MODELS = {
    # --- VIDEO MODELS (7 live models) ---
    "begin_seedance_2_5": {
        "name": "Seedance 2.5 Pro (1080p·30с)",
        "short": "🌟 Seedance 2.5 Pro (30с)",
        "category": "video",
        "backend": "begin_video",
        "api_id": "aba206d2-c387-4268-9707-41a21e0d2b12",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "begin_has_fps": True,
        "begin_audio_requires_visual": False,
        "begin_prefer_adaptive_on_video": True,
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5 Pro: 4–30с до 1080p со звуком, до 9 фото + видео + аудио референсы",
    },
    "begin_seedance_2_0": {
        "name": "Seedance 2.0 (до 4K)",
        "short": "💎 Seedance 2.0 (4K)",
        "category": "video",
        "backend": "begin_video",
        "api_id": "42079a7a-b07d-4892-a4f7-da37212924b0",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "begin_has_fps": True,
        "begin_audio_requires_visual": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0: 4–15с до 4K со звуком, до 9 фото + видео + аудио референсы",
    },
    "begin_seedance_2_0_fast": {
        "name": "Seedance 2.0 Fast",
        "short": "⚡ Seedance 2.0 Fast",
        "category": "video",
        "backend": "begin_video",
        "api_id": "ee884c8c-2eaa-41bd-bcc7-3a320f4500bb",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "begin_has_fps": True,
        "begin_audio_requires_visual": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Fast: быстрая генерация 4–15с со звуком, фото + видео + аудио референсы",
    },
    "begin_seedance_2_0_mini": {
        "name": "Seedance 2.0 Mini",
        "short": "💨 Seedance 2.0 Mini",
        "category": "video",
        "backend": "begin_video",
        "api_id": "6c540c4c-157d-49c0-b255-bea068c652dd",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "begin_has_fps": True,
        "begin_audio_requires_visual": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Mini: лёгкая и быстрая генерация 4–15с со звуком, мульти-референсы",
    },
    "begin_seedance_1_5_pro": {
        "name": "Seedance 1.5 Pro",
        "short": "🎬 Seedance 1.5 Pro",
        "category": "video",
        "backend": "begin_video",
        "api_id": "0e08ee6b-4053-4b76-972a-71c9094eee3f",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 2,
        "video_ref": False,
        "audio_ref": False,
        "begin_has_fps": True,
        "begin_frames_only": True,
        "requires_image": False,
        "durations": list(range(4, 13)),
        "duration_min": 4,
        "duration_max": 12,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 1.5 Pro: 4–12с до 1080p со звуком, первый и последний кадр",
    },
    "begin_minimax_h3": {
        "name": "MiniMax H3 (Аудио)",
        "short": "🎥 MiniMax H3 (Аудио)",
        "category": "video",
        "backend": "begin_video",
        "api_id": "45343fb5-bc26-4f2d-8529-748499e99f55",
        "has_audio": True,
        "multi_ref": False,
        "ref_limit": 0,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["768P"],
        "default_resolution": "768P",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "MiniMax H3: текст-в-видео 4–15с в 768P со звуком",
    },
    "begin_omnihuman_2": {
        "name": "OmniHuman 2.0 (Аватар)",
        "short": "🗣 OmniHuman 2.0",
        "category": "video",
        "backend": "begin_video",
        "api_id": "426556fa-bd3f-4fe7-9e80-9a7e7d7dfede",
        "has_audio": False,
        "multi_ref": False,
        "ref_limit": 1,
        "video_ref": False,
        "audio_ref": True,
        "begin_omnihuman": True,
        "requires_image": True,
        "durations": [5],
        "duration_min": 5,
        "duration_max": 5,
        "default_duration": 5,
        "resolutions": [],
        "default_resolution": "",
        "ratios": [],
        "default_ratio": "9:16",
        "desc": "OmniHuman 2.0: говорящий аватар до 5 минут (нужны 1 фото персонажа + аудио/голосовое от 4с)",
    },

    # --- IMAGE MODELS (3 live models) ---
    "begin_seedream_5_0": {
        "name": "Seedream 5.0 (4K)",
        "short": "✨ Seedream 5.0 (4K)",
        "category": "image",
        "backend": "begin_image",
        "api_id": "caa6b986-5832-4a31-bbb2-37e15c2d5744",
        "begin_output_format": "jpeg",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3"],
        "default_ratio": "1:1",
        "desc": "Seedream 5.0: генерация и редактирование фото в 2K/4K, до 14 референсов",
    },
    "begin_seedream_4_5": {
        "name": "Seedream 4.5 (4K)",
        "short": "🎨 Seedream 4.5 (4K)",
        "category": "image",
        "backend": "begin_image",
        "api_id": "23fbcede-d1de-45ba-8763-7943b402a47b",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3"],
        "default_ratio": "1:1",
        "desc": "Seedream 4.5: высокое качество 2K/4K, до 14 фото-референсов",
    },
    "begin_seedream_4_0": {
        "name": "Seedream 4.0 (4K)",
        "short": "🖼 Seedream 4.0 (4K)",
        "category": "image",
        "backend": "begin_image",
        "api_id": "2fbbb881-f364-4e97-aa05-3d58590a0d66",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3"],
        "default_ratio": "1:1",
        "desc": "Seedream 4.0: генерация и редактирование 1K/2K/4K, до 14 фото-референсов",
    },
}


def calculate_credit_cost(model_key: str, duration: int = 5, resolution: str = "720p", generate_audio: bool = True) -> int:
    """Return estimated credit cost for UI display."""
    return 0


COMPACT_MODEL_LABELS = {k: v["short"] for k, v in MODELS.items()}


def get_model_grid_label(model_key: str) -> str:
    """Return a concise button label for dense 3-column model grids."""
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
DEFAULT_VIDEO_REF_MODEL = "begin_seedance_2_5" if "begin_seedance_2_5" in VIDEO_REF_MODEL_KEYS else (VIDEO_REF_MODEL_KEYS[0] if VIDEO_REF_MODEL_KEYS else "begin_seedance_2_5")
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
    {"id": "3CDfug1pbx1pBSfHIkPR", "name": "Amelia", "emoji": "🎙"},
    {"id": "FUfBrNit0NNZAwb58KWH", "name": "Angela", "emoji": "👧"},
    {"id": "vmVmHDKBkkCgbLVIOJRb", "name": "Charlie", "emoji": "👨"},
    {"id": "nIHefZ8GOsC19mjvAhSN", "name": "Shaan", "emoji": "🧑"},
    {"id": "bKrvJaCHEqucAEpSzACi", "name": "Brian", "emoji": "🎩"},
    {"id": "851ejYcv2BoNPjrkw93G", "name": "Tony", "emoji": "⚡"},
    {"id": "nbcvT3C2tyOd2OsRAtUf", "name": "Maya", "emoji": "🌟"},
    {"id": "MClEFoImJXBTgLwdLI5n", "name": "Ivy", "emoji": "💎"},
]
DEFAULT_VOICE_ID = VOICES[0]["id"]

MUSIC_GENRES = [{"key": "", "label": "Авто"}]
MUSIC_DURATIONS = [
    {"key": "15", "label": "15с"},
    {"key": "30", "label": "30с"},
    {"key": "60", "label": "60с"},
    {"key": "120", "label": "120с"},
]
MUSIC_MOODS = [{"key": "", "label": "Авто"}]
MUSIC_THEMES = [{"key": "", "label": "Авто"}]

DEFAULT_MODEL = "begin_seedance_2_5"
DEFAULT_IMAGE_MODEL = "begin_seedream_5_0"
DEFAULT_3D_MODEL = ""
DEFAULT_TEXT_MODEL = ""
DEFAULT_DURATION = 5
DEFAULT_RESOLUTION = "720p"
DEFAULT_IMAGE_RESOLUTION = "2K"
DEFAULT_RATIO = "9:16"
DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_AUDIO = True

MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "10"))

DURATION_OPTIONS = list(range(1, 31))
RESOLUTION_OPTIONS = ["480p", "720p", "768P", "1080p", "4k"]
IMAGE_RESOLUTION_OPTIONS = ["1K", "2K", "4K"]
RATIO_OPTIONS = ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"]
IMAGE_RATIO_OPTIONS = ["1:1", "9:16", "16:9", "3:4", "4:3"]
