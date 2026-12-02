from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
import uuid

from pokelab.bench_custom import Parser
from pokelab.bench_fixtures import index_enabled, set_index
from pokelab.bench_queries import QUERIES
from pokelab.bench_service import BenchError, Workbench, validate_request
from pokelab.bench_statistics import sample_statistics
from pokelab.domain import generate


class StatisticsTests(unittest.TestCase):
    def test_statistics_and_t_interval(self):
        value = sample_statistics([1, 2, 3, 4, 5])
        self.assertEqual(value["mean"], 3)
        self.assertEqual(value["median"], 3)
        self.assertAlmostEqual(value["p95"], 4.8)
        self.assertAlmostEqual(value["p99"], 4.96)
        self.assertAlmostEqual(value["standardDeviation"], math.sqrt(2.5))
        self.assertAlmostEqual(value["confidence95"]["margin"], 1.963243, places=5)
        self.assertIsNone(sample_statistics([1])["standardDeviation"])
        self.assertIsNone(sample_statistics([1, 2], False)["confidence95"])
        self.assertIsNone(sample_statistics([])["mean"])
        self.assertEqual(sample_statistics([0, 0])["standardDeviation"], 0)
        self.assertIsNone(sample_statistics([0, 0])["coefficientOfVariation"])
        for bad in ([float("nan")], [float("inf")], [-1], [True]):
            with self.assertRaises(ValueError):
                sample_statistics(bad)


