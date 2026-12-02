"""Restricted Mongo literal parser and native SQL execution; never eval JavaScript.

Runs the workbench's presets and editor contents. Mongo shell syntax such as
`db.captures.find({...}).sort({...})` is tokenized, parsed into Python literals and
mapped to PyMongo calls. SQL runs as written under an SQLite authorizer that only
permits reads and DML on the project tables.
"""

import ast
from datetime import datetime
import json
import math
import re
import sqlite3
from time import monotonic

COLLECTIONS = {"captures", "species", "moves", "capture_moves"}
READS = {"find", "findOne", "aggregate", "countDocuments", "distinct"}
WRITES = {
    "insertOne",
    "insertMany",
    "updateOne",
    "updateMany",
    "replaceOne",
    "deleteOne",
    "deleteMany",
}
CHAINS = {"sort", "project", "skip", "limit", "hint", "toArray"}
TOKEN = re.compile(
    r"""\s*(?:(?P<string>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(?P<number>-?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|(?P<name>[A-Za-z_$][\w$]*)|(?P<punct>[{}\[\]():,.;]))"""
)


class Parser:
    """Parse one `db.<collection>.<method>(...)` expression without executing code."""

    def __init__(self, source):
        if not isinstance(source, str) or not 1 <= len(source.strip()) <= 20000:
            raise ValueError("Mongo-Ausdruck: 1–20.000 Zeichen erforderlich.")
        self.tokens = []
        position = 0
        source = source.strip()
        while position < len(source):
            token = TOKEN.match(source, position)
            if not token:
                raise ValueError(
                    f"Nicht unterstützte Mongo-Syntax bei Zeichen {position}."
                )
            self.tokens.append((token.lastgroup, token.group(token.lastgroup)))
            position = token.end()
        self.index = 0

    def peek(self):
        return self.tokens[self.index][1] if self.index < len(self.tokens) else ""

    def pop(self, expected=None):
        if self.index >= len(self.tokens):
            raise ValueError("Unvollständiger Mongo-Ausdruck.")
        kind, value = self.tokens[self.index]
        if expected is not None and value != expected:
            raise ValueError(f"Erwartet: {expected}")
        self.index += 1
        return kind, value

    def literal(self, depth=0):
        """Parse one JSON-like value, including unquoted keys and Date/ObjectId."""
        if depth > 30:
            raise ValueError("Ausdruck zu tief verschachtelt.")
        kind, value = self.pop()
        if value in ("{", "["):
            container = {} if value == "{" else []
            end = "}" if value == "{" else "]"
            while self.peek() != end:
                if isinstance(container, dict):
                    key_type, key = self.pop()
                    if key_type not in ("name", "string"):
                        raise ValueError("Objektschlüssel erwartet.")
                    key = self.string(key) if key_type == "string" else key
                    if key in container:
                        raise ValueError("Doppelter Objektschlüssel.")
                    self.pop(":")
                    container[key] = self.literal(depth + 1)
                else:
                    container.append(self.literal(depth + 1))
                if self.peek() != end:
                    self.pop(",")
            self.pop(end)
            return container
        if kind == "string":
            return self.string(value)
        if kind == "number":
            number = float(value) if any(c in value for c in ".eE") else int(value)
            if isinstance(number, float) and not math.isfinite(number):
                raise ValueError("Nur endliche Zahlen sind erlaubt.")
            return number
        if value in ("true", "false", "null"):
            return {"true": True, "false": False, "null": None}[value]
        if value == "new":
            _, value = self.pop("Date")
        if value in ("ISODate", "Date", "ObjectId"):
            self.pop("(")
            argument = self.literal(depth + 1)
            self.pop(")")
            if not isinstance(argument, str):
                raise ValueError("Date/ObjectId erwarten einen String.")
            if value == "ObjectId":
                from bson import ObjectId

                return ObjectId(argument)
            return datetime.fromisoformat(argument.replace("Z", "+00:00"))
        raise ValueError(
            "Nur Literale, ISODate und ObjectId sind erlaubt; kein JavaScript."
        )

    @staticmethod
    def string(value):
        return json.loads(value) if value[0] == '"' else ast.literal_eval(value)

    def arguments(self):
        self.pop("(")
        args = []
        while self.peek() != ")":
            args.append(self.literal())
            if self.peek() != ")":
                self.pop(",")
        self.pop(")")
        return args

    def parse(self):
        """Return collection, method, arguments and cursor chain of the expression."""
        self.pop("db")
        self.pop(".")
        _, collection = self.pop()
        if collection == "getCollection":
            args = self.arguments()
            if len(args) != 1:
                raise ValueError("Ein Collection-Name erforderlich.")
            collection = args[0]
        if not isinstance(collection, str) or collection not in COLLECTIONS:
            raise ValueError("Nur Projekt-Collections sind erlaubt.")
        self.pop(".")
        _, method = self.pop()
        if method not in READS | WRITES:
            raise ValueError("Nicht unterstützte Mongo-Methode.")
        args = self.arguments()
        chains = []
        while self.peek() == ".":
            self.pop(".")
            _, chain = self.pop()
            if chain not in CHAINS or method != "find":
                raise ValueError("Cursor-Methoden sind nur nach find erlaubt.")
            chains.append((chain, self.arguments()))
        if self.peek() == ";":
            self.pop(";")
        if self.index != len(self.tokens):
            raise ValueError("Genau ein Mongo-Ausdruck ist erlaubt.")
        validate_literals(args)
        return {
            "collection": collection,
            "method": method,
            "args": args,
            "chains": chains,
            "write": method in WRITES,
        }


