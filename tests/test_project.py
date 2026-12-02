import os
import unittest
import uuid

from pokelab.benchmark import run, schema_checks
from pokelab.domain import aggregate, generate, make_capture, matches, project
from pokelab.stores import MongoStore, PostgresStore, mongo_client, VARIANTS


class DomainTests(unittest.TestCase):
    def test_seed_reproducibility_and_scaling(self):
        self.assertEqual(generate(10), generate(100)[:10])
        rows = generate(100000)
        self.assertEqual(len({r["id"] for r in rows}), 100000)
        self.assertTrue(all(len(r["moves"]) == 4 for r in rows))

    def test_input_validation(self):
        for value in (0, 101, True, 2.5, "5"):
            with self.assertRaises(ValueError):
                make_capture({"nickname": "Pika", "level": value}, 1)
        for moves in ([1, 1], [], [99], [True]):
            with self.assertRaises(ValueError):
                make_capture({"nickname": "Pika", "move_ids": moves}, 1)
        self.assertEqual(make_capture({"nickname": " Pika "}, 1)["nickname"], "Pika")

    def test_invalid_benchmark_config(self):
        for options in (
            {"sizes": [9]},
            {"sizes": [100001]},
            {"repeats": 0},
            {"variants": ["bad"]},
        ):
            with self.assertRaises(ValueError):
                run(**options)


@unittest.skipUnless(
    os.getenv("RUN_POSTGRES_TESTS") == "1",
    "Set RUN_POSTGRES_TESTS=1 for real PostgreSQL integration",
)
class PostgresTests(unittest.TestCase):
    def setUp(self):
        self.store = PostgresStore("pokelab_test_" + uuid.uuid4().hex[:8])
        self.store.reset()

    def tearDown(self):
        self.store.drop()
        self.store.close()

    def test_roundtrip_relationships_projection_aggregation_and_cascade(self):
        records = generate(100)
        self.store.insert(records)
        self.assertEqual(self.store.find(), records)
        expected = sorted(
            [project(r) for r in records if matches(r)],
            key=lambda r: (-r["level"], r["id"]),
        )
        self.assertEqual(self.store.find(True, True, True), expected)
        self.assertEqual(self.store.aggregate(), aggregate(records))
        self.assertEqual(self.store.find(limit=3), records[:3])
        self.assertEqual(self.store.find(identifier=42), [records[41]])
        deleted = self.store.delete()
        relations = self.store.connection.execute(
            "SELECT COUNT(*) AS count FROM capture_moves"
        ).fetchone()["count"]
        self.assertEqual(relations, (100 - deleted) * 4)

    def test_foreign_key_and_write_rollback(self):
        records = generate(10)
        records[-1]["moves"][0]["id"] = 9999
        import psycopg

        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.store.insert(records)
        self.assertEqual(self.store.count(), 0)

    def test_benchmark_has_all_operations_and_verified_repetitions(self):
        result = run([10, 100], 2, ["postgres"])
        self.assertEqual(len(result["rows"]), 36)
        self.assertTrue(all(r["verified"] for r in result["rows"]))


@unittest.skipUnless(
    os.getenv("RUN_MONGO_TESTS") == "1",
    "Set RUN_MONGO_TESTS=1 for real MongoDB integration",
)
class MongoIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = mongo_client()

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def test_all_variants_crud_parity(self):
        result = run([10, 100], 1, VARIANTS)
        self.assertEqual(len(result["rows"]), 90)
        self.assertEqual(len(result["schema_checks"]), 8)

    def test_schema_rejects_bad_inserts_and_updates_and_index_is_used(self):
        database = "pokelab_test_" + uuid.uuid4().hex
        try:
            store = MongoStore(self.client, database, "mongo_schema")
            store.reset()
            self.assertEqual(len(schema_checks(store, generate(1)[0])), 8)
            store = MongoStore(self.client, database, "mongo_indexed")
            store.reset()
            store.insert(generate(1000))
            plan = str(store.explain())
            self.assertIn("IXSCAN", plan)
            self.assertIn("region_level_id", plan)
        finally:
            self.client.drop_database(database)


if __name__ == "__main__":
    unittest.main()
