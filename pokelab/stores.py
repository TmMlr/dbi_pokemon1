"""Storage adapters for the five benchmark variants.

PostgresStore and MongoStore expose the same methods and return the same frontend DTO:
a capture with nested species and moves. benchmark.py times these methods, server.py
uses them for the dashboard CRUD and bench_fixtures.py for the workbench fixtures.
The workbench's native editor queries live in bench_queries.py instead.
"""

import os
from pathlib import Path

from .domain import SPECIES, MOVES, REGIONS

# The benchmark's filter, projection and index exist once for every variant.
FILTER = {"region": "Kanto", "level": {"$gte": 50}}
SQL_FILTER = "region='Kanto' AND level>=50"
PROJECTION = {"nickname": 1, "level": 1, "region": 1}
INDEX_NAME = "region_level_id"
INDEX_KEYS = [("region", 1), ("level", -1), ("_id", 1)]
SQL_INDEX = (
    "CREATE INDEX IF NOT EXISTS region_level_id ON captures(region,level DESC,id ASC)"
)
SPECIES_LOOKUP = [
    {
        "$lookup": {
            "from": "species",
            "localField": "species_id",
            "foreignField": "_id",
            "as": "species",
        }
    },
    {"$unwind": "$species"},
]
# postgres is relational; the Mongo variants embed species and moves, except
# mongo_referenced, which stores IDs and joins them back with $lookup.
VARIANTS = (
    "postgres",
    "mongo_embedded",
    "mongo_indexed",
    "mongo_schema",
    "mongo_referenced",
)


def embedded_schema():
    """Return the $jsonSchema validator that the mongo_schema variant enforces."""
    integer = {"bsonType": "int"}

    def obj(properties):
        return {
            "bsonType": "object",
            "required": list(properties),
            "additionalProperties": False,
            "properties": properties,
        }

    species = obj(
        {"id": integer, "name": {"bsonType": "string"}, "type": {"bsonType": "string"}}
    )
    move = obj(
        {
            "id": integer,
            "name": {"bsonType": "string"},
            "power": {"bsonType": "int", "minimum": 0},
        }
    )
    return obj(
        {
            "_id": integer,
            "nickname": {"bsonType": "string", "minLength": 1, "maxLength": 60},
            "level": {"bsonType": "int", "minimum": 1, "maximum": 100},
            "region": {"enum": REGIONS},
            "shiny": {"bsonType": "bool"},
            "favorite": {"bsonType": "bool"},
            "reviewed": {"bsonType": "bool"},
            "species": species,
            "moves": {"bsonType": "array", "minItems": 1, "maxItems": 4, "items": move},
        }
    )


