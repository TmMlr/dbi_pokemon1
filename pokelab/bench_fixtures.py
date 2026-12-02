"""Persistent workbench fixtures and disposable copies, separate from demo data.

Fixtures live in the pokelab_lab_postgres schema and the pokelab_lab_<variant> Mongo
databases. PostgreSQL discards unconfirmed writes with a rollback; Fixtures.copy gives
Mongo a throwaway clone instead, because standalone MongoDB has no multi-document
transaction to roll back.
"""

from contextlib import contextmanager
from pathlib import Path
import re
import threading
import uuid

from .stores import (
    INDEX_KEYS,
    INDEX_NAME,
    MongoStore,
    PostgresStore,
    VARIANTS,
    mongo_client,
)


def index_enabled(store):
    """Tell whether the optional region/level/id index exists."""
    if store.name == "postgres":
        return bool(
            store.connection.execute(
                "SELECT 1 FROM pg_indexes WHERE schemaname=current_schema() AND indexname=%s",
                (INDEX_NAME,),
            ).fetchone()
        )
    return INDEX_NAME in store.collection.index_information()


def set_index(store, enabled):
    """Create or drop the optional index; the workbench toggles it per suite phase."""
    if store.name == "postgres":
        store.connection.execute(
            "CREATE INDEX IF NOT EXISTS region_level_id ON captures(region,level DESC,id ASC)"
            if enabled
            else "DROP INDEX IF EXISTS region_level_id"
        )
    elif enabled:
        store.collection.create_index(INDEX_KEYS, name=INDEX_NAME)
    elif index_enabled(store):
        store.collection.drop_index(INDEX_NAME)


def clear(store):
    """Delete all fixture data but keep tables, collections and indexes."""
    if store.name == "postgres":
        with store.connection.transaction():
            for table in ("capture_moves", "captures", "species", "moves"):
                store.connection.execute("DELETE FROM " + table)
    else:
        for name in ("captures", "species", "moves"):
            store.db[name].delete_many({})


def maximum_id(store):
    """Return the highest capture ID, so new batches continue after it."""
    if store.name == "postgres":
        return store.connection.execute(
            "SELECT COALESCE(MAX(id),0) AS id FROM captures"
        ).fetchone()["id"]
    doc = store.collection.find_one({"id": {"$type": "number"}}, sort=[("id", -1)])
    return int(doc["id"]) if doc else 0


def grant_editor(store):
    """Let the SQL editor's login role read and write the fixture tables, and nothing else."""
    from psycopg import sql

    schema = sql.Identifier(store.schema)
    store.connection.execute(
        sql.SQL(
            "GRANT USAGE ON SCHEMA {0} TO pokelab_editor;"
            "GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA {0} TO pokelab_editor"
        ).format(schema)
    )


class Fixtures:
    """Open the workbench's fixture stores and clone them for isolated writes."""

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
        """Yield the persistent fixture store, creating its schema on first use."""
        if target not in VARIANTS:
            raise ValueError("Unknown target")
        store = (
            PostgresStore(self.namespace + "_postgres")
            if target == "postgres"
            else MongoStore(self.get_client(), self.namespace + "_" + target, target)
        )
        try:
            with self.lock:
                if target not in self.ready:
                    if not store.has_schema():
                        store.reset()
                    if target == "postgres":
                        grant_editor(store)
                    self.ready.add(target)
            yield store
        finally:
            store.close()

    @contextmanager
    def copy(self, target):
        """Clone a Mongo fixture, so writes cannot touch it, even after errors or partial writes."""
        with self.open(target) as source:
            name = self.namespace + "_tmp_" + uuid.uuid4().hex[:12]
            dest = MongoStore(self.get_client(), name, target)
            try:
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
                self.get_client().drop_database(name)

    def state(self):
        """Report counts, index state and reachability of every fixture store."""
        result = {}
        for target in VARIANTS:
            try:
                with self.open(target) as store:
                    if target == "postgres":
                        counts = {
                            table: store.connection.execute(
                                "SELECT COUNT(*) AS count FROM " + table
                            ).fetchone()["count"]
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

    def drop(self):
        """Delete every fixture schema and database of this namespace; used by tests."""
        with self.open("postgres") as store:
            store.drop()
        if self.client:
            for name in self.client.list_database_names():
                if name.startswith(self.namespace + "_"):
                    self.client.drop_database(name)

    def close(self):
        if self.client:
            self.client.close()
