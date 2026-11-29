from db import Database
class CustomDatabase(Database):
    def load(self):
        return {}
    def save(self, data):
        return None
