"""Payload of GET /api/models: the dashboard's side-by-side view of the data models.

Everything comes from the definitions the stores use: schema.sql, the Mongo
document mapping, the $jsonSchema validator, the index and the filter constants.
The query texts mirror what benchmark.store_operations runs in stores.py.
"""

import json
from pathlib import Path
import re

from .domain import MOVES, generate
from .stores import (
    FILTER,
    INDEX_KEYS,
    INDEX_NAME,
    PROJECTION,
    SPECIES_LOOKUP,
    SQL_FILTER,
    SQL_INDEX,
    embedded_schema,
    to_document,
)

DDL = Path(__file__).with_name("schema.sql").read_text()


def columns(ddl):
    """Parse CREATE TABLE statements into {table: [{name, type, constraints}]}."""
    tables = {}
    for table, body in re.findall(r"CREATE TABLE (\w+) \((.*?)\n\);", ddl, re.S):
        parts, depth, current = [], 0, ""
        for char in body:
            depth += (char == "(") - (char == ")")
            if char == "," and depth == 0:
                parts.append(current)
                current = ""
            else:
                current += char
        parts.append(current)

        tables[table] = []
        for part in (" ".join(p.split()) for p in parts):
            if part.startswith("PRIMARY KEY"):
                for column in tables[table]:
                    if column["name"] in part:
                        column["constraints"] = (
                            "PRIMARY KEY (zusammengesetzt), " + column["constraints"]
                        )
                continue
            name, kind, *rest = part.split(" ", 2)
            tables[table].append(
                {"name": name, "type": kind, "constraints": rest[0] if rest else ""}
            )
    return tables


def js(value, indent=""):
    """Render a value as a mongosh literal, broken over lines when it is long."""
    if not isinstance(value, dict) or not value:
        return json.dumps(value)
    keys = [k if re.fullmatch(r"[$\w]+", k) else json.dumps(k) for k in value]
    inner = [f"{k}: {js(v, indent + '  ')}" for k, v in zip(keys, value.values())]
    flat = "{ " + ", ".join(inner) + " }"
    if len(indent) + len(flat) <= 72 and "\n" not in flat:
        return flat
    return "{\n" + ",\n".join(indent + "  " + i for i in inner) + "\n" + indent + "}"


def shell(collection, method, *args):
    """Render a mongosh call."""
    return f"db.{collection}.{method}(" + ", ".join(js(a) for a in args) + ")"


def pipeline(stages):
    return (
        "db.captures.aggregate([\n"
        + ",\n".join("  " + js(s, "  ") for s in stages)
        + "\n])"
    )


def queries():
    """Return {operation: {postgres, embedded, referenced}} as display text."""
    where = "\nWHERE " + SQL_FILTER.replace(">=", " >= ").replace("='", " = '")
    projected = "SELECT c.id, c.nickname, c.level, c.region\nFROM captures c"
    sort = {"level": -1, "id": 1}
    moves_lookup = {
        "$lookup": {
            "from": "moves",
            "localField": "move_ids",
            "foreignField": "_id",
            "as": "moves",
        }
    }
    hidden = {
        "$project": {
            "_id": 0,
            "species_id": 0,
            "move_ids": 0,
            "species._id": 0,
            "moves._id": 0,
        }
    }

    def full_sql(condition):
        return (
            "SELECT c.*, s.name AS species_name, s.type AS species_type\n"
            "FROM captures c\nJOIN species s ON c.species_id = s.id"
            f"{condition};\n\n"
            "SELECT cm.capture_id, m.*\n"
            "FROM capture_moves cm\nJOIN moves m ON cm.move_id = m.id\n"
            "WHERE cm.capture_id IN (\n  SELECT c.id FROM captures c"
            + condition.replace("\n", " ")
            + "\n)\nORDER BY cm.capture_id, m.id;"
        )

    def full_referenced(query):
        return pipeline([{"$match": query}, *SPECIES_LOOKUP, moves_lookup, hidden])

    group = [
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
    embedded_insert = "db.captures.insertMany([… 1.000 Dokumente …], {ordered: true})\n// wiederholt, bis alle Fänge eingefügt sind"
    found = shell("captures", "find", FILTER, PROJECTION)
    return {
        "insert": {
            "postgres": "BEGIN;\nINSERT INTO species VALUES (…) ON CONFLICT DO NOTHING;  -- 12 Zeilen\n"
            "INSERT INTO moves VALUES (…) ON CONFLICT DO NOTHING;    -- 16 Zeilen\n"
            "COPY captures FROM STDIN;        -- n Zeilen\n"
            "COPY capture_moves FROM STDIN;   -- 4·n Zeilen\nCOMMIT;",
            "embedded": embedded_insert,
            "referenced": "db.species.bulkWrite([replaceOne … upsert ×12])\n"
            "db.moves.bulkWrite([replaceOne … upsert ×16])\n" + embedded_insert,
        },
        "find_all": {
            "postgres": full_sql(""),
            "embedded": shell("captures", "find", {}, {"_id": 0}),
            "referenced": full_referenced({}),
        },
        "find_filter": {
            "postgres": full_sql(where),
            "embedded": shell("captures", "find", FILTER, {"_id": 0}),
            "referenced": full_referenced(FILTER),
        },
        "find_projection": {
            "postgres": projected + where + ";",
            "embedded": found,
            "referenced": found,
        },
        "find_sorted": {
            "postgres": projected + where + "\nORDER BY c.level DESC, c.id ASC;",
            "embedded": found + ".sort(" + js(sort) + ")",
            "referenced": found + ".sort(" + js(sort) + ")",
        },
        "aggregate": {
            "postgres": "SELECT s.type, COUNT(*) AS count, SUM(c.level) AS level_sum\n"
            "FROM captures c\nJOIN species s ON c.species_id = s.id\n"
            'GROUP BY s.type\nORDER BY s.type COLLATE "C";',
            "embedded": pipeline(group),
            "referenced": pipeline([*SPECIES_LOOKUP, *group]),
        },
        "update_filter": {
            "postgres": "UPDATE captures SET favorite = true" + where + ";",
            "embedded": shell(
                "captures", "updateMany", FILTER, {"$set": {"favorite": True}}
            ),
            "referenced": shell(
                "captures", "updateMany", FILTER, {"$set": {"favorite": True}}
            ),
        },
        "update_all": {
            "postgres": "UPDATE captures SET reviewed = true;",
            "embedded": shell(
                "captures", "updateMany", {}, {"$set": {"reviewed": True}}
            ),
            "referenced": shell(
                "captures", "updateMany", {}, {"$set": {"reviewed": True}}
            ),
        },
        "delete_filter": {
            "postgres": "DELETE FROM captures"
            + where
            + ";\n-- ON DELETE CASCADE entfernt die capture_moves-Zeilen",
            "embedded": shell("captures", "deleteMany", FILTER),
            "referenced": shell("captures", "deleteMany", FILTER),
        },
    }


def describe():
    record = generate(1)[0]
    moves = [m for m in MOVES if m["id"] in {move["id"] for move in record["moves"]}]
    return {
        "sql": DDL,
        "tables": columns(DDL),
        "record": record,
        "embedded": to_document(record),
        "referenced": to_document(record, referenced=True),
        "speciesDocument": {"_id": record["species"]["id"], **record["species"]},
        "moveDocuments": [{"_id": m["id"], **m} for m in moves],
        "jsonSchema": embedded_schema(),
        "index": {"name": INDEX_NAME, "keys": dict(INDEX_KEYS), "sql": SQL_INDEX},
        "queries": queries(),
    }
