"""Loopback-only teaching dashboard; not a production multi-user web service.

Routes, dispatched in Handler.dispatch:
- /, /benchmark, /battle, /slides and web/*: static files
- /api/captures: CRUD on the demo collection for the dashboard (web/app.js)
- /api/benchmark: the mandatory benchmark from benchmark.py, run in a thread
- /api/benchmark/*: the workbench in bench_service.py (web/benchmark.js and k6)
- /api/battle*: the database battle in battle.py (web/battle.js)
"""

import argparse
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import re
import threading
from urllib.parse import parse_qs, urlparse

from .benchmark import OPERATIONS, ROOT, run, save
from .domain import SPECIES, MOVES, REGIONS, generate, make_capture
from . import battle, models
from .stores import MongoStore, PostgresStore, VARIANTS, mongo_client
from .bench_service import Workbench, BenchError, safe_json
from .bench_queries import QUERIES

# DEMO_LOCK serializes dashboard CRUD. BENCH_GATE is held by any running benchmark
# or workbench job and blocks dashboard writes meanwhile.
DEMO_LOCK = threading.RLock()
JOB_LOCK = threading.Lock()
JOB = {"status": "idle"}
RESULTS = ROOT / "results"
RUN_NAME = re.compile(r"reference|latest|local-[\w-]+")


