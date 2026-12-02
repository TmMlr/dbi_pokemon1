"""Persistent workbench fixtures and disposable copies, separate from demo data."""

from contextlib import contextmanager
from pathlib import Path
import re
import tempfile
import threading
import uuid

from .stores import MongoStore, SQLiteStore, VARIANTS, mongo_client

INDEX = "region_level_id"


def index_enabled(store):
    if store.name == "sqlite":
        return bool(
            store.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (INDEX,)
            ).fetchone()
        )
    return INDEX in store.collection.index_information()


def set_index(store, enabled):
    if store.name == "sqlite":
        store.connection.execute(
            "CREATE INDEX IF NOT EXISTS region_level_id ON captures(region,level DESC,id ASC)"
            if enabled
            else "DROP INDEX IF EXISTS region_level_id"
        )
        store.connection.commit()
    elif enabled:
        store.collection.create_index(
            [("region", 1), ("level", -1), ("id", 1)], name=INDEX
        )
    elif index_enabled(store):
        store.collection.drop_index(INDEX)


def clear(store):
    if store.name == "sqlite":
        with store.connection:
            for table in ("capture_moves", "captures", "species", "moves"):
                store.connection.execute("DELETE FROM " + table)
    else:
        for name in ("captures", "species", "moves"):
            store.db[name].delete_many({})


def maximum_id(store):
    if store.name == "sqlite":
        return store.connection.execute(
            "SELECT COALESCE(MAX(id),0) FROM captures"
        ).fetchone()[0]
    doc = store.collection.find_one({"id": {"$type": "number"}}, sort=[("id", -1)])
    return int(doc["id"]) if doc else 0


class Fixtures:
    def __init__(self, root, namespace="pokelab_lab"):
        if not re.fullmatch(r"pokelab_[a-z0-9_]{1,35}", namespace):
            raise ValueError("Invalid benchmark namespace")
        self.root, self.namespace = Path(root), namespace
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.client = None
        self.ready = set()

    def get_client(self):
        with self.lock:
            if self.client is None:
                self.client = mongo_client()
            return self.client

    @contextmanager
    def open(self, target):
        if target not in VARIANTS:
            raise ValueError("Unknown target")
        store = (
            SQLiteStore(self.root / "fixtures.sqlite")
            if target == "sqlite"
            else MongoStore(self.get_client(), self.namespace + "_" + target, target)
        )
        try:
            with self.lock:
                if target not in self.ready:
                    exists = (
                        store.connection.execute(
                            "SELECT 1 FROM sqlite_master WHERE name='captures'"
                        ).fetchone()
                        if target == "sqlite"
                        else "captures" in store.db.list_collection_names()
                    )
                    if not exists:
                        store.reset()
                    self.ready.add(target)
            yield store
        finally:
            store.close()

    @contextmanager
    def copy(self, target):
        """Writes cannot touch fixtures, even after errors or partial Mongo writes."""
        with (
            self.open(target) as source,
            tempfile.TemporaryDirectory(prefix="pokelab-sandbox-") as temp,
        ):
            name = self.namespace + "_tmp_" + uuid.uuid4().hex[:12]
            dest = (
                SQLiteStore(Path(temp) / "copy.sqlite")
                if target == "sqlite"
                else MongoStore(self.get_client(), name, target)
            )
            try:
                if target == "sqlite":
                    source.connection.backup(dest.connection)
                else:
                    dest.reset()
                    for collection_name in ("species", "moves", "captures"):
                        batch = []
                        for doc in source.db[collection_name].find({}):
                            batch.append(doc)
                            if len(batch) == 1000:
                                dest.db[collection_name].insert_many(batch)
                                batch = []
                        if batch:
                            dest.db[collection_name].insert_many(batch)
                    set_index(dest, index_enabled(source))
                yield dest
            finally:
                dest.close()
                if target != "sqlite":
                    self.get_client().drop_database(name)

    def state(self):
        result = {}
        for target in VARIANTS:
            try:
                with self.open(target) as store:
                    if target == "sqlite":
                        counts = {
                            table: store.connection.execute(
                                "SELECT COUNT(*) FROM " + table
                            ).fetchone()[0]
                            for table in (
                                "captures",
                                "species",
                                "moves",
                                "capture_moves",
                            )
                        }
                    else:
                        counts = {
                            name: store.db[name].count_documents({})
                            for name in ("captures", "species", "moves")
                        }
                    result[target] = {
                        "online": True,
                        "counts": counts,
                        "indexed": index_enabled(store),
                    }
            except Exception as exc:
                result[target] = {"online": False, "error": type(exc).__name__}
        return result

    def close(self):
        if self.client:
            self.client.close()
