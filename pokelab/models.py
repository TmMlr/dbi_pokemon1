"""Payload of GET /api/models: the dashboard's side-by-side view of the data models.

Everything comes from the definitions the stores use: schema.sql, the Mongo
document mapping, the $jsonSchema validator, the index and the filter constants.
The query texts are simplified versions of what stores.py runs.
"""

from pathlib import Path
import re

from .domain import MOVES, generate
from .stores import (
    INDEX_KEYS,
    INDEX_NAME,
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


def queries():
    """Return {operation: {postgres, embedded, referenced}} as simplified display text.

    The benchmark in stores.py runs the full versions: batching, COPY, separate
    move queries and projections that hide internal ids.
    """
    where = "\nWHERE region = 'Kanto' AND level >= 50"
    match = '{ region: "Kanto", level: { $gte: 50 } }'
    joined = (
        "SELECT * FROM captures c\n"
        "JOIN species s ON s.id = c.species_id\n"
        "JOIN capture_moves cm ON cm.capture_id = c.id\n"
        "JOIN moves m ON m.id = cm.move_id"
    )
    lookups = (
        '  { $lookup: { from: "species", localField: "species_id", foreignField: "_id", as: "species" } },\n'
        '  { $lookup: { from: "moves", localField: "move_ids", foreignField: "_id", as: "moves" } }\n'
    )
    columns = "{ nickname: 1, level: 1, region: 1 }"
    group = '  { $group: { _id: "$species.type", count: { $sum: 1 } } }\n'
    return {
        "insert": {
            "postgres": "INSERT INTO captures VALUES (…);\n"
            "INSERT INTO capture_moves VALUES (…);  -- 4 je Fang",
            "embedded": "db.captures.insertMany([…])",
            "referenced": "db.captures.insertMany([…])  // move_ids statt Attacken",
        },
        "find_all": {
            "postgres": joined + ";",
            "embedded": "db.captures.find()",
            "referenced": "db.captures.aggregate([\n" + lookups + "])",
        },
        "find_filter": {
            "postgres": joined + where + ";",
            "embedded": f"db.captures.find({match})",
            "referenced": "db.captures.aggregate([\n"
            f"  {{ $match: {match} }},\n" + lookups + "])",
        },
        "find_projection": {
            "postgres": "SELECT nickname, level, region FROM captures" + where + ";",
            "embedded": f"db.captures.find({match}, {columns})",
            "referenced": f"db.captures.find({match}, {columns})",
        },
        "find_sorted": {
            "postgres": "SELECT nickname, level, region FROM captures"
            + where
            + "\nORDER BY level DESC;",
            "embedded": f"db.captures.find({match}, {columns})\n  .sort({{ level: -1 }})",
            "referenced": f"db.captures.find({match}, {columns})\n  .sort({{ level: -1 }})",
        },
        "aggregate": {
            "postgres": "SELECT s.type, COUNT(*) FROM captures c\n"
            "JOIN species s ON s.id = c.species_id\n"
            "GROUP BY s.type;",
            "embedded": "db.captures.aggregate([\n" + group + "])",
            "referenced": "db.captures.aggregate([\n"
            '  { $lookup: { from: "species", localField: "species_id", foreignField: "_id", as: "species" } },\n'
            '  { $unwind: "$species" },\n' + group + "])",
        },
        "update_filter": {
            "postgres": "UPDATE captures SET favorite = true" + where + ";",
            "embedded": f"db.captures.updateMany({match}, {{ $set: {{ favorite: true }} }})",
            "referenced": f"db.captures.updateMany({match}, {{ $set: {{ favorite: true }} }})",
        },
        "update_all": {
            "postgres": "UPDATE captures SET reviewed = true;",
            "embedded": "db.captures.updateMany({}, { $set: { reviewed: true } })",
            "referenced": "db.captures.updateMany({}, { $set: { reviewed: true } })",
        },
        "delete_filter": {
            "postgres": "DELETE FROM captures" + where + ";",
            "embedded": f"db.captures.deleteMany({match})",
            "referenced": f"db.captures.deleteMany({match})",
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
