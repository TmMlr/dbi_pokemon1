"""Real k6 against an ephemeral HTTP server and dedicated database fixtures."""

import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import uuid

from pokelab.bench_fixtures import index_enabled, set_index
from pokelab.bench_service import Workbench
from pokelab.benchmark import fingerprint


@unittest.skipUnless(
    os.getenv("RUN_K6_TESTS") == "1", "Set RUN_K6_TESTS=1; requires MongoDB and k6"
)
class K6HTTPTests(unittest.TestCase):
    def setUp(self):
        from pokelab import server

        self.module = server
        self.original = server.WORKBENCH, server.BENCH_GATE
        self.temp = tempfile.TemporaryDirectory()
        self.workbench = Workbench(
            self.temp.name, "pokelab_k6test_" + uuid.uuid4().hex[:8]
        )
        server.WORKBENCH = self.workbench
        server.BENCH_GATE = self.workbench.gate

        class QuietHandler(server.Handler):
            def log_message(self, *args):
                pass

        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:" + str(self.httpd.server_port)
        self.selected = ["sqlite", "mongo_embedded", "mongo_referenced"]

    def tearDown(self):
        deadline = time.monotonic() + 180
        while self.workbench.busy and time.monotonic() < deadline:
            time.sleep(0.1)
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
        client = self.workbench.fixtures.client
        if client:
            for name in client.list_database_names():
                if name.startswith(self.workbench.fixtures.namespace + "_"):
                    client.drop_database(name)
        self.workbench.fixtures.close()
        self.module.WORKBENCH, self.module.BENCH_GATE = self.original
        self.temp.cleanup()

    def api(self, path, body=None):
        request = Request(
            self.base + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.loads(response.read())

    def wait(self, job):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            current = self.api("/api/benchmark/jobs/" + job["id"])[1]
            if current["status"] != "running":
                self.assertEqual(current["status"], "completed", current)
                return current
            time.sleep(0.15)
        self.fail("Benchmark timed out")

    def test_real_k6_index_comparison_concurrency_and_data_preservation(self):
        status, insert = self.api(
            "/api/benchmark/jobs",
            {"action": "insert", "target": "all", "count": 100, "seed": 42},
        )
        self.assertEqual(status, 202)
        self.wait(insert)
        before, indexes = {}, {}
        for target in self.selected:
            with self.workbench.fixtures.open(target) as store:
                self.assertEqual(store.count(), 100)
                before[target] = fingerprint(store.find())
                indexes[target] = target != "mongo_embedded"
                set_index(store, indexes[target])
        reports = []
        for vus, modes, workload in ((1, "both", "all"), (2, "off", "queries")):
            status, job = self.api(
                "/api/benchmark/jobs",
                {
                    "action": "suite",
                    "target": "all",
                    "indexes": modes,
                    "iterations": 2,
                    "vus": vus,
                    "workload": workload,
                    "insertCount": 100,
                    "seed": 42,
                },
            )
            self.assertEqual(status, 202)
            self.assertEqual(
                self.api(
                    "/api/benchmark/jobs",
                    {"action": "query", "target": "sqlite", "queryId": "find_all"},
                )[0],
                409,
            )
            self.assertEqual(
                self.api(
                    "/api/benchmark",
                    {"sizes": [100], "repeats": 1, "variants": ["sqlite"]},
                )[0],
                409,
            )
            self.assertEqual(
                self.api("/api/captures?variant=sqlite", {"nickname": "Blocked"})[0],
                409,
            )
            self.assertEqual(self.api("/api/benchmark/sample", {})[0], 403)
            completed = self.wait(job)
            reports.append(completed)
            self.assertEqual(completed["result"]["restoredIndexes"], indexes)
            for phase in completed["result"]["phases"]:
                self.assertEqual(phase["completed"], phase["expected"])
                self.assertEqual(len(phase["samples"]), phase["expected"])
                self.assertEqual(phase["exitCode"], 0)
                for row in phase["results"]:
                    self.assertEqual(row["analysis"]["databaseMs"]["n"], 2)
                    if vus == 1:
                        self.assertIsNotNone(
                            row["analysis"]["databaseMs"]["confidence95"]
                        )
                    else:
                        self.assertIsNone(row["analysis"]["databaseMs"]["confidence95"])
            for target in self.selected:
                with self.workbench.fixtures.open(target) as store:
                    self.assertEqual(fingerprint(store.find()), before[target])
                    self.assertEqual(index_enabled(store), indexes[target])
        Path("results/local-workbench-smoke.json").write_text(
            json.dumps(reports, indent=2)
        )

    def test_failed_warmup_restores_indexes(self):
        for target in self.selected:
            with self.workbench.fixtures.open(target) as store:
                set_index(store, True)
        original = self.workbench.operation

        def fail(*args, **kwargs):
            raise RuntimeError("Injected warmup failure")

        self.workbench.operation = fail
        job = {"result": {}}
        try:
            with self.assertRaises(RuntimeError):
                self.workbench.suite(
                    job,
                    {
                        "workload": "inserts",
                        "iterations": 1,
                        "vus": 1,
                        "indexes": "off",
                        "insertCount": 100,
                        "seed": 42,
                    },
                    self.selected,
                    self.base,
                )
        finally:
            self.workbench.operation = original
        self.assertEqual(
            job["result"]["restoredIndexes"], dict.fromkeys(self.selected, True)
        )
