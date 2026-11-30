import os
import pytz
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
SITE_API_URL = os.getenv("SITE_API_URL", "https://hekkeyne.ru/timetable-api/timetable.php")
SITE_API_TOKEN = os.getenv("SITE_API_TOKEN", "")
SITE_URL = os.getenv("SITE_URL", "https://hekkeyne.ru/timetable/")
PALLADA_URL = os.getenv("PALLADA_URL", "https://timetable.pallada.sibsau.ru/timetable")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Krasnoyarsk")
TZ = pytz.timezone(TIMEZONE)
DB_BACKEND = os.getenv("DB_BACKEND", "sqlite")
DB_PATH = os.getenv("DB_PATH", os.path.join(BASE_DIR, "bot_state.db"))
STATE_TOKEN = os.getenv("STATE_TOKEN", "")
DB_KEY = os.getenv("DB_KEY", "")
FLUSH_INTERVAL = int(os.getenv("FLUSH_INTERVAL", "5"))
PUBLISH_DELAY_MINUTES = int(os.getenv("PUBLISH_DELAY_MINUTES", "0"))
GROUP_PROMPT_TTL = int(os.getenv("GROUP_PROMPT_TTL", "600"))
ALLOW_PRIVATE = os.getenv("ALLOW_PRIVATE", "0") == "1"
GROUP_MIN_MEMBERS = int(os.getenv("GROUP_MIN_MEMBERS", "3"))
ADMIN_CHAT_ID = int(os.getenv("ADMIN_CHAT_ID", "0") or 0)
FORMATS = {"photo": "картинкой", "text": "текстом"}
DEFAULT_FORMAT = "text"
MODES = {"light": "светлая", "dark": "тёмная"}
