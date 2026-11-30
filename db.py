import json
import os
import sqlite3
from abc import ABC, abstractmethod
import requests
from cryptography.fernet import Fernet, InvalidToken
import config
class Database(ABC):
    @abstractmethod
    def load(self):
        raise NotImplementedError
    @abstractmethod
    def save(self, data):
        raise NotImplementedError
class MemoryDatabase(Database):
    def __init__(self):
        self.stored = {}
    def load(self):
        return dict(self.stored)
    def save(self, data):
        self.stored = dict(data)
class JsonDatabase(Database):
    def __init__(self, path):
        self.path = path
    def load(self):
        if not os.path.isfile(self.path):
            return {}
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}
    def save(self, data):
        directory = os.path.dirname(os.path.abspath(self.path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        os.replace(temporary, self.path)
class SqliteDatabase(Database):
    def __init__(self, path):
        self.path = path
    def _connect(self):
        directory = os.path.dirname(os.path.abspath(self.path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=20)
        connection.execute(
            "CREATE TABLE IF NOT EXISTS state ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), "
            "payload TEXT NOT NULL"
            ")"
        )
        return connection
    def load(self):
        with self._connect() as connection:
            row = connection.execute("SELECT payload FROM state WHERE id = 1").fetchone()
        if not row:
            return {}
        try:
            data = json.loads(row[0])
        except (TypeError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}
    def save(self, data):
        payload = json.dumps(data, ensure_ascii=False)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO state (id, payload) VALUES (1, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                (payload,),
            )
class SiteDatabase(Database):
    def __init__(self, url, token, cache_path):
        self.url = url
        self.token = token
        self.cache = JsonDatabase(cache_path)
    def _headers(self):
        return {"X-State-Token": self.token}
    def load(self):
        if not self.token:
            return self.cache.load()
        try:
            response = requests.get(
                self.url,
                params={"action": "state"},
                headers=self._headers(),
                timeout=20,
            )
            if response.status_code != 200:
                return self.cache.load()
            data = response.json()
            if isinstance(data, dict) and data:
                self.cache.save(data)
                return data
        except (requests.RequestException, ValueError):
            pass
        return self.cache.load()
    def save(self, data):
        self.cache.save(data)
        if not self.token:
            return
        response = requests.post(
            self.url,
            params={"action": "state"},
            headers=self._headers(),
            data=json.dumps(data, ensure_ascii=False).encode("utf-8"),
            timeout=20,
        )
        response.raise_for_status()
class EncryptedDatabase(Database):
    def __init__(self, inner, key):
        self.inner = inner
        self.cipher = Fernet(key.encode())
    def load(self):
        payload = self.inner.load()
        if not isinstance(payload, dict) or "data" not in payload:
            return payload
        try:
            raw = self.cipher.decrypt(str(payload["data"]).encode())
            data = json.loads(raw.decode("utf-8"))
        except (InvalidToken, ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}
    def save(self, data):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        token = self.cipher.encrypt(raw).decode("utf-8")
        self.inner.save({"v": 1, "data": token})
def create_database():
    backend = (config.DB_BACKEND or "sqlite").strip().lower()
    if backend == "memory":
        database = MemoryDatabase()
    elif backend == "json":
        database = JsonDatabase(config.DB_PATH)
    elif backend == "site":
        database = SiteDatabase(config.SITE_API_URL, config.STATE_TOKEN, config.DB_PATH + ".cache.json")
    elif backend == "custom":
        from custom_db import CustomDatabase
        database = CustomDatabase()
    else:
        database = SqliteDatabase(config.DB_PATH)
    if config.DB_KEY:
        return EncryptedDatabase(database, config.DB_KEY)
    return database
