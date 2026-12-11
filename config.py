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
# MODELS (VIDEO & IMAGE VIA YESAND STUDIO + TEXT VIA ARK)
# =====================================================================
MODELS = {
    # --- VIDEO MODELS (10 active models from studio-staging.yesand.ai) ---
    "seedance_2_5": {
        "name": "Seedance 2.5",
        "short": "🔥 Seedance 2.5",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "seedance-2-5",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 30,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "yesand_modes": ["refs", "frames"],
        "yesand_format": "mp4",
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5: флагман 4–30с до 1080p, звук, до 30 фото, видео- и аудио-референсы",
    },
    "seedance_2_5_flash": {
        "name": "Seedance 2.5 Flash",
        "short": "⚡ Seedance 2.5 Flash",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "seedance-2-5-flash",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 10,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "yesand_modes": ["refs", "frames"],
        "yesand_format": "mp4",
        "requires_image": False,
        "durations": list(range(4, 31)),
        "duration_min": 4,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.5 Flash: быстрый 4–30с, звук, до 10 фото, видео- и аудио-референсы",
    },
    "seedance_2_0": {
        "name": "Seedance 2.0",
        "short": "🌟 Seedance 2.0",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "seedance-2-0",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "yesand_modes": ["refs", "frames"],
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0: 4–15с до 4K, звук, до 9 фото, видео- и аудио-референсы",
    },
    "seedance_2_0_fast": {
        "name": "Seedance 2.0 Fast",
        "short": "⚡ Seedance 2.0 Fast",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "seedance-2-0-fast",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "yesand_modes": ["refs", "frames"],
        "requires_image": False,
        "durations": list(range(4, 16)),
        "duration_min": 4,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Seedance 2.0 Fast: быстрая генерация 4–15с, звук, до 9 фото, видео- и аудио-референсы",
    },
    "minimax_h3_max": {
        "name": "MiniMax H3 Max",
        "short": "🎞 MiniMax H3 Max",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "minimax-h3-max",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 9,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "yesand_modes": ["refs", "frames"],
        "requires_image": False,
        "durations": list(range(5, 16)),
        "duration_min": 5,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": ["480P", "768P"],
        "default_resolution": "768P",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"],
        "default_ratio": "9:16",
        "desc": "MiniMax H3 Max: 5–15с (480P/768P), до 9 фото, видео- и аудио-референсы",
    },
    "wan_3_0_prime": {
        "name": "Wan 3.0 Prime",
        "short": "🌊 Wan 3.0 Prime",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "wan-3-0-prime",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 10,
        "video_ref": True,
        "video_ref_working": True,
        "audio_ref": True,
        "yesand_modes": ["refs", "frames"],
        "requires_image": False,
        "durations": list(range(2, 31)),
        "duration_min": 2,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "720P",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "adaptive"],
        "default_ratio": "9:16",
        "desc": "Wan 3.0 Prime: 2–30с до 1080P, звук, до 10 фото, видео- и аудио-референсы",
    },
    "kling_4_0": {
        "name": "Kling 4.0",
        "short": "👑 Kling 4.0",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "kling-4-0",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 2,
        "video_ref": False,
        "audio_ref": False,
        "yesand_modes": ["frames"],
        "requires_image": False,
        "durations": list(range(3, 31)),
        "duration_min": 3,
        "duration_max": 30,
        "default_duration": 5,
        "resolutions": ["720p", "1080p"],
        "default_resolution": "720p",
        "ratios": ["9:16", "16:9", "1:1", "21:9"],
        "default_ratio": "9:16",
        "desc": "Kling 4.0: 3–30с до 1080p, первый и последний кадр",
    },
    "kling_o3_pro": {
        "name": "Kling O3 Pro",
        "short": "💎 Kling O3 Pro",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "kling-o3-pro",
        "has_audio": True,
        "multi_ref": True,
        "ref_limit": 2,
        "video_ref": False,
        "audio_ref": False,
        "yesand_modes": ["frames"],
        "requires_image": False,
        "durations": list(range(3, 16)),
        "duration_min": 3,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": [],
        "default_resolution": "",
        "ratios": ["9:16", "16:9", "1:1"],
        "default_ratio": "9:16",
        "desc": "Kling O3 Pro: 3–15с со звуком, первый и последний кадр",
    },
    "gemini_omni_1_2_flash": {
        "name": "Gemini Omni Flash 1.2",
        "short": "✨ Gemini Omni Flash 1.2",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "gemini-omni-1-2-flash",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 8,
        "video_ref": False,
        "audio_ref": False,
        "yesand_modes": ["refs", "frames"],
        "requires_image": False,
        "durations": list(range(3, 16)),
        "duration_min": 3,
        "duration_max": 15,
        "default_duration": 5,
        "resolutions": [],
        "default_resolution": "",
        "ratios": ["9:16", "16:9"],
        "default_ratio": "9:16",
        "desc": "Gemini Omni Flash 1.2: 3–15с, до 8 фото-референсов или первый кадр",
    },
    "gemini_omni_flash": {
        "name": "Gemini Omni Flash",
        "short": "✨ Gemini Omni Flash",
        "category": "video",
        "backend": "yesand_video",
        "api_id": "gemini-omni-flash",
        "has_audio": False,
        "multi_ref": True,
        "ref_limit": 8,
        "video_ref": False,
        "audio_ref": False,
        "yesand_modes": ["refs", "frames"],
        "requires_image": False,
        "durations": list(range(3, 9)),
        "duration_min": 3,
        "duration_max": 8,
        "default_duration": 5,
        "resolutions": [],
        "default_resolution": "",
        "ratios": ["9:16", "16:9"],
        "default_ratio": "9:16",
        "desc": "Gemini Omni Flash: 3–8с, до 8 фото-референсов или первый кадр",
    },

    # --- IMAGE MODELS (8 active models from studio-staging.yesand.ai) ---
    "nano_banana_pro": {
        "name": "Nano Banana Pro",
        "short": "🍌 Nano Banana Pro",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "nano-banana-pro",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "1K",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"],
        "default_ratio": "1:1",
        "desc": "Nano Banana Pro: до 4K, до 14 фото-референсов",
    },
    "nano_banana_2": {
        "name": "Nano Banana 2",
        "short": "🍌 Nano Banana 2",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "nano-banana-2",
        "ref_limit": 14,
        "min_ref_images": 0,
        "resolutions": ["512px", "1K", "2K", "4K"],
        "default_resolution": "1K",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"],
        "default_ratio": "1:1",
        "desc": "Nano Banana 2: 512px–4K, до 14 фото-референсов",
    },
    "seedream_5_0_pro": {
        "name": "Seedream 5.0 Pro",
        "short": "💎 Seedream 5.0 Pro",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "seedream-5-0-pro",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "1.5K", "2K"],
        "default_resolution": "1K",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "21:9"],
        "default_ratio": "1:1",
        "desc": "Seedream 5.0 Pro: 1K–2K, до 10 фото-референсов",
    },
    "gpt_image_2_6": {
        "name": "GPT Image 2.6",
        "short": "🧠 GPT Image 2.6",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "gpt-image-2-6",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "1K",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4"],
        "default_ratio": "1:1",
        "desc": "GPT Image 2.6: до 4K, генерация и редактирование фото",
    },
    "gpt_image_2_5": {
        "name": "GPT Image 2.5",
        "short": "🎨 GPT Image 2.5",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "gpt-image-2-5",
        "ref_limit": 10,
        "min_ref_images": 0,
        "resolutions": ["1K", "2K", "4K"],
        "default_resolution": "1K",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4"],
        "default_ratio": "1:1",
        "desc": "GPT Image 2.5: до 4K, генерация и редактирование фото",
    },
    "grok_imagine_2": {
        "name": "Grok Imagine 2",
        "short": "🤖 Grok Imagine 2",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "grok-imagine-2",
        "ref_limit": 5,
        "min_ref_images": 1,
        "requires_image": True,
        "resolutions": ["1k", "2k"],
        "default_resolution": "1k",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2"],
        "default_ratio": "1:1",
        "desc": "Grok Imagine 2: редактирование по фото (1–5 фото-референсов, 1K/2K)",
    },
    "midjourney": {
        "name": "Midjourney",
        "short": "🌌 Midjourney",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "midjourney",
        "ref_limit": 3,
        "min_ref_images": 0,
        "resolutions": [],
        "default_resolution": "",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "4:5", "5:4", "21:9"],
        "default_ratio": "1:1",
        "desc": "Midjourney: художественная генерация фото, до 3 фото-референсов",
    },
    "flux_2_klein": {
        "name": "FLUX.2 Klein",
        "short": "⚡ FLUX.2 Klein",
        "category": "image",
        "backend": "yesand_image",
        "api_id": "flux-2-klein",
        "ref_limit": 4,
        "min_ref_images": 1,
        "requires_image": True,
        "resolutions": [],
        "default_resolution": "",
        "ratios": ["9:16", "16:9", "1:1", "3:4", "4:3", "2:3", "3:2", "21:9"],
        "default_ratio": "1:1",
        "desc": "FLUX.2 Klein: быстрое редактирование по фото (1–4 фото-референса)",
    },

    # --- TEXT / LLM / TRANSLATION MODELS (16) ---
    "deepseek_v4_1_flash": {
        "name": "DeepSeek V4.1 Flash",
        "short": "⚡ DS V4.1 Flash",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-1-flash-261017",
        "ref_limit": 2,
        "desc": "DeepSeek V4.1 Flash: быстрая текстовая модель",
    },
    "deepseek_v4_1_eco": {
        "name": "DeepSeek V4.1 Eco",
        "short": "💨 DS V4.1 Eco",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-1-flash-economy-261017",
        "ref_limit": 0,
        "desc": "DeepSeek V4.1 Flash Economy",
    },
    "deepseek_v4_1_0910": {
        "name": "DeepSeek V4.1 (0910)",
        "short": "⚡ DS V4.1 0910",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-1-flash-260910",
        "ref_limit": 0,
        "desc": "DeepSeek V4.1 Flash (0910)",
    },
    "deepseek_v4_pro_ga": {
        "name": "DeepSeek V4 Pro GA",
        "short": "🧠 DS V4 Pro GA",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-pro-ga-260813",
        "ref_limit": 0,
        "desc": "DeepSeek V4 Pro GA: сложные задачи и анализ",
    },
    "deepseek_v4_flash_ga": {
        "name": "DeepSeek V4 Flash GA",
        "short": "⚡ DS V4 Flash GA",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-flash-ga-260731",
        "ref_limit": 0,
        "desc": "DeepSeek V4 Flash GA",
    },
    "deepseek_v4_pro": {
        "name": "DeepSeek V4 Pro",
        "short": "🧠 DS V4 Pro",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-pro-260425",
        "ref_limit": 0,
        "desc": "DeepSeek V4 Pro",
    },
    "deepseek_v4_flash": {
        "name": "DeepSeek V4 Flash",
        "short": "⚡ DS V4 Flash",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v4-flash-260425",
        "ref_limit": 0,
        "desc": "DeepSeek V4 Flash",
    },
    "deepseek_v3_1": {
        "name": "DeepSeek V3.1",
        "short": "💬 DeepSeek V3.1",
        "category": "text",
        "backend": "ark_text",
        "api_id": "deepseek-v3-1-250821",
        "ref_limit": 0,
        "desc": "DeepSeek V3.1",
    },
    "glm_5_3_flash": {
        "name": "GLM 5.3 Flash",
        "short": "✨ GLM 5.3 Flash",
        "category": "text",
        "backend": "ark_text",
        "api_id": "glm-5-3-flash-260828",
        "ref_limit": 0,
        "desc": "GLM 5.3 Flash",
    },
    "glm_5_2": {
        "name": "GLM 5.2",
        "short": "💬 GLM 5.2",
        "category": "text",
        "backend": "ark_text",
        "api_id": "glm-5-2-260617",
        "ref_limit": 0,
        "desc": "GLM 5.2",
    },
    "seed_2_1_turbo": {
        "name": "Seed 2.1 Turbo",
        "short": "🚀 Seed 2.1 Turbo",
        "category": "text",
        "backend": "ark_text",
        "api_id": "dola-seed-2-1-turbo-260628",
        "ref_limit": 2,
        "desc": "Seed 2.1 Turbo",
    },
    "seed_2_0_pro": {
        "name": "Seed 2.0 Pro",
        "short": "🧠 Seed 2.0 Pro",
        "category": "text",
        "backend": "ark_text",
        "api_id": "seed-2-0-pro-260328",
        "ref_limit": 2,
        "desc": "Seed 2.0 Pro",
    },
    "seed_2_0_lite": {
        "name": "Seed 2.0 Lite",
        "short": "💨 Seed 2.0 Lite",
        "category": "text",
        "backend": "ark_text",
        "api_id": "seed-2-0-lite-260428",
        "ref_limit": 2,
        "desc": "Seed 2.0 Lite",
    },
    "seed_2_0_mini": {
        "name": "Seed 2.0 Mini",
        "short": "⚡ Seed 2.0 Mini",
        "category": "text",
        "backend": "ark_text",
        "api_id": "seed-2-0-mini-260428",
        "ref_limit": 2,
        "desc": "Seed 2.0 Mini",
    },
    "seed_2_0_code": {
        "name": "Seed 2.0 Code",
        "short": "💻 Seed 2.0 Code",
        "category": "text",
        "backend": "ark_text",
        "api_id": "seed-2-0-code-preview-260328",
        "ref_limit": 0,
        "desc": "Seed 2.0 Code: программирование и код",
    },
    "seed_translation": {
        "name": "Seed Translation",
        "short": "🌐 Translation",
        "category": "text",
        "backend": "ark_text",
        "api_id": "seed-translation-250915",
        "ref_limit": 0,
        "desc": "Seed Translation: перевод текста",
    },
}