class PostgresStore:
    """Normalized schema from schema.sql in its own Postgres schema; every write is one transaction."""

    name = "postgres"

    def __init__(self, schema, uri=None):
        import psycopg
        from psycopg.rows import dict_row

        self.schema = schema
        # Every unqualified table name resolves to this store's schema.
        self.connection = psycopg.connect(
            uri or postgres_uri(),
            autocommit=True,
            row_factory=dict_row,
            options="-c search_path=" + schema,
            connect_timeout=4,
        )

    def has_schema(self):
        """Tell whether the captures table exists, so callers can seed it once."""
        return self.connection.execute(
            "SELECT to_regclass('captures') IS NOT NULL AS present"
        ).fetchone()["present"]

    def reset(self):
        from psycopg import sql

        with self.connection.transaction():
            self.drop()
            self.connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema))
            )
            self.connection.execute(Path(__file__).with_name("schema.sql").read_text())

    def drop(self):
        """Remove this store's schema with all its tables."""
        from psycopg import sql

        self.connection.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                sql.Identifier(self.schema)
            )
        )

    def insert(self, records):
        # All mapping, catalog writes, relationship writes and commit are timed.
        # COPY is PostgreSQL's bulk path, the counterpart to Mongo's insert_many.
        with self.connection.transaction(), self.connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO species VALUES (%(id)s,%(name)s,%(type)s) ON CONFLICT DO NOTHING",
                SPECIES,
            )
            cursor.executemany(
                "INSERT INTO moves VALUES (%(id)s,%(name)s,%(power)s) ON CONFLICT DO NOTHING",
                MOVES,
            )
            with cursor.copy("COPY captures FROM STDIN") as copy:
                for r in records:
                    copy.write_row(
                        (
                            r["id"],
                            r["nickname"],
                            r["level"],
                            r["region"],
                            r["shiny"],
                            r["favorite"],
                            r["reviewed"],
                            r["species"]["id"],
                        )
                    )
            with cursor.copy("COPY capture_moves FROM STDIN") as copy:
                for r in records:
                    for move in r["moves"]:
                        copy.write_row((r["id"], move["id"]))
        return len(records)

    def find(
        self, filtered=False, projection=False, sort=False, limit=None, identifier=None
    ):
        clauses, params = [], []
        if filtered:
            clauses.append(SQL_FILTER)
        if identifier is not None:
            clauses.append("c.id=%s")
            params.append(identifier)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        order = " ORDER BY c.level DESC,c.id ASC" if sort else ""
        end = " LIMIT %s" if limit is not None else ""
        if limit is not None:
            params.append(limit)
        if projection:
            return self.connection.execute(
                "SELECT c.id,c.nickname,c.level,c.region FROM captures c"
                + where
                + order
                + end,
                params,
            ).fetchall()
        rows = self.connection.execute(
            "SELECT c.*,s.name species_name,s.type species_type FROM captures c "
            "JOIN species s ON c.species_id=s.id" + where + order + end,
            params,
        ).fetchall()
        records = {}
        for r in rows:
            r["species"] = {
                "id": r.pop("species_id"),
                "name": r.pop("species_name"),
                "type": r.pop("species_type"),
            }
            r["moves"] = []
            records[r["id"]] = r
        # Reuse the same selected-ID subquery; no N+1 or variable-limit issue.
        query = (
            "SELECT cm.capture_id,m.* FROM capture_moves cm JOIN moves m ON cm.move_id=m.id "
            "WHERE cm.capture_id IN (SELECT c.id FROM captures c"
            + where
            + order
            + end
            + ") "
            "ORDER BY cm.capture_id,m.id"
        )
        for move in self.connection.execute(query, params):
            records[move.pop("capture_id")]["moves"].append(move)
        return list(records.values())

    def update(self, filtered):
        field = "favorite" if filtered else "reviewed"
        where = " WHERE " + SQL_FILTER if filtered else ""
        return self.connection.execute(
            f"UPDATE captures SET {field}=true" + where
        ).rowcount

    def delete(self):
        # ON DELETE CASCADE removes the move links in the same statement.
        return self.connection.execute(
            "DELETE FROM captures WHERE " + SQL_FILTER
        ).rowcount

    def replace(self, record):
        """Overwrite one capture and its move links; favorite/reviewed stay unchanged."""
        with self.connection.transaction(), self.connection.cursor() as cursor:
            cursor.execute(
                "UPDATE captures SET nickname=%s,level=%s,region=%s,shiny=%s,species_id=%s WHERE id=%s",
                (
                    record["nickname"],
                    record["level"],
                    record["region"],
                    record["shiny"],
                    record["species"]["id"],
                    record["id"],
                ),
            )
            cursor.execute(
                "DELETE FROM capture_moves WHERE capture_id=%s", (record["id"],)
            )
            cursor.executemany(
                "INSERT INTO capture_moves VALUES (%s,%s)",
                [(record["id"], m["id"]) for m in record["moves"]],
            )

    def delete_one(self, identifier):
        self.connection.execute("DELETE FROM captures WHERE id=%s", (identifier,))

    def aggregate(self):
        # COLLATE "C" sorts by code point, like Python and MongoDB.
        return self.connection.execute(
            "SELECT s.type,COUNT(*) count,SUM(c.level) level_sum FROM captures c "
            'JOIN species s ON c.species_id=s.id GROUP BY s.type ORDER BY s.type COLLATE "C"'
        ).fetchall()

    def count(self):
        return self.connection.execute(
            "SELECT COUNT(*) AS count FROM captures"
        ).fetchone()["count"]

    def explain(self):
        """Return the executed plan of the sorted, filtered read, recorded per benchmark size."""
        return self.connection.execute(
            "EXPLAIN (ANALYZE, FORMAT JSON) SELECT id,nickname,level,region FROM captures "
            "WHERE " + SQL_FILTER + " ORDER BY level DESC,id ASC"
        ).fetchone()["QUERY PLAN"]

    def close(self):
        self.connection.close()


