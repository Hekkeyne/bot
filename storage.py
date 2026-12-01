import copy
import datetime
import logging
import threading
import time
import config
import db
TZ = config.TZ
# ФИО преподавателей живут только в памяти процесса и никогда не пишутся в state.
_TEACHER_NAMES = {}
_TEACHER_NAMES_LOCK = threading.Lock()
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
def sanitize_group_mode(data):
    changed = False
    subscriptions = data.get("subscriptions") or []
    keep = []
    private_chats = set()
    for sub in subscriptions:
        chat_id = int(sub.get("chat_id") or 0)
        if chat_id >= 0:
            private_chats.add(chat_id)
            changed = True
            continue
        if sub.get("created_by") is not None:
            sub["created_by"] = None
            changed = True
        if "chat_title" in sub:
            sub.pop("chat_title", None)
            changed = True
        keep.append(sub)
    if changed:
        data["subscriptions"] = keep
    if private_chats:
        settings = data.get("settings") or {}
        sent = data.get("sent") or {}
        for chat_id in private_chats:
            prefix = "%s:" % chat_id
            for key in list(settings.keys()):
                if key.startswith(prefix):
                    settings.pop(key, None)
                    changed = True
            for key in list(sent.keys()):
                if key.startswith(prefix):
                    sent.pop(key, None)
                    changed = True
    messages = data.get("messages") or {}
    for key in list(messages.keys()):
        if not key.endswith(":0"):
            messages.pop(key, None)
            changed = True
    return changed
def prune_state(data):
    changed = False
    if data.get("teachers"):
        data["teachers"] = {}
        changed = True
    cutoff = datetime.date.today() - datetime.timedelta(days=90)
    sent = data.get("sent") or {}
    for key in list(sent.keys()):
        day = key.rsplit(":", 1)[-1]
        try:
            if datetime.date.fromisoformat(day) < cutoff:
                sent.pop(key, None)
                changed = True
        except ValueError:
            pass
    messages = data.get("messages") or {}
    extra = len(messages) - 500
    if extra > 0:
        for key in list(messages.keys())[:extra]:
            messages.pop(key, None)
            changed = True
    return changed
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
        self.read_only = False
        self._thread = None
    def ensure_loaded(self):
        if self.loaded:
            return
        with self.load_lock:
            if self.loaded:
                return
            try:
                self.data = normalize(self.database.load())
                if not config.ALLOW_PRIVATE and sanitize_group_mode(self.data):
                    self.dirty = True
                if prune_state(self.data):
                    self.dirty = True
            except Exception as error:
                logging.warning("Хранилище не загружено: %s", error)
            self.loaded = True
            self._start_flusher()
    def flush(self, force=False):
        if self.read_only:
            return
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
    def _message_key(self, chat_id, user_id):
        if config.ALLOW_PRIVATE:
            return "%s:%s" % (chat_id, user_id)
        return "%s:0" % chat_id
    def save_message(self, chat_id, user_id, message_id):
        if not config.ALLOW_PRIVATE and int(chat_id) > 0:
            return
        with STORE.lock:
            messages = STORE.data["messages"]
            messages[self._message_key(chat_id, user_id)] = message_id
            self._trim(messages, 500)
            STORE.dirty = True
    def get_last_message(self, chat_id, user_id):
        if not config.ALLOW_PRIVATE and int(chat_id) > 0:
            return None
        with STORE.lock:
            return STORE.data["messages"].get(self._message_key(chat_id, user_id))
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
                    "group_id": None,
                    "group_name": None,
                    "auto_enabled": 0,
                    "created_by": user_id if config.ALLOW_PRIVATE else None,
                    "updated_at": now_stamp(),
                }
                if config.ALLOW_PRIVATE and chat_title:
                    sub["chat_title"] = chat_title
                STORE.data["next_sub_id"] += 1
                STORE.data["subscriptions"].append(sub)
            sub["group_id"] = group_id
            sub["group_name"] = group_name
            if config.ALLOW_PRIVATE and user_id is not None:
                sub["created_by"] = user_id
            if config.ALLOW_PRIVATE and chat_title:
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
                and (config.ALLOW_PRIVATE or int(sub.get("chat_id") or 0) < 0)
            ]
    def get_all_group_subscriptions(self):
        with STORE.lock:
            return [
                dict(sub)
                for sub in STORE.data["subscriptions"]
                if int(sub.get("chat_id") or 0) < 0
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
        # ФИО преподавателей не храним в постоянном состоянии: только в памяти
        # процесса, чтобы кэш на диске/в облаке оставался без персональных данных.
        with _TEACHER_NAMES_LOCK:
            _TEACHER_NAMES[str(teacher_id)] = str(name)
            while len(_TEACHER_NAMES) > 500:
                _TEACHER_NAMES.pop(next(iter(_TEACHER_NAMES)))
    def get_teacher(self, teacher_id):
        with _TEACHER_NAMES_LOCK:
            return _TEACHER_NAMES.get(str(teacher_id))
    def was_sent(self, chat_id, thread_id, day):
        with STORE.lock:
            return send_key(chat_id, thread_id, day) in STORE.data["sent"]
    def mark_sent(self, chat_id, thread_id, day):
        with STORE.lock:
            sent = STORE.data["sent"]
            sent[send_key(chat_id, thread_id, day)] = now_stamp()
            self._trim(sent, 500)
            STORE.dirty = True
    def delete_user_data(self, user_id):
        user_id = int(user_id)
        removed_subs = 0
        removed_settings = 0
        removed_messages = 0
        removed_sent = 0
        with STORE.lock:
            subscriptions = STORE.data["subscriptions"]
            targets = [sub for sub in subscriptions if int(sub.get("created_by") or 0) == user_id]
            for sub in targets:
                chat_id = sub.get("chat_id")
                thread_id = int(sub.get("thread_id") or 0)
                subscriptions.remove(sub)
                removed_subs += 1
                settings_key = "%s:%s" % (chat_id, thread_id)
                if STORE.data["settings"].pop(settings_key, None) is not None:
                    removed_settings += 1
                sent_prefix = "%s:%s:" % (chat_id, thread_id)
                for key in list(STORE.data["sent"].keys()):
                    if key.startswith(sent_prefix):
                        STORE.data["sent"].pop(key, None)
                        removed_sent += 1
                chat_prefix = "%s:" % chat_id
                for key in list(STORE.data["messages"].keys()):
                    if key.startswith(chat_prefix):
                        STORE.data["messages"].pop(key, None)
                        removed_messages += 1
            private_settings = "%s:0" % user_id
            if STORE.data["settings"].pop(private_settings, None) is not None:
                removed_settings += 1
            suffix = ":%s" % user_id
            for key in list(STORE.data["messages"].keys()):
                if key.endswith(suffix):
                    STORE.data["messages"].pop(key, None)
                    removed_messages += 1
            STORE.dirty = True
        return {
            "subscriptions": removed_subs,
            "settings": removed_settings,
            "messages": removed_messages,
            "sent": removed_sent,
        }
    def _trim(self, mapping, limit):
        extra = len(mapping) - limit
        if extra > 0:
            for key in list(mapping.keys())[:extra]:
                mapping.pop(key, None)
