"""Loopback-only teaching dashboard; not a production multi-user web service."""

import argparse
from copy import deepcopy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import threading
from urllib.parse import parse_qs, urlparse
import uuid

from .benchmark import ROOT, run, save
from .domain import SPECIES, MOVES, REGIONS, generate, make_capture
from .stores import MongoStore, SQLiteStore, VARIANTS, mongo_client
from .bench_service import Workbench, BenchError, safe_json
from .bench_queries import QUERIES

DEMO_LOCK = threading.RLock()
JOB_LOCK = threading.Lock()
JOB = {"status": "idle"}
CLIENT = None
RUNTIME = ROOT / ".runtime"
BENCH_GATE = threading.Lock()
WORKBENCH = Workbench(gate=BENCH_GATE)


def get_client():
    global CLIENT
    if CLIENT is None:
        CLIENT = mongo_client()
    return CLIENT


def demo_store(variant):
    if variant not in VARIANTS:
        raise ValueError("Unbekannte Variante.")
    if variant == "sqlite":
        RUNTIME.mkdir(exist_ok=True)
        store = SQLiteStore(RUNTIME / "demo.sqlite")
        exists = store.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='captures'"
        ).fetchone()
    else:
        store = MongoStore(get_client(), "pokelab_demo_" + variant, variant)
        exists = "captures" in store.db.list_collection_names()
    if not exists:
        store.reset()
        store.insert(generate(24))
    return store


def next_id(store, count=1):
    if store.name == "sqlite":
        # All dashboard mutations run under DEMO_LOCK.
        return store.connection.execute(
            "SELECT COALESCE(MAX(id),0)+1 FROM captures"
        ).fetchone()[0]
    from pymongo import ReturnDocument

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