def calculate_credit_cost(model_key: str, duration: int = 5, resolution: str = "720p", generate_audio: bool = True) -> int:
    """Return estimated credit cost for UI display (actual billing is handled server-side by PromptWise)."""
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
DEFAULT_VIDEO_REF_MODEL = "seedance_2_5_flash" if "seedance_2_5_flash" in VIDEO_REF_MODEL_KEYS else (VIDEO_REF_MODEL_KEYS[0] if VIDEO_REF_MODEL_KEYS else "seedance_2_5")
IMAGE_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "image" and not v.get("hidden")
]
TEXT_MODEL_KEYS = [
    k for k, v in MODELS.items()
    if v.get("category") == "text" and not v.get("hidden")
]
VOICE_MODEL_KEYS = [k for k, v in MODELS.items() if v.get("category") == "voice"]
MUSIC_MODEL_KEYS = [k for k, v in MODELS.items() if v.get("category") == "music"]

VOICE_MODEL_KEY = ""
MUSIC_MODEL_KEY = ""
MOTION_MODEL_KEY = ""
MOTION_MODEL_KEYS = []

# Live ElevenLabs voice IDs from staging.promptwise.com/api/generate-audio?action=voices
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

# Kept for backwards compatibility with any imports
MUSIC_GENRES = [{"key": "", "label": "Авто"}]
MUSIC_DURATIONS = [
    {"key": "15", "label": "15с"},
    {"key": "30", "label": "30с"},
    {"key": "60", "label": "60с"},
    {"key": "120", "label": "120с"},
]
MUSIC_MOODS = [{"key": "", "label": "Авто"}]
MUSIC_THEMES = [{"key": "", "label": "Авто"}]

DEFAULT_MODEL = "seedance_2_5_flash"
DEFAULT_IMAGE_MODEL = "nano_banana_pro"
DEFAULT_TEXT_MODEL = "deepseek_v4_1_flash"
DEFAULT_DURATION = 5
DEFAULT_RESOLUTION = "720p"
DEFAULT_IMAGE_RESOLUTION = "1K"
DEFAULT_RATIO = "9:16"
DEFAULT_IMAGE_RATIO = "1:1"
DEFAULT_AUDIO = True

MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "10"))

DURATION_OPTIONS = list(range(1, 31))
RESOLUTION_OPTIONS = ["480p", "720p", "768p", "1080p", "2k", "4k"]
IMAGE_RESOLUTION_OPTIONS = ["512px", "1K", "1.5K", "2K", "4K"]
RATIO_OPTIONS = ["9:16", "16:9", "1:1", "3:4", "4:3", "21:9"]
IMAGE_RATIO_OPTIONS = ["1:1", "9:16", "16:9", "3:4", "4:3", "2:3", "3:2", "21:9"]