class QueryParserTests(unittest.TestCase):
    def test_presets_and_literals(self):
        for query in QUERIES:
            for key in ("mongo", "mongoRef"):
                if key in query:
                    Parser(query[key]).parse()
        value = Parser(
            "db.getCollection('captures').find({level: {$gte: 50}, shiny: false}).sort({level: -1}).limit(5).toArray();"
        ).parse()
        self.assertEqual(value["args"][0]["level"], {"$gte": 50})
        self.assertEqual(value["chains"][1], ("limit", [5]))
        self.assertFalse(value["write"])
        self.assertTrue(
            Parser("db.captures.updateMany({}, {$set: {level: 55}})").parse()["write"]
        )

    def test_rejects_executable_or_external_operations(self):
        for source in (
            "db.captures.find({$where: 'true'})",
            "db.captures.drop()",
            "db.other.find({})",
            "db.captures.find({}); db.captures.deleteMany({})",
            "db.captures.find({x: process.env})",
            "db.captures.aggregate([{$out:'captures'}])",
            "db.captures.aggregate([{$lookup:{from:'secret',as:'s'}}])",
            "db.captures.find({x:1,x:2})",
            "db.captures.find(function(){})",
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                Parser(source).parse()

    def test_api_input_validation(self):
        for request in (
            {"action": "suite", "vus": 2, "iterations": 1},
            {"action": "insert", "count": 101},
            {"action": "insert", "seed": True},
            {"action": "reset"},
            {"action": "indexes", "enabled": 1},
            {"action": "query", "queryId": "bad"},
            {"action": "custom", "target": "sqlite", "sql": " "},
            {"action": "suite", "unexpected": True},
            {"action": "suite", "target": "arbitrary"},
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                validate_request(request)


class WorkbenchSQLiteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workbench = Workbench(
            self.temp.name, "pokelab_test_" + uuid.uuid4().hex[:8]
        )
        with self.workbench.fixtures.open("sqlite") as store:
            store.insert(generate(100))

    def tearDown(self):
        self.workbench.fixtures.close()
        self.temp.cleanup()

    def test_presets_read_all_preview_bounded_and_writes_discarded(self):
        full = self.workbench.operation("sqlite", "find_all")
        self.assertEqual(full["rows"], 100)
        self.assertEqual(len(full["preview"]), 25)
        for query in QUERIES:
            result = self.workbench.operation("sqlite", query["id"])
            self.assertGreaterEqual(result["databaseMs"], 0)
            self.assertFalse(result["committed"])
        with self.workbench.fixtures.open("sqlite") as store:
            self.assertEqual(store.find(), generate(100))
        constraint = self.workbench.operation("sqlite", "duplicate_id")
        self.assertEqual(
            constraint["expectedError"]["code"], "SQLITE_CONSTRAINT_PRIMARYKEY"
        )

    def test_custom_commit_discard_and_sql_boundaries(self):
        request = {
            "sql": "UPDATE captures SET nickname='Edited' WHERE id=1 RETURNING nickname"
        }
        self.assertEqual(
            self.workbench.operation("sqlite", "custom", False, request)["preview"],
            [{"nickname": "Edited"}],
        )
        with self.workbench.fixtures.open("sqlite") as store:
            self.assertNotEqual(store.find(identifier=1)[0]["nickname"], "Edited")
        self.workbench.operation("sqlite", "custom", True, request)
        with self.workbench.fixtures.open("sqlite") as store:
            self.assertEqual(store.find(identifier=1)[0]["nickname"], "Edited")
        for sql in (
            "DROP TABLE captures",
            'ATTACH DATABASE "/tmp/out.sqlite" AS other',
            "PRAGMA foreign_keys=OFF",
            "SELECT 1; DELETE FROM captures",
            'SELECT load_extension("evil")',
            "BEGIN",
        ):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.Error):
                self.workbench.operation("sqlite", "custom", True, {"sql": sql})

    def test_seed_append_reset_and_index_persistence(self):
        with self.workbench.fixtures.open("sqlite") as store:
            set_index(store, True)
        job = {"result": {"operations": []}}
        self.workbench.perform(
            job,
            validate_request(
                {"action": "insert", "target": "sqlite", "count": 100, "seed": 42}
            ),
            "",
        )
        with self.workbench.fixtures.open("sqlite") as store:
            self.assertEqual(store.count(), 200)
            self.assertTrue(index_enabled(store))
        self.workbench.operation(
            "sqlite", "insert", False, {"insertCount": 100, "seed": 42}
        )
        with self.workbench.fixtures.open("sqlite") as store:
            self.assertEqual(store.count(), 200)
        self.workbench.perform(
            job,
            validate_request(
                {
                    "action": "reset",
                    "target": "sqlite",
                    "confirm": "RESET BENCHMARK DATA",
                }
            ),
            "",
        )
        with self.workbench.fixtures.open("sqlite") as store:
            self.assertEqual(store.count(), 0)
            self.assertTrue(index_enabled(store))

    def test_busy_gate_and_persisted_history(self):
        self.workbench.gate.acquire()
        try:
            with self.assertRaises(BenchError) as error:
                self.workbench.start(
                    {"action": "query", "target": "sqlite", "queryId": "find_all"}, ""
                )
            self.assertEqual(error.exception.status, 409)
        finally:
            self.workbench.gate.release()
        done = threading.Event()
        original = self.workbench.worker

        def worker(*args):
            try:
                original(*args)
            finally:
                done.set()

        self.workbench.worker = worker
        job = self.workbench.start(
            {"action": "query", "target": "sqlite", "queryId": "find_all"}, ""
        )
        self.assertTrue(done.wait(15))
        self.assertEqual(self.workbench.history(job["id"])["status"], "completed")
        restored = Workbench(self.temp.name, self.workbench.fixtures.namespace)
        self.assertEqual(restored.history()[0]["id"], job["id"])
        self.assertFalse(self.workbench.busy)

    def test_internal_sample_requires_active_token(self):
        with self.assertRaises(BenchError) as error:
            self.workbench.sample("invalid", {})
        self.assertEqual(error.exception.status, 403)


@unittest.skipUnless(os.getenv("RUN_MONGO_TESTS") == "1", "Requires real MongoDB")
class WorkbenchMongoTests(WorkbenchSQLiteTests):
    # Inherits SQLite contract coverage; additional cross-database checks below.
    def setUp(self):
        super().setUp()
        for target in ("mongo_embedded", "mongo_referenced", "mongo_schema"):
            with self.workbench.fixtures.open(target) as store:
                store.insert(generate(100))

    def tearDown(self):
        client = self.workbench.fixtures.get_client()
        for target in ("mongo_embedded", "mongo_referenced", "mongo_schema"):
            client.drop_database(self.workbench.fixtures.namespace + "_" + target)
        super().tearDown()

    def test_all_presets_discard_and_equivalent_projection_join_aggregation(self):
        for target in ("mongo_embedded", "mongo_referenced", "mongo_schema"):
            for query in QUERIES:
                with self.subTest(target=target, query=query["id"]):
                    result = self.workbench.operation(target, query["id"])
                    self.assertFalse(result["committed"])
                    if query["id"] in ("find_sorted", "find_related", "aggregate"):
                        sql = self.workbench.operation("sqlite", query["id"])
                        self.assertEqual(result["rows"], sql["rows"])
                        self.assertEqual(result["preview"], sql["preview"])
                    if query["kind"] == "constraint":
                        self.assertEqual(result["expectedError"]["code"], 11000)
            with self.workbench.fixtures.open(target) as store:
                self.assertEqual(
                    sorted(store.find(), key=lambda r: r["id"]), generate(100)
                )

    def test_custom_mongo_copy_cleanup_and_commit(self):
        source = 'db.captures.updateOne({id: 1}, {$set: {nickname: "Custom"}})'
        for commit in (False, True):
            result = self.workbench.operation(
                "mongo_embedded", "custom", commit, {"mongo": source}
            )
            self.assertEqual(result["modified"], 1)
            with self.workbench.fixtures.open("mongo_embedded") as store:
                self.assertEqual(
                    store.find(identifier=1)[0]["nickname"] == "Custom", commit
                )
        query = "db.captures.find({}).sort({level:-1}).project({_id:0,id:1}).limit(2).toArray()"
        result = self.workbench.operation(
            "mongo_embedded", "custom", False, {"mongo": query}
        )
        self.assertEqual(result["rows"], 2)
        self.assertEqual(list(result["preview"][0]), ["id"])
        self.assertFalse(
            any(
                name.startswith(self.workbench.fixtures.namespace + "_tmp_")
                for name in self.workbench.fixtures.get_client().list_database_names()
            )
        )
