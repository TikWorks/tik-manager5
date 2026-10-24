from tik_manager5.store.memory import MemoryBackend, MemoryStore

from .store_contract import StoreContract


class TestMemoryStore(StoreContract):
    def setup_method(self):
        self.backend = MemoryBackend()

    def make_store(self, actor):
        return MemoryStore(actor, self.backend)

    def put_raw_record(self, store, data):
        self.backend.records[data["id"]] = dict(data)