def replace_capture(store, record):
    if store.name == "sqlite":
        with store.connection:
            store.connection.execute(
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
            store.connection.execute(
                "DELETE FROM capture_moves WHERE capture_id=?", (record["id"],)
            )
            store.connection.executemany(
                "INSERT INTO capture_moves VALUES (?,?)",
                [(record["id"], m["id"]) for m in record["moves"]],
            )
    else:
        doc = {"_id": record["id"], **record}
        if store.referenced:
            doc["species_id"] = doc.pop("species")["id"]
            doc["move_ids"] = [m["id"] for m in doc.pop("moves")]
        store.collection.replace_one({"_id": record["id"]}, doc)


def run_job(options):
    def progress(event):
        with JOB_LOCK:
            JOB["progress"] = event

    try:
        result = run(
            options["sizes"], options["repeats"], options["variants"], progress=progress
        )
        save(result, ROOT / "results" / "latest.json")
        save(result, ROOT / "results" / ("local-" + result["run_id"] + ".json"))
        with JOB_LOCK:
            JOB.update(status="completed", run_id=result["run_id"])
    except Exception as exc:
        with JOB_LOCK:
            # Do not echo connection strings or driver errors into browser responses.
            JOB.update(
                status="failed",
                error=f"Benchmark fehlgeschlagen ({type(exc).__name__}). Details im Server-Terminal.",
            )
        import traceback

        traceback.print_exc()
    finally:
        BENCH_GATE.release()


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
        mutation_guard = False
        try:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            payload = {}
            # Prevent cross-site mutations / DNS rebinding against this local demo.
            host = self.headers.get("Host", "")
            allowed = {
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            }
            if host not in allowed:
                return self.send_json({"error": "Unzulässiger Host."}, 403)
            if method != "GET":
                origin = self.headers.get("Origin")
                if origin and origin not in {"http://" + h for h in allowed}:
                    return self.send_json({"error": "Unzulässiger Origin."}, 403)
                if self.headers.get_content_type() != "application/json":
                    return self.send_json(
                        {"error": "application/json erforderlich."}, 415
                    )
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 65536:
                    return self.send_json({"error": "Request zu groß."}, 413)
                payload = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("JSON-Objekt erforderlich.")
            if path.startswith("/api/benchmark/"):
                if method == "GET" and path == "/api/benchmark/catalog":
                    return self.send_json({"queries": QUERIES, "variants": VARIANTS})
                if method == "GET" and path == "/api/benchmark/state":
                    return self.send_json(WORKBENCH.state())
                if method == "GET" and path == "/api/benchmark/jobs":
                    return self.send_json(WORKBENCH.history())
                if method == "GET" and path.startswith("/api/benchmark/jobs/"):
                    return self.send_json(WORKBENCH.history(path.rsplit("/", 1)[-1]))
                if method == "POST" and path == "/api/benchmark/jobs":
                    return self.send_json(
                        WORKBENCH.start(
                            payload, f"http://127.0.0.1:{self.server.server_port}"
                        ),
                        202,
                    )
                if method == "POST" and path == "/api/benchmark/sample":
                    return self.send_json(
                        WORKBENCH.sample(self.headers.get("X-Benchmark-Token"), payload)
                    )
                return self.send_json({"error": "Benchmark-Route nicht gefunden."}, 404)
            if path == "/api/health" and method == "GET":
                try:
                    get_client().admin.command("ping")
                    mongo = "online"
                except Exception:
                    mongo = "offline"
                return self.send_json({"sqlite": "online", "mongodb": mongo})
            if path == "/api/catalog" and method == "GET":
                return self.send_json(
                    {
                        "species": SPECIES,
                        "moves": MOVES,
                        "regions": REGIONS,
                        "variants": VARIANTS,
                    }
                )
            if path == "/api/results" and method == "GET":
                target = ROOT / "results" / "latest.json"
                return self.send_json(
                    json.loads(target.read_text()) if target.exists() else None
                )
            if path == "/api/benchmark":
                if method == "GET":
                    with JOB_LOCK:
                        snapshot = deepcopy(JOB)
                    return self.send_json(snapshot)
                if method == "POST":
                    sizes = payload.get("sizes", [100, 1000, 100000])
                    repeats = payload.get("repeats", 3)
                    variants = payload.get("variants", list(VARIANTS))
                    if (
                        not isinstance(sizes, list)
                        or not 1 <= len(sizes) <= 3
                        or any(
                            type(n) is not int or not 10 <= n <= 100000 for n in sizes
                        )
                        or type(repeats) is not int
                        or not 1 <= repeats <= 5
                        or not isinstance(variants, list)
                        or not variants
                        or any(v not in VARIANTS for v in variants)
                    ):
                        raise ValueError("Ungültige Benchmark-Konfiguration.")
                    with JOB_LOCK:
                        if not BENCH_GATE.acquire(blocking=False):
                            return self.send_json(
                                {"error": "Ein Benchmark läuft bereits."}, 409
                            )
                        JOB.clear()
                        JOB.update(
                            status="running",
                            progress={
                                "done": 0,
                                "total": len(sizes) * repeats * len(set(variants)) * 9,
                            },
                        )
                        threading.Thread(
                            target=run_job,
                            args=(
                                {
                                    "sizes": sizes,
                                    "repeats": repeats,
                                    "variants": variants,
                                },
                            ),
                            daemon=True,
                        ).start()
                    return self.send_json({"status": "running"}, 202)
            if path == "/api/captures" or path.startswith("/api/captures/"):
                variant = query.get("variant", ["mongo_embedded"])[0]
                if method != "GET":
                    mutation_guard = BENCH_GATE.acquire(blocking=False)
                    if not mutation_guard:
                        return self.send_json(
                            {
                                "error": "Während eines Benchmarks sind Datenänderungen gesperrt."
                            },
                            409,
                        )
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
                            return self.send_json(
                                {"error": "Eintrag nicht gefunden."}, 404
                            )
                        if method == "GET":
                            return self.send_json(existing[0])
                        if method == "PUT":
                            record = make_capture(payload, identifier)
                            record.update(
                                favorite=existing[0]["favorite"],
                                reviewed=existing[0]["reviewed"],
                            )
                            replace_capture(store, record)
                            return self.send_json(record)
                        if method == "DELETE":
                            if variant == "sqlite":
                                with store.connection:
                                    store.connection.execute(
                                        "DELETE FROM captures WHERE id=?", (identifier,)
                                    )
                            else:
                                store.collection.delete_one({"_id": identifier})
                            return self.send_json({"deleted": 1})
                    finally:
                        store.close()
            if method == "GET" and not path.startswith("/api/"):
                mapping = {
                    "/": ROOT / "web/index.html",
                    "/benchmark": ROOT / "web/benchmark.html",
                    "/slides": ROOT / "web/slides.html",
                    "/slides.html": ROOT / "web/slides.html",
                }
                target = mapping.get(path)
                if target is None:
                    target = (ROOT / "web" / path.lstrip("/")).resolve()
                    if not target.is_relative_to(ROOT / "web"):
                        return self.send_json({"error": "Nicht gefunden."}, 404)
                if path in ("/results/latest.json", "/results/latest.csv"):
                    target = ROOT / path.lstrip("/")
                if target.is_file():
                    body = target.read_bytes()
                    self.send_response(200)
                    self.send_header(
                        "Content-Type",
                        mimetypes.guess_type(target)[0] or "application/octet-stream",
                    )
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    self.wfile.write(body)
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
