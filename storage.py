import copy
import datetime
import logging
import threading
import time
import config
import db
TZ = config.TZ
def empty_state():
    return {
        "subscriptions": [],
        "teachers": {},
        "messages": {},
        "sent": {},
        "settings": {},
        "next_sub_id": 1,
    }
def normalize(data):
    if not isinstance(data, dict):
        data = {}
    result = empty_state()
    if isinstance(data.get("subscriptions"), list):
        result["subscriptions"] = [
            item for item in data["subscriptions"] if isinstance(item, dict)
        ]
    if isinstance(data.get("teachers"), dict):
        result["teachers"] = {
            str(key): str(value) for key, value in data["teachers"].items()
        }
    if isinstance(data.get("messages"), dict):
        result["messages"] = {
            str(key): value for key, value in data["messages"].items()
        }
    if isinstance(data.get("sent"), dict):
        result["sent"] = {str(key): value for key, value in data["sent"].items()}
    if isinstance(data.get("settings"), dict):
        result["settings"] = {
            str(key): value
            for key, value in data["settings"].items()
            if isinstance(value, dict)
        }
    highest = max([int(item.get("id") or 0) for item in result["subscriptions"]] + [0])
    try:
        result["next_sub_id"] = max(1, int(data.get("next_sub_id") or 1), highest + 1)
    except (TypeError, ValueError):
        result["next_sub_id"] = highest + 1
    return result
def now_stamp():
    return datetime.datetime.now(TZ).isoformat()
def send_key(chat_id, thread_id, day):
    return "%s:%s:%s" % (chat_id, thread_id or 0, day)
class StateStore:
    def __init__(self, database=None):
        self.database = database or db.create_database()
        self.lock = threading.RLock()
        self.load_lock = threading.Lock()
        self.data = empty_state()
        self.dirty = False
        self.loaded = False
        self._thread = None
    def ensure_loaded(self):
        if self.loaded:
            return
        with self.load_lock:
            if self.loaded:
                return
            try:
                self.data = normalize(self.database.load())
            except Exception as error:
                logging.warning("Хранилище не загружено: %s", error)
            self.loaded = True
            self._start_flusher()
    def flush(self, force=False):
        with self.lock:
            if not self.dirty and not force:
                return
            self.dirty = False
            snapshot = copy.deepcopy(self.data)
        try:
            self.database.save(snapshot)
        except Exception as error:
            logging.warning("Состояние не сохранено: %s", error)
            with self.lock:
                self.dirty = True
    def _start_flusher(self):
        if self._thread is not None:
            return
        def loop():
            while True:
                time.sleep(config.FLUSH_INTERVAL)
                try:
                    self.flush()
                except Exception as error:
                    logging.warning("Фоновое сохранение не удалось: %s", error)
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()
STORE = StateStore()
_WAKE = lambda: None
def set_wake_callback(callback):
    global _WAKE
    _WAKE = callback