def result_runs():
    """List completed runs: the reference, the last CLI run, then dashboard runs."""
    runs = []
    for file in [
        RESULTS / "reference.json",
        RESULTS / "latest.json",
        *RESULTS.glob("local-*.json"),
    ]:
        try:
            data = json.loads(file.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("status") != "completed":
            continue
        runs.append(
            {
                "name": file.stem,
                "createdAt": data["created_at"],
                "sizes": data["config"]["sizes"],
                "repeats": data["config"]["repeats"],
                "variants": data["config"]["variants"],
                "measurements": len(data["rows"]),
            }
        )
    local = [r for r in runs if r["name"].startswith("local-")]
    local.sort(key=lambda r: r["createdAt"], reverse=True)
    return [r for r in runs if r not in local] + local


CLIENT = None
BENCH_GATE = threading.Lock()
WORKBENCH = Workbench(gate=BENCH_GATE)


def get_client():
    global CLIENT
    if CLIENT is None:
        CLIENT = mongo_client()
    return CLIENT


def demo_store(variant):
    """Open the dashboard's store for a variant, seeding 24 captures on first use."""
    if variant not in VARIANTS:
        raise ValueError("Unbekannte Variante.")
    if variant == "postgres":
        store = PostgresStore("pokelab_demo")
    else:
        store = MongoStore(get_client(), "pokelab_demo_" + variant, variant)
    if not store.has_schema():
        store.reset()
        store.insert(generate(24))
    return store


def next_id(store, count=1):
    """Reserve count consecutive capture IDs and return the first."""
    if store.name == "postgres":
        # All dashboard mutations run under DEMO_LOCK.
        return store.connection.execute(
            "SELECT COALESCE(MAX(id),0)+1 AS id FROM captures"
        ).fetchone()["id"]
    from pymongo import ReturnDocument

    # A counter document hands out IDs atomically; $max first catches up with
    # captures inserted by other means, such as the initial seed.
    maximum = store.collection.find_one(sort=[("_id", -1)])
    store.db.counters.update_one(
        {"_id": "capture"},
        {"$max": {"value": maximum["id"] if maximum else 0}},
        upsert=True,
    )
    counter = store.db.counters.find_one_and_update(
        {"_id": "capture"},
        {"$inc": {"value": count}},
        return_document=ReturnDocument.AFTER,
    )
    return counter["value"] - count + 1


def run_job(options):
    """Run the mandatory benchmark in the background and release BENCH_GATE afterwards."""

    def progress(event):
        with JOB_LOCK:
            JOB["progress"] = event

    try:
        result = run(
            options["sizes"], options["repeats"], options["variants"], progress=progress
        )
        # Dashboard runs are kept next to the reference instead of replacing it.
        save(result, RESULTS / ("local-" + result["run_id"] + ".json"))
        outcome = {"status": "completed", "run_id": result["run_id"]}
    except Exception as exc:
        # Do not echo connection strings or driver errors into browser responses.
        outcome = {
            "status": "failed",
            "error": f"Benchmark fehlgeschlagen ({type(exc).__name__}). Details im Server-Terminal.",
        }
        import traceback

        traceback.print_exc()
    # Release first, so a client that sees the final status can write again.
    BENCH_GATE.release()
    with JOB_LOCK:
        JOB.update(outcome)


class Handler(BaseHTTPRequestHandler):
    def send_json(self, value, status=200):
        body = json.dumps(safe_json(value), ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def dispatch(self, method):
        """Route a request; every error becomes a JSON response with a fitting status."""
        mutation_guard = False
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            payload = self.read_request(method)
            if payload is None:
                return
            if path.startswith("/api/benchmark/"):
                return self.handle_workbench(method, path, payload)
            if path == "/api/battle" or path.startswith("/api/battle/"):
                return self.send_json(
                    *battle.handle(method, path, payload, BENCH_GATE, get_client)
                )
            if path == "/api/health" and method == "GET":
                try:
                    get_client().admin.command("ping")
                    mongo = "online"
                except Exception:
                    mongo = "offline"
                try:
                    PostgresStore("pokelab_demo").close()
                    postgres = "online"
                except Exception:
                    postgres = "offline"
                return self.send_json({"postgres": postgres, "mongodb": mongo})
            if path == "/api/catalog" and method == "GET":
                return self.send_json(
                    {
                        "species": SPECIES,
                        "moves": MOVES,
                        "regions": REGIONS,
                        "variants": VARIANTS,
                    }
                )
            if path == "/api/models" and method == "GET":
                return self.send_json(models.describe())
            if path == "/api/runs" and method == "GET":
                return self.send_json(result_runs())
            if path == "/api/results" and method == "GET":
                # Without ?run= the reference is shown, or the last CLI run if absent.
                runs = [r["name"] for r in result_runs()]
                name = parse_qs(parsed.query).get("run", runs[:1] or [""])[0]
                if name not in runs:
                    return self.send_json(None)
                return self.send_json(
                    json.loads((RESULTS / (name + ".json")).read_text())
                )
            if path == "/api/benchmark" and method in ("GET", "POST"):
                return self.handle_benchmark(method, payload)
            if path == "/api/captures" or path.startswith("/api/captures/"):
                # Writes take BENCH_GATE so they cannot change data under a running benchmark.
                if method != "GET":
                    mutation_guard = BENCH_GATE.acquire(blocking=False)
                    if not mutation_guard:
                        return self.send_json(
                            {
                                "error": "Während eines Benchmarks sind Datenänderungen gesperrt."
                            },
                            409,
                        )
                return self.handle_captures(
                    method, path, parse_qs(parsed.query), payload
                )
            if method == "GET" and not path.startswith("/api/"):
                if self.serve_static(path):
                    return
            self.send_json({"error": "Nicht gefunden."}, 404)
        except BenchError as exc:
            self.send_json({"error": str(exc)}, exc.status)
        except (ValueError, TypeError, KeyError) as exc:
            self.send_json({"error": str(exc)}, 400)
        except Exception as exc:
            import traceback

            traceback.print_exc()
            self.send_json(
                {
                    "error": f"Datenbank nicht verfügbar oder Operation fehlgeschlagen ({type(exc).__name__}). MongoDB starten und erneut versuchen."
                },
                503,
            )
        finally:
            if mutation_guard:
                BENCH_GATE.release()

    def read_request(self, method):
        """Check host, origin and body; return the JSON payload or None after an error reply."""
        # Host and Origin checks stop DNS rebinding and cross-site requests from
        # reaching the loopback server.
        allowed = {
            f"127.0.0.1:{self.server.server_port}",
            f"localhost:{self.server.server_port}",
        }
        if self.headers.get("Host", "") not in allowed:
            return self.send_json({"error": "Unzulässiger Host."}, 403)
        if method == "GET":
            return {}
        origin = self.headers.get("Origin")
        if origin and origin not in {"http://" + h for h in allowed}:
            return self.send_json({"error": "Unzulässiger Origin."}, 403)
        if self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "application/json erforderlich."}, 415)
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 <= length <= 65536:
            return self.send_json({"error": "Request zu groß."}, 413)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("JSON-Objekt erforderlich.")
        return payload

    def handle_workbench(self, method, path, payload):
        """Serve the workbench API; /sample is called by k6, the rest by web/benchmark.js."""
        if method == "GET" and path == "/api/benchmark/catalog":
            return self.send_json({"queries": QUERIES, "variants": VARIANTS})
        if method == "GET" and path == "/api/benchmark/state":
            return self.send_json(WORKBENCH.state())
        if method == "GET" and path == "/api/benchmark/jobs":
            return self.send_json(WORKBENCH.history())
        if method == "GET" and path.startswith("/api/benchmark/jobs/"):
            return self.send_json(WORKBENCH.history(path.rsplit("/", 1)[-1]))
        if method == "POST" and path == "/api/benchmark/jobs":
            base_url = f"http://127.0.0.1:{self.server.server_port}"
            return self.send_json(WORKBENCH.start(payload, base_url), 202)
        if method == "POST" and path == "/api/benchmark/sample":
            token = self.headers.get("X-Benchmark-Token")
            return self.send_json(WORKBENCH.sample(token, payload))
        return self.send_json({"error": "Benchmark-Route nicht gefunden."}, 404)

    def handle_benchmark(self, method, payload):
        """GET polls the mandatory benchmark's progress; POST starts it."""
        if method == "GET":
            with JOB_LOCK:
                snapshot = deepcopy(JOB)
            return self.send_json(snapshot)
        sizes = payload.get("sizes", [100, 1000, 10000, 100000])
        repeats = payload.get("repeats", 3)
        variants = payload.get("variants", list(VARIANTS))
        if (
            not isinstance(sizes, list)
            or not 1 <= len(sizes) <= 4
            or any(type(n) is not int or not 10 <= n <= 100000 for n in sizes)
            or type(repeats) is not int
            or not 1 <= repeats <= 5
            or not isinstance(variants, list)
            or not variants
            or any(v not in VARIANTS for v in variants)
        ):
            raise ValueError("Ungültige Benchmark-Konfiguration.")
        with JOB_LOCK:
            if not BENCH_GATE.acquire(blocking=False):
                return self.send_json({"error": "Ein Benchmark läuft bereits."}, 409)
            JOB.clear()
            total = len(sizes) * repeats * len(set(variants)) * len(OPERATIONS)
            JOB.update(status="running", progress={"done": 0, "total": total})
            options = {"sizes": sizes, "repeats": repeats, "variants": variants}
            threading.Thread(target=run_job, args=(options,), daemon=True).start()
        return self.send_json({"status": "running"}, 202)

    def handle_captures(self, method, path, query, payload):
        """Dashboard CRUD on the demo store of the variant chosen in the UI."""
        variant = query.get("variant", ["mongo_embedded"])[0]
        with DEMO_LOCK:
            store = demo_store(variant)
            try:
                if path == "/api/captures" and method == "GET":
                    return self.send_json(
                        {
                            "items": store.find(
                                filtered=query.get("filtered") == ["true"],
                                sort=True,
                                limit=100,
                            ),
                            "total": store.count(),
                        }
                    )
                if path == "/api/captures/seed" and method == "POST":
                    start = next_id(store, 24)
                    store.insert(generate(24, seed=start, start_id=start))
                    return self.send_json({"inserted": 24}, 201)
                if path == "/api/captures" and method == "POST":
                    record = make_capture(payload, next_id(store))
                    store.insert([record])
                    return self.send_json(record, 201)
                identifier = int(path.rsplit("/", 1)[-1])
                existing = store.find(identifier=identifier)
                if not existing:
                    return self.send_json({"error": "Eintrag nicht gefunden."}, 404)
                if method == "GET":
                    return self.send_json(existing[0])
                if method == "PUT":
                    record = make_capture(payload, identifier)
                    record.update(
                        favorite=existing[0]["favorite"],
                        reviewed=existing[0]["reviewed"],
                    )
                    store.replace(record)
                    return self.send_json(record)
                if method == "DELETE":
                    store.delete_one(identifier)
                    return self.send_json({"deleted": 1})
                return self.send_json({"error": "Nicht gefunden."}, 404)
            finally:
                store.close()

    def serve_static(self, path):
        """Serve a file from web/ or the latest results; return False if none matches."""
        mapping = {
            "/": ROOT / "web/index.html",
            "/benchmark": ROOT / "web/benchmark.html",
            "/battle": ROOT / "web/battle.html",
            "/slides": ROOT / "web/slides.html",
            "/slides.html": ROOT / "web/slides.html",
        }
        target = mapping.get(path)
        if target is None:
            target = (ROOT / "web" / path.lstrip("/")).resolve()
            if not target.is_relative_to(ROOT / "web"):
                return False
        name = re.fullmatch(r"/results/(.+)\.(json|csv)", path)
        if name and RUN_NAME.fullmatch(name[1]):
            target = RESULTS / path.removeprefix("/results/")
        if not target.is_file():
            return False
        body = target.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type",
            mimetypes.guess_type(target)[0] or "application/octet-stream",
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)
        return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"PokéLab: http://127.0.0.1:{args.port} | Präsentation: /slides", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if CLIENT:
            CLIENT.close()
        WORKBENCH.fixtures.close()


if __name__ == "__main__":
    main()
