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
# MODELS — ALL 29 ACTIVE MODELS (15 VIDEO + 9 IMAGE + 5 MUSIC)
# =====================================================================
MODELS = {
    # ===================== VIDEO MODELS (15) =====================
    "sa_seedance_2_6": {
        "name": "Seedance 2.6 (4K·30с)",
        "short": "🌟 Seedance 2.6 (4K·30с)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "seedance-2.6",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "user",
        "sevenart_vref_style": "",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.6: новейшая модель 4–30с до 4K со звуком, стартовый/конечный кадр и до 9 фото-референсов",
    },
    "sa_seedance_2_5": {
        "name": "Seedance 2.5 (30с·Видео-реф)",
        "short": "🚀 Seedance 2.5 (30с)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "seedance-2.5",
        "sevenart_res_style": "seedance",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "seedance",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 30,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5: 4–30с со звуком, поддержка видео-референсов, аудио и до 30 фото",
    },
    "sa_seedance_2": {
        "name": "Seedance 2.0 (4K·Видео-реф)",
        "short": "💎 Seedance 2.0 (4K)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "seedance-2",
        "sevenart_res_style": "seedance",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "seedance",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0: 4–15с до 4K со звуком, фото + видео + аудио референсы",
    },
    "sa_seedance_2_fast": {
        "name": "Seedance 2.0 Fast (Видео-реф)",
        "short": "⚡ Seedance 2.0 Fast",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "seedance-2-fast",
        "sevenart_res_style": "seedance",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "seedance",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Fast: быстрая генерация 4–15с со звуком, фото + видео + аудио референсы",
    },
    "sa_seedance_2_mini": {
        "name": "Seedance 2.0 Mini (Видео-реф)",
        "short": "💨 Seedance 2.0 Mini",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "seedance-2-mini",
        "sevenart_res_style": "seedance",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "seedance",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Mini: компактная и быстрая модель 4–15с с видео-референсами",
    },
    "sa_kling_4_0": {
        "name": "Kling 4.0 (30с)",
        "short": "🎬 Kling 4.0 (30с)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "kling-4.0",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(3, 31)),
        "duration_min": 3,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Kling 4.0: 3–30с до 1080p со звуком, стартовый/конечный кадр и до 9 фото-референсов",
    },
    "sa_kling_3_0_omni": {
        "name": "Kling 3.0 Omni (4K·Видео-реф)",
        "short": "🔥 Kling 3.0 Omni",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "kling-3.0-omni",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "user",
        "sevenart_vref_style": "kling_omni",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 7,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(3, 16)),
        "duration_min": 3,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "Auto"],
        "default_ratio": "9:16",
        "desc": "Kling 3.0 Omni: редактирование видео по видео-референсу (V2V) и до 7 фото, до 4K",
    },
    "sa_wan_3": {
        "name": "Wan 3.0 (30с·Видео-реф)",
        "short": "🌊 Wan 3.0 (30с)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "wan-3",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "ref_list",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(2, 31)),
        "duration_min": 2,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3"],
        "default_ratio": "9:16",
        "desc": "Wan 3.0: 2–30с до 1080p со звуком, фото + видео + аудио референсы",
    },
    "sa_happy_wan": {
        "name": "HappyWan (45с)",
        "short": "🐴 HappyWan (45с)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "happy-wan",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "user",
        "sevenart_vref_style": "",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(2, 46)),
        "duration_min": 2,
        "duration_max": 45,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "HappyWan: сверхдлинные ролики до 45 секунд в 1080p со звуком и фото-референсами",
    },
    "sa_gemini_omni_video": {
        "name": "Gemini Omni Video (4K·Видео-реф)",
        "short": "🌐 Gemini Omni Video",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "gemini-omni-video",
        "sevenart_res_style": "gemini",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "gemini_list",
        "sevenart_start_frame": False,
        "sevenart_end_frame": False,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": [4, 6, 8, 10],
        "duration_min": 4,
        "duration_max": 10,
        "default_duration": 8,
        "resolutions": ["720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1"],
        "default_ratio": "9:16",
        "desc": "Gemini Omni Video: 4–10с до 4K со звуком, поддержка видео-референсов и фото",
    },
    "sa_gemini_omni_flash_1_2": {
        "name": "Gemini Omni Flash 1.2 (4K·Видео-реф)",
        "short": "✨ Gemini Omni Flash 1.2",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "gemini-omni-flash-1.2",
        "sevenart_res_style": "gemini",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "ref_list",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 8,
        "resolutions": ["360p", "720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1"],
        "default_ratio": "9:16",
        "desc": "Gemini Omni Flash 1.2: 4–15с до 4K со звуком, фото и видео-референсы",
    },
    "sa_minimax_h3_max": {
        "name": "MiniMax H3 Max (Видео-реф)",
        "short": "🎥 MiniMax H3 Max",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "minimax-h3-max",
        "sevenart_res_style": "minimax_max",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "ref_list",
        "sevenart_start_frame": True,
        "sevenart_end_frame": True,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "requires_image": False,
        "durations": list(range(5, 16)),
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "768p", "1080p"],
        "default_resolution": "768p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "MiniMax H3 Max: 5–15с до 1080p со звуком, фото + видео + аудио референсы",
    },
    "sa_muse_video_2": {
        "name": "Muse Video 2 (30с)",
        "short": "🎭 Muse Video 2 (30с)",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "muse-video-2",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "",
        "sevenart_start_frame": True,
        "sevenart_end_frame": False,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "Muse Video 2: 4–30с в 720p со звуком за один дубль и до 9 фото-референсов",
    },
    "sa_flux_3_1_video": {
        "name": "FLUX 3.1 Video (20с)",
        "short": "🎨 FLUX 3.1 Video",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "flux-3.1-video",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "",
        "sevenart_start_frame": True,
        "sevenart_end_frame": False,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 8,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(5, 21)),
        "duration_min": 5,
        "duration_max": 20,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "FLUX 3.1 Video: 5–20с до 1080p со звуком, стартовый кадр или до 8 фото-референсов",
    },
    "sa_flux_3_1_video_fast": {
        "name": "FLUX 3.1 Video Fast (20с)",
        "short": "⚡ FLUX 3.1 Video Fast",
        "category": "video",
        "backend": "sevenart_video",
        "api_id": "flux-3.1-video-fast",
        "sevenart_res_style": "mode",
        "sevenart_audio_mode": "always",
        "sevenart_vref_style": "",
        "sevenart_start_frame": True,
        "sevenart_end_frame": False,
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 8,
        "video_ref": False,
        "audio_ref": False,
        "requires_image": False,
        "durations": list(range(5, 21)),
        "duration_min": 5,
        "duration_max": 20,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "FLUX 3.1 Video Fast: ускоренная версия 5–20с до 1080p со звуком и до 8 фото",
    },

    # ===================== IMAGE MODELS (9) =====================
    "sa_img_nano_banana_3": {
        "name": "Nano Banana 3 (8K)",
        "short": "🍌 Nano Banana 3 (8K)",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "nano-banana-3",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K", "8K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "Nano Banana 3: генерация и редактирование до 8K, до 14 фото-референсов",
    },
    "sa_img_gpt_2_pro": {
        "name": "GPT Image 2 Pro (4K)",
        "short": "👑 GPT Image 2 Pro",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "gpt-image-2",
        "sevenart_flagship": True,
        "ref_limit": 16,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "GPT Image 2 Pro: флагманское качество до 4K и до 16 фото-референсов",
    },
    "sa_img_gpt_2_6_flare": {
        "name": "GPT Image 2.6 Flare (4K)",
        "short": "🔥 GPT Image 2.6 Flare",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "gpt-image-2.6-flare",
        "ref_limit": 16,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"],
        "default_ratio": "1:1",
        "desc": "GPT Image 2.6 Flare: новейшая генерация и редактирование до 4K, до 16 референсов",
    },
    "sa_img_seedream_5_5": {
        "name": "Seedream 5.5 (4K)",
        "short": "✨ Seedream 5.5 (4K)",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "seedream-5.5",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"],
        "default_ratio": "1:1",
        "desc": "Seedream 5.5: фотореалистичные изображения 2K/4K, до 10 фото-референсов",
    },
    "sa_img_seedream_5_lite": {
        "name": "Seedream 5 Lite (3K)",
        "short": "💫 Seedream 5 Lite",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "seedream-5-lite",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["2K", "3K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "21:9"],
        "default_ratio": "1:1",
        "desc": "Seedream 5 Lite: быстрая генерация 2K/3K и до 10 фото-референсов",
    },
    "sa_img_flux_3_1": {
        "name": "FLUX 3.1 (4K)",
        "short": "🎨 FLUX 3.1 (4K)",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "flux-3.1",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "FLUX 3.1: художественные и фотореалистичные кадры до 4K, до 10 референсов",
    },
    "sa_img_flux_3_1_fast": {
        "name": "FLUX 3.1 Fast (4K)",
        "short": "⚡ FLUX 3.1 Fast",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "flux-3.1-fast",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "FLUX 3.1 Fast: быстрая генерация до 4K и до 10 фото-референсов",
    },
    "sa_img_muse_2": {
        "name": "Muse Image 2 (2K)",
        "short": "🎭 Muse Image 2",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "muse-image-2",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"],
        "default_ratio": "1:1",
        "desc": "Muse Image 2: детализированные изображения до 2K и до 10 референсов",
    },
    "sa_img_z_image": {
        "name": "Z-Image (2K)",
        "short": "🧊 Z-Image (2K)",
        "category": "image",
        "backend": "sevenart_image",
        "api_id": "z-image",
        "ref_limit": 0,
        "min_ref_images": 0,
        "resolutions": ["2K"],
        "default_resolution": "2K",
        "ratios": ["1:1", "9:16", "16:9", "3:4", "4:3"],
        "default_ratio": "1:1",
        "desc": "Z-Image: быстрая генерация изображений по тексту в 2K",
    },

    # ===================== MUSIC MODELS (5) =====================
    "sa_suno_v5_5": {
        "name": "Suno V5.5",
        "short": "🎵 Suno V5.5",
        "category": "music",
        "backend": "sevenart_music",
        "api_id": "V5_5",
        "audio_type": "music",
        "desc": "Suno V5.5: новейшая генерация песен с вокалом и инструменталов",
    },
    "sa_suno_v5": {
        "name": "Suno V5",
        "short": "🎶 Suno V5",
        "category": "music",
        "backend": "sevenart_music",
        "api_id": "V5",
        "audio_type": "music",
        "desc": "Suno V5: качественные песни с вокалом и инструментальные треки",
    },
    "sa_suno_v4_5_plus": {
        "name": "Suno V4.5+",
        "short": "🎧 Suno V4.5+",
        "category": "music",
        "backend": "sevenart_music",
        "api_id": "V4_5PLUS",
        "audio_type": "music",
        "desc": "Suno V4.5+: расширенная генерация песен и битов",
    },
    "sa_suno_v4_5": {
        "name": "Suno V4.5",
        "short": "🎼 Suno V4.5",
        "category": "music",
        "backend": "sevenart_music",
        "api_id": "V4_5",
        "audio_type": "music",
        "desc": "Suno V4.5: генерация треков и инструменталов",
    },
    "sa_suno_v4": {
        "name": "Suno V4",
        "short": "🎹 Suno V4",
        "category": "music",
        "backend": "sevenart_music",
        "api_id": "V4",
        "audio_type": "music",
        "desc": "Suno V4: классическая версия генерации музыки",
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
DEFAULT_VIDEO_REF_MODEL = "sa_seedance_2_5" if "sa_seedance_2_5" in VIDEO_REF_MODEL_KEYS else (VIDEO_REF_MODEL_KEYS[0] if VIDEO_REF_MODEL_KEYS else "sa_seedance_2_5")
IMAGE_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "image" and not v.get("hidden")
]
SEELE_ENABLE_3D = False
MODEL_3D_KEYS = []
TEXT_MODEL_KEYS = []
VOICE_MODEL_KEYS = []
MUSIC_MODEL_KEYS = [k for k, v in MODELS.items() if v.get("category") == "music" and not v.get("hidden")]

VOICE_MODEL_KEY = ""
MUSIC_MODEL_KEY = "sa_suno_v5_5" if "sa_suno_v5_5" in MUSIC_MODEL_KEYS else (MUSIC_MODEL_KEYS[0] if MUSIC_MODEL_KEYS else "")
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

DEFAULT_MODEL = "sa_seedance_2_5"
DEFAULT_IMAGE_MODEL = "sa_img_nano_banana_3"
DEFAULT_3D_MODEL = ""
DEFAULT_TEXT_MODEL = ""
DEFAULT_DURATION = 5
DEFAULT_RESOLUTION = "720p"
DEFAULT_IMAGE_RESOLUTION = "2K"
DEFAULT_RATIO = "9:16"
DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_AUDIO = True

MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "10"))

DURATION_OPTIONS = list(range(1, 46))
RESOLUTION_OPTIONS = ["360p", "480p", "720p", "768p", "1080p", "4k"]
IMAGE_RESOLUTION_OPTIONS = ["1K", "2K", "3K", "4K", "8K"]
RATIO_OPTIONS = ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "Auto"]
IMAGE_RATIO_OPTIONS = ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9", "Auto"]