class DatabaseManager:
    def __init__(self):
        STORE.ensure_loaded()
    def save_message(self, chat_id, user_id, message_id):
        with STORE.lock:
            messages = STORE.data["messages"]
            messages["%s:%s" % (chat_id, user_id)] = message_id
            self._trim(messages, 2000)
            STORE.dirty = True
    def get_last_message(self, chat_id, user_id):
        with STORE.lock:
            return STORE.data["messages"].get("%s:%s" % (chat_id, user_id))
    def save_auto_message(self, chat_id, thread_id, message_id):
        self.save_message(chat_id, "auto:%s" % int(thread_id or 0), message_id)
    def get_last_auto_message(self, chat_id, thread_id):
        return self.get_last_message(chat_id, "auto:%s" % int(thread_id or 0))
    def _find_sub(self, chat_id, thread_id):
        for sub in STORE.data["subscriptions"]:
            if (
                int(sub.get("chat_id") or 0) == int(chat_id)
                and int(sub.get("thread_id") or 0) == int(thread_id or 0)
            ):
                return sub
        return None
    def set_group(self, chat_id, thread_id, group_id, group_name, user_id=None, chat_title=None):
        with STORE.lock:
            sub = self._find_sub(chat_id, thread_id)
            if sub is None:
                sub = {
                    "id": STORE.data["next_sub_id"],
                    "chat_id": chat_id,
                    "thread_id": thread_id or 0,
                    "chat_title": chat_title,
                    "group_id": None,
                    "group_name": None,
                    "auto_enabled": 0,
                    "created_by": user_id,
                    "updated_at": now_stamp(),
                }
                STORE.data["next_sub_id"] += 1
                STORE.data["subscriptions"].append(sub)
            sub["group_id"] = group_id
            sub["group_name"] = group_name
            if user_id is not None:
                sub["created_by"] = user_id
            if chat_title:
                sub["chat_title"] = chat_title
            sub["updated_at"] = now_stamp()
            STORE.dirty = True
        _WAKE()
    def get_subscription(self, chat_id, thread_id):
        with STORE.lock:
            sub = self._find_sub(chat_id, thread_id)
            return dict(sub) if sub else None
    def _settings_key(self, chat_id, thread_id):
        return "%s:%s" % (int(chat_id), int(thread_id or 0))
    def get_settings(self, chat_id, thread_id):
        with STORE.lock:
            settings = STORE.data.setdefault("settings", {})
            return dict(settings.get(self._settings_key(chat_id, thread_id)) or {})
    def set_setting(self, chat_id, thread_id, key, value):
        with STORE.lock:
            settings = STORE.data.setdefault("settings", {})
            name = self._settings_key(chat_id, thread_id)
            item = dict(settings.get(name) or {})
            item[key] = value
            settings[name] = item
            STORE.dirty = True
    def set_auto(self, chat_id, thread_id, enabled):
        with STORE.lock:
            sub = self._find_sub(chat_id, thread_id)
            if sub is None:
                return
            sub["auto_enabled"] = 1 if enabled else 0
            sub["updated_at"] = now_stamp()
            STORE.dirty = True
        _WAKE()
    def get_auto_subscriptions(self):
        with STORE.lock:
            return [
                dict(sub)
                for sub in STORE.data["subscriptions"]
                if sub.get("auto_enabled") and sub.get("group_id")
            ]
    def get_subscriptions_by(self, user_id):
        with STORE.lock:
            items = [
                sub
                for sub in STORE.data["subscriptions"]
                if sub.get("created_by") == user_id
            ]
            items.sort(key=lambda sub: int(sub.get("id") or 0))
            return [dict(sub) for sub in items]
    def get_subscription_by_id(self, sub_id):
        with STORE.lock:
            for sub in STORE.data["subscriptions"]:
                if int(sub.get("id") or 0) == int(sub_id):
                    return dict(sub)
        return None
    def set_auto_by_id(self, sub_id, enabled):
        changed = False
        with STORE.lock:
            for sub in STORE.data["subscriptions"]:
                if int(sub.get("id") or 0) == int(sub_id):
                    sub["auto_enabled"] = 1 if enabled else 0
                    sub["updated_at"] = now_stamp()
                    STORE.dirty = True
                    changed = True
                    break
        if changed:
            _WAKE()
    def save_teacher(self, teacher_id, name):
        with STORE.lock:
            teachers = STORE.data["teachers"]
            teachers[str(teacher_id)] = name
            self._trim(teachers, 500)
            STORE.dirty = True
    def get_teacher(self, teacher_id):
        with STORE.lock:
            return STORE.data["teachers"].get(str(teacher_id))
    def was_sent(self, chat_id, thread_id, day):
        with STORE.lock:
            return send_key(chat_id, thread_id, day) in STORE.data["sent"]
    def mark_sent(self, chat_id, thread_id, day):
        with STORE.lock:
            sent = STORE.data["sent"]
            sent[send_key(chat_id, thread_id, day)] = now_stamp()
            self._trim(sent, 1000)
            STORE.dirty = True
    def _trim(self, mapping, limit):
        extra = len(mapping) - limit
        if extra > 0:
            for key in list(mapping.keys())[:extra]:
                mapping.pop(key, None)