def validate_literals(value):
    """Reject operators that run server-side code or write outside the project."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {
                "$where",
                "$function",
                "$accumulator",
                "$out",
                "$merge",
                "$unionWith",
            }:
                raise ValueError(f"{key} ist im lokalen Editor nicht erlaubt.")
            if key in {"$lookup", "$graphLookup"} and (
                not isinstance(child, dict) or child.get("from") not in COLLECTIONS
            ):
                raise ValueError("Lookups nur innerhalb der Projekt-Collections.")
            validate_literals(child)
    elif isinstance(value, list):
        for item in value:
            validate_literals(item)


def consume(cursor, preview_limit=25):
    """Read the whole cursor so timing covers all rows; keep only a short preview."""
    count, preview = 0, []
    for row in cursor:
        count += 1
        if len(preview) < preview_limit:
            preview.append(dict(row))
    return {"rows": count, "preview": preview, "modified": None}


def execute_sql(store, source, preview_limit=25):
    """Run one SQL statement in its own transaction under a restrictive authorizer."""
    if not isinstance(source, str) or not 1 <= len(source.strip()) <= 20000:
        raise ValueError("SQL: 1–20.000 Zeichen erforderlich.")
    connection = store.connection
    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }

    def authorize(action, first, second, database, trigger):
        if action not in allowed or database not in (None, "main"):
            return sqlite3.SQLITE_DENY
        if (
            action
            in (
                sqlite3.SQLITE_READ,
                sqlite3.SQLITE_INSERT,
                sqlite3.SQLITE_UPDATE,
                sqlite3.SQLITE_DELETE,
            )
            and first not in COLLECTIONS
        ):
            return sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION and (second or "").lower() in (
            "load_extension",
            "readfile",
            "writefile",
        ):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    # The progress handler aborts statements that run longer than two minutes.
    deadline = monotonic() + 120
    connection.execute("BEGIN")
    connection.set_authorizer(authorize)
    connection.set_progress_handler(lambda: int(monotonic() > deadline), 10000)
    try:
        cursor = connection.execute(source)
        result = (
            consume(cursor, preview_limit)
            if cursor.description
            else {
                "rows": max(0, cursor.rowcount),
                "preview": [],
                "modified": max(0, cursor.rowcount),
            }
        )
        # COMMIT and ROLLBACK are authorized statements too, so lift the authorizer first.
        connection.set_authorizer(None)
        connection.commit()
        return result
    except Exception:
        connection.set_authorizer(None)
        connection.rollback()
        raise
    finally:
        connection.set_authorizer(None)
        connection.set_progress_handler(None, 0)


def execute_mongo(store, query, preview_limit=25):
    """Execute a parsed Mongo expression with PyMongo and summarize its result."""
    collection = store.db[query["collection"]]
    method, args = query["method"], query["args"]
    if method == "find":
        if len(args) > 2:
            raise ValueError("find erwartet Filter und optionale Projektion.")
        cursor = collection.find(*args).max_time_ms(120000)
        for chain, values in query["chains"]:
            if chain == "toArray":
                if values:
                    raise ValueError("toArray erwartet keine Argumente.")
                continue
            if len(values) != 1:
                raise ValueError("Cursor-Methode erwartet ein Argument.")
            value = values[0]
            if chain in ("sort", "hint") and isinstance(value, dict):
                value = list(value.items())
            if chain == "project":
                # PyMongo requires projection at find creation; apply before consumption.
                if not isinstance(value, dict):
                    raise ValueError("project erwartet ein Objekt.")
                cursor.close()
                args = [args[0] if args else {}, value]
                rebuilt = {
                    **query,
                    "args": args,
                    "chains": [(c, a) for c, a in query["chains"] if c != "project"],
                }
                return execute_mongo(store, rebuilt, preview_limit)
            cursor = getattr(cursor, chain)(value)
        return consume(cursor, preview_limit)
    if query["chains"]:
        raise ValueError("Cursor-Verkettung nur für find.")
    if method == "aggregate":
        if len(args) != 1 or not isinstance(args[0], list):
            raise ValueError("aggregate erwartet eine Pipeline.")
        return consume(
            collection.aggregate(args[0], maxTimeMS=120000, allowDiskUse=True),
            preview_limit,
        )
    if method == "findOne":
        result = collection.find_one(*args, max_time_ms=120000)
        return {
            "rows": int(result is not None),
            "preview": [result] if result and preview_limit else [],
            "modified": None,
        }
    if method in ("countDocuments", "distinct"):
        result = (
            collection.count_documents(*args, maxTimeMS=120000)
            if method == "countDocuments"
            else collection.distinct(*args, maxTimeMS=120000)
        )
        return {
            "rows": result if isinstance(result, int) else len(result),
            "preview": [{"value": result}] if preview_limit else [],
            "modified": None,
        }
    names = {
        "insertOne": "insert_one",
        "insertMany": "insert_many",
        "updateOne": "update_one",
        "updateMany": "update_many",
        "replaceOne": "replace_one",
        "deleteOne": "delete_one",
        "deleteMany": "delete_many",
    }
    expected_args = 2 if method in ("updateOne", "updateMany", "replaceOne") else 1
    if len(args) != expected_args:
        raise ValueError(f"{method} erwartet {expected_args} Argument(e).")
    result = getattr(collection, names[method])(*args)
    if method.startswith("insert"):
        count = len(result.inserted_ids) if method == "insertMany" else 1
        return {"rows": count, "modified": count, "preview": []}
    if method.startswith("delete"):
        return {
            "rows": result.deleted_count,
            "modified": result.deleted_count,
            "preview": [],
        }
    return {
        "rows": result.matched_count,
        "modified": result.modified_count,
        "preview": [],
    }
