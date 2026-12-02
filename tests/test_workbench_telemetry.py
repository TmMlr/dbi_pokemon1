"""Transport-only test: real k6, a synthetic query endpoint and an Influx HTTP receiver."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from pokelab.benchmark import ROOT


@unittest.skipUnless(
    os.getenv("RUN_K6_TESTS") == "1", "Requires the real k6 executable"
)
class TelemetryTests(unittest.TestCase):
    def test_metrics_stream_before_run_finishes(self):
        writes = []
        finished = threading.Event()

        class Receiver(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path.startswith("/write"):
                    import gzip

                    if self.headers.get("Content-Encoding") == "gzip":
                        body = gzip.decompress(body)
                    writes.append((body, finished.is_set()))
                    self.send_response(204)
                    self.end_headers()
                    return
                time.sleep(0.2)
                payload = json.dumps(
                    {
                        "databaseMs": 1,
                        "totalMs": 2,
                        "generationMs": 0,
                        "preparationMs": 0.5,
                        "cleanupMs": 0.5,
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with tempfile.TemporaryDirectory() as temp:
                env = {
                    **os.environ,
                    "BASE_URL": base,
                    "BENCHMARK_TOKEN": "transport-test",
                    "DATABASES": "postgres",
                    "OPERATIONS": "find_all",
                    "ITERATIONS": "10",
                    "VUS": "1",
                    "SUMMARY_PATH": str(Path(temp) / "summary.json"),
                    "RUN_ID": "transport-test",
                    "INDEX_MODE": "off",
                    "K6_OUT": "influxdb=" + base + "/pokelab_benchmarks",
                    "K6_INFLUXDB_PUSH_INTERVAL": "200ms",
                }
                result = subprocess.run(
                    [
                        shutil.which(os.getenv("K6_BIN", "k6")),
                        "run",
                        "--quiet",
                        str(ROOT / "benchmarks/workload.js"),
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                finished.set()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(
                    any(
                        b"pokelab_database_ms" in body and not done
                        for body, done in writes
                    ),
                    writes,
                )
                self.assertTrue(
                    any(b"run_id=transport-test" in body for body, _ in writes)
                )
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
