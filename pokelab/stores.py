"""Storage adapters for the five benchmark variants.

SQLiteStore and MongoStore expose the same methods and return the same frontend DTO:
a capture with nested species and moves. benchmark.py times these methods, server.py
uses them for the dashboard CRUD and bench_fixtures.py for the workbench fixtures.
The workbench's native editor queries live in bench_queries.py instead.
"""

from pathlib import Path
import sqlite3

from .domain import SPECIES, MOVES, REGIONS

# The benchmark's filter, projection and index exist once for every variant.
FILTER = {"region": "Kanto", "level": {"$gte": 50}}
SQL_FILTER = "region='Kanto' AND level>=50"
PROJECTION = {"_id": 0, "id": 1, "nickname": 1, "level": 1, "region": 1}
INDEX_NAME = "region_level_id"
INDEX_KEYS = [("region", 1), ("level", -1), ("id", 1)]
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
# sqlite is relational; the Mongo variants embed species and moves, except
# mongo_referenced, which stores IDs and joins them back with $lookup.
VARIANTS = (
    "sqlite",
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
            "id": integer,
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


class SQLiteStore:
    """Normalized schema from schema.sql, running in-process with full durability."""

    name = "sqlite"

    def __init__(self, path):
        self.connection = sqlite3.connect(path)
        self.connection.row_factory = sqlite3.Row
        # WAL with synchronous=FULL fsyncs every commit, matching Mongo's j=true.
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")

    def has_schema(self):
        """Tell whether the captures table exists, so callers can seed it once."""
        return bool(
            self.connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name='captures'"
            ).fetchone()
        )

    def reset(self):
        self.connection.executescript("""
            DROP TABLE IF EXISTS capture_moves; DROP TABLE IF EXISTS captures;
            DROP TABLE IF EXISTS moves; DROP TABLE IF EXISTS species;
        """)
        self.connection.executescript(
            Path(__file__).with_name("schema.sql").read_text()
        )

    def insert(self, records):
        # All mapping, catalog writes, relationship writes and commit are timed.
        with self.connection:
            self.connection.executemany(
                "INSERT OR IGNORE INTO species VALUES (:id,:name,:type)", SPECIES
            )
            self.connection.executemany(
                "INSERT OR IGNORE INTO moves VALUES (:id,:name,:power)", MOVES
            )
            self.connection.executemany(
                "INSERT INTO captures VALUES (?,?,?,?,?,?,?,?)",
                [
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
                    for r in records
                ],
            )
            self.connection.executemany(
                "INSERT INTO capture_moves VALUES (?,?)",
                [(r["id"], move["id"]) for r in records for move in r["moves"]],
            )
        return len(records)

    def find(
        self, filtered=False, projection=False, sort=False, limit=None, identifier=None
    ):
        clauses, params = [], []
        if filtered:
            clauses.append(SQL_FILTER)
        if identifier is not None:
            clauses.append("c.id=?")
            params.append(identifier)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        order = " ORDER BY c.level DESC,c.id ASC" if sort else ""
        end = " LIMIT ?" if limit is not None else ""
        if limit is not None:
            params.append(limit)
        if projection:
            return [
                dict(row)
                for row in self.connection.execute(
                    "SELECT c.id,c.nickname,c.level,c.region FROM captures c"
                    + where
                    + order
                    + end,
                    params,
                )
            ]
        rows = self.connection.execute(
            "SELECT c.*,s.name species_name,s.type species_type FROM captures c "
            "JOIN species s ON c.species_id=s.id" + where + order + end,
            params,
        ).fetchall()
        records = {}
        for row in rows:
            r = dict(row)
            species_id = r.pop("species_id")
            r["species"] = {
                "id": species_id,
                "name": r.pop("species_name"),
                "type": r.pop("species_type"),
            }
            for key in ("shiny", "favorite", "reviewed"):
                r[key] = bool(r[key])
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
        for row in self.connection.execute(query, params):
            move = dict(row)
            records[move.pop("capture_id")]["moves"].append(move)
        return list(records.values())

    def update(self, filtered):
        field = "favorite" if filtered else "reviewed"
        where = " WHERE " + SQL_FILTER if filtered else ""
        with self.connection:
            return self.connection.execute(
                f"UPDATE captures SET {field}=1" + where
            ).rowcount

    def delete(self):
        with self.connection:
            return self.connection.execute(
                "DELETE FROM captures WHERE " + SQL_FILTER
            ).rowcount

    def replace(self, record):
        """Overwrite one capture and its move links; favorite/reviewed stay unchanged."""
        with self.connection:
            self.connection.execute(
                "UPDATE captures SET nickname=?,level=?,region=?,shiny=?,species_id=? WHERE id=?",
                (
                    record["nickname"],
                    record["level"],
                    record["region"],
                    record["shiny"],
                    record["species"]["id"],
                    record["id"],
                ),
            )
            self.connection.execute(
                "DELETE FROM capture_moves WHERE capture_id=?", (record["id"],)
            )
            self.connection.executemany(
                "INSERT INTO capture_moves VALUES (?,?)",
                [(record["id"], m["id"]) for m in record["moves"]],
            )

    def delete_one(self, identifier):
        with self.connection:
            self.connection.execute("DELETE FROM captures WHERE id=?", (identifier,))

    def aggregate(self):
        return [
            dict(r)
            for r in self.connection.execute(
                "SELECT s.type,COUNT(*) count,SUM(c.level) level_sum FROM captures c "
                "JOIN species s ON c.species_id=s.id GROUP BY s.type ORDER BY s.type"
            )
        ]

    def count(self):
        return self.connection.execute("SELECT COUNT(*) FROM captures").fetchone()[0]

    def explain(self):
        """Return the query plan of the sorted, filtered read, recorded per benchmark size."""
        return [
            dict(r)
            for r in self.connection.execute(
                "EXPLAIN QUERY PLAN SELECT id,nickname,level,region FROM captures "
                "WHERE " + SQL_FILTER + " ORDER BY level DESC,id ASC"
            )
        ]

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
        """Tell whether the captures collection exists, so callers can seed it once."""
        return "captures" in self.db.list_collection_names()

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
                        ReplaceOne({"_id": r["id"]}, {"_id": r["id"], **r}, upsert=True)
                        for r in catalog
                    ]
                )
        # Batches of 1,000 bound the size of each insert_many request.
        for start in range(0, len(records), 1000):
            batch = [self.to_document(r) for r in records[start : start + 1000]]
            self.collection.insert_many(batch, ordered=True)
        return len(records)

    def to_document(self, record):
        """Map a DTO to the stored document; referenced captures keep only IDs."""
        doc = {"_id": record["id"], **record}
        if self.referenced:
            doc["species_id"] = doc.pop("species")["id"]
            doc["move_ids"] = [move["id"] for move in doc.pop("moves")]
        return doc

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
        # Embedded documents already are DTOs; referenced ones need $lookup unless
        # the projection drops species and moves anyway.
        if not self.referenced or projection:
            cursor = self.collection.find(
                query, PROJECTION if projection else {"_id": 0}
            )
            if sort:
                cursor = cursor.sort([("level", -1), ("id", 1)])
            if limit is not None:
                cursor = cursor.limit(limit)
            return list(cursor)
        pipeline = [{"$match": query}]
        if sort:
            pipeline.append({"$sort": {"level": -1, "id": 1}})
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
            {
                "$project": {
                    "_id": 0,
                    "species_id": 0,
                    "move_ids": 0,
                    "species._id": 0,
                    "moves._id": 0,
                }
            },
        ]
        records = list(self.collection.aggregate(pipeline, allowDiskUse=True))
        for record in records:
            record["moves"].sort(key=lambda m: m["id"])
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
                "sort": {"level": -1, "id": 1},
            },
            verbosity="executionStats",
        )
        return {
            "queryPlanner": result["queryPlanner"],
            "executionStats": result["executionStats"],
        }

    def close(self):
        pass  # The caller owns the shared client.


def mongo_client(uri=None):
    """Connect to MONGO_URI and fail within seconds if MongoDB is not running."""
    import os
    from pymongo import MongoClient

    client = MongoClient(
        uri or os.getenv("MONGO_URI", "mongodb://127.0.0.1:27017"),
        serverSelectionTimeoutMS=4000,
        connectTimeoutMS=4000,
        socketTimeoutMS=120000,
    )
    client.admin.command("ping")
    return client