class MongoStore:
    """One capture per document in a single collection, written with j=true."""

    def __init__(self, client, database, variant="mongo_embedded"):
        if variant not in VARIANTS[1:]:
            raise ValueError("Unknown Mongo variant")
        from pymongo.write_concern import WriteConcern

        self.client, self.name = client, variant
        self.db = client.get_database(database, write_concern=WriteConcern(w=1, j=True))
        self.collection = self.db.captures
        self.referenced = variant == "mongo_referenced"

    def has_schema(self):
        """Tell whether the captures collection exists in the current format.

        Documents from before the _id-only format still carry id; such a
        database counts as missing, so callers seed it again.
        """
        return "captures" in self.db.list_collection_names() and not (
            self.collection.find_one({"id": {"$exists": True}}, {"_id": 1})
        )

    def reset(self):
        """Recreate the collections with this variant's validator or extra index."""
        for name in ("captures", "species", "moves"):
            self.db.drop_collection(name)
        options = {}
        if self.name == "mongo_schema":
            options = {
                "validator": {"$jsonSchema": embedded_schema()},
                "validationLevel": "strict",
                "validationAction": "error",
            }
        self.db.create_collection("captures", **options)
        if self.name == "mongo_indexed":
            self.collection.create_index(INDEX_KEYS, name=INDEX_NAME)

    def insert(self, records):
        if self.referenced:
            from pymongo import ReplaceOne

            # Referenced captures point at catalog documents, so those must exist first.
            for name, catalog in (("species", SPECIES), ("moves", MOVES)):
                self.db[name].bulk_write(
                    [
                        ReplaceOne({"_id": r["id"]}, to_document(r), upsert=True)
                        for r in catalog
                    ]
                )
        # Batches of 1,000 bound the size of each insert_many request.
        for start in range(0, len(records), 1000):
            batch = [self.to_document(r) for r in records[start : start + 1000]]
            self.collection.insert_many(batch, ordered=True)
        return len(records)

    def to_document(self, record):
        return to_document(record, self.referenced)

    def replace(self, record):
        self.collection.replace_one({"_id": record["id"]}, self.to_document(record))

    def delete_one(self, identifier):
        self.collection.delete_one({"_id": identifier})

    def find(
        self, filtered=False, projection=False, sort=False, limit=None, identifier=None
    ):
        query = dict(FILTER) if filtered else {}
        if identifier is not None:
            query["_id"] = identifier
        # Embedded documents only need _id renamed; referenced ones need $lookup
        # unless the projection drops species and moves anyway.
        if not self.referenced or projection:
            cursor = self.collection.find(query, PROJECTION if projection else None)
            if sort:
                cursor = cursor.sort([("level", -1), ("_id", 1)])
            if limit is not None:
                cursor = cursor.limit(limit)
            return [from_document(doc) for doc in cursor]
        pipeline = [{"$match": query}]
        if sort:
            pipeline.append({"$sort": {"level": -1, "_id": 1}})
        if limit is not None:
            pipeline.append({"$limit": limit})
        pipeline += [
            *SPECIES_LOOKUP,
            {
                "$lookup": {
                    "from": "moves",
                    "localField": "move_ids",
                    "foreignField": "_id",
                    "as": "moves",
                }
            },
            {"$project": {"species_id": 0, "move_ids": 0}},
        ]
        records = []
        for doc in self.collection.aggregate(pipeline, allowDiskUse=True):
            record = from_document(doc)
            record["species"] = from_document(record["species"])
            record["moves"] = sorted(
                map(from_document, record["moves"]), key=lambda m: m["id"]
            )
            records.append(record)
        return records

    def update(self, filtered):
        return self.collection.update_many(
            FILTER if filtered else {},
            {"$set": {"favorite" if filtered else "reviewed": True}},
        ).modified_count

    def delete(self):
        return self.collection.delete_many(FILTER).deleted_count

    def aggregate(self):
        pipeline = list(SPECIES_LOOKUP) if self.referenced else []
        pipeline += [
            {
                "$group": {
                    "_id": "$species.type",
                    "count": {"$sum": 1},
                    "level_sum": {"$sum": "$level"},
                }
            },
            {"$project": {"_id": 0, "type": "$_id", "count": 1, "level_sum": 1}},
            {"$sort": {"type": 1}},
        ]
        return list(self.collection.aggregate(pipeline))

    def count(self):
        return self.collection.count_documents({})

    def explain(self):
        # Read execution statistics, not just the optimizer's selected plan.
        result = self.db.command(
            "explain",
            {
                "find": "captures",
                "filter": FILTER,
                "projection": PROJECTION,
                "sort": {"level": -1, "_id": 1},
            },
            verbosity="executionStats",
        )
        return {
            "queryPlanner": result["queryPlanner"],
            "executionStats": result["executionStats"],
        }

    def close(self):
        pass  # The caller owns the shared client.


def to_document(record, referenced=False):
    """Map a DTO to the stored Mongo document; referenced captures keep only IDs."""
    doc = {"_id": record["id"], **record}
    del doc["id"]
    if referenced:
        doc["species_id"] = doc.pop("species")["id"]
        doc["move_ids"] = [move["id"] for move in doc.pop("moves")]
    return doc


def from_document(doc):
    """Map a stored Mongo document back to a DTO, where _id becomes id."""
    return {"id": doc.pop("_id"), **doc}


def postgres_uri():
    """Return POSTGRES_URI, defaulting to the compose service."""
    return os.getenv(
        "POSTGRES_URI", "postgresql://pokelab:pokelab@127.0.0.1:5432/pokelab"
    )


def mongo_client(uri=None):
    """Connect to MONGO_URI and fail within seconds if MongoDB is not running."""
    from pymongo import MongoClient

    client = MongoClient(
        uri or os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017"),
        serverSelectionTimeoutMS=4000,
        connectTimeoutMS=4000,
        socketTimeoutMS=120000,
    )
    client.admin.command("ping")
    return client
