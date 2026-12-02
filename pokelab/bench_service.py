"""Benchmark workbench: individual jobs, isolated writes, k6 and request statistics.

Backs the /benchmark page (web/benchmark.js) through /api/benchmark/* in server.py.
Workbench.start runs one job at a time in a thread: insert, reset, indexes, a single
preset, custom editor code or a k6 suite. During a suite, k6 runs
benchmarks/workload.js, which calls Workbench.sample once per measured operation.
"""

from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime, timezone
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import uuid

import psycopg

from .bench_custom import Parser, editor_connection, execute_mongo, execute_sql
from .bench_fixtures import Fixtures, clear, index_enabled, maximum_id, set_index
from .bench_queries import BY_ID, QUERIES
from .bench_statistics import sample_statistics
from .benchmark import ROOT
from .domain import generate
from .stores import VARIANTS


class BenchError(Exception):
    """An error whose message is safe to show in the UI, with its HTTP status."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def targets(target):
    """Expand the UI's database selection into variant names."""
    if target == "all":
        return ["postgres", "mongo_embedded", "mongo_referenced"]
    if target == "both":
        return ["postgres", "mongo_embedded"]
    if target not in VARIANTS:
        raise ValueError("Unbekannte Datenbankauswahl.")
    return [target]


def editor_key(target):
    """Name the editor, and preset field, that holds the source for a variant."""
    if target == "postgres":
        return "sql"
    return "mongoRef" if target == "mongo_referenced" else "mongo"


def is_duplicate_key_error(target, exc):
    """Tell whether exc is the primary-key violation the duplicate_id preset expects."""
    if target == "postgres":
        return isinstance(exc, psycopg.errors.UniqueViolation)
    write_errors = (getattr(exc, "details", None) or {}).get("writeErrors", [])
    return getattr(exc, "code", None) == 11000 or any(
        e.get("code") == 11000 for e in write_errors
    )


def validate_request(data):
    """Check a job request from the UI and fill in defaults."""
    if not isinstance(data, dict):
        raise ValueError("JSON-Objekt erforderlich.")
    request = deepcopy(data)
    action = request.get("action")
    fields = {
        "insert": {"count", "seed"},
        "reset": {"confirm"},
        "indexes": {"enabled"},
        "query": {"queryId", "commit"},
        "custom": {"sql", "mongo", "mongoRef", "commit"},
        "suite": {"iterations", "vus", "indexes", "workload", "insertCount", "seed"},
    }
    if action not in fields or set(request) - (fields[action] | {"action", "target"}):
        raise ValueError("Unbekannte Aktion oder unerlaubte Felder.")
    request.setdefault("target", "all")
    selected = targets(request["target"])

    def integer(key, default, low, high):
        value = request.setdefault(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(
                f"{key}: ganze Zahl zwischen {low} und {high} erforderlich."
            )

    if action in ("insert", "suite"):
        integer("seed", 42, 0, 4294967295)
        key = "count" if action == "insert" else "insertCount"
        integer(key, 1000, 100, 100000)
        if request[key] not in (100, 1000, 100000):
            raise ValueError("Datensatzgröße: 100, 1.000 oder 100.000.")
    if action == "reset" and request.get("confirm") != "RESET BENCHMARK DATA":
        raise ValueError("Bestätigung zum Zurücksetzen fehlt.")
    if action == "indexes" and type(request.get("enabled")) is not bool:
        raise ValueError("enabled muss true oder false sein.")
    if action in ("query", "custom"):
        request.setdefault("commit", False)
        if type(request["commit"]) is not bool:
            raise ValueError("commit muss true oder false sein.")
    if action == "query" and request.get("queryId") not in BY_ID:
        raise ValueError("Unbekannte Abfrage.")
    if action == "custom":
        for target in selected:
            source = request.get(editor_key(target))
            if not isinstance(source, str) or not 1 <= len(source.strip()) <= 20000:
                raise ValueError(f"Editor für {target}: 1–20.000 Zeichen erforderlich.")
            if target != "postgres":
                Parser(source).parse()
    if action == "suite":
        integer("iterations", 5, 1, 100)
        integer("vus", 1, 1, 20)
        if request["vus"] > request["iterations"]:
            raise ValueError("Virtuelle Nutzer dürfen Iterationen nicht übersteigen.")
        request.setdefault("indexes", "both")
        request.setdefault("workload", "all")
        if request["indexes"] not in ("on", "off", "both") or request[
            "workload"
        ] not in ("all", "queries", "inserts"):
            raise ValueError("Ungültiger Indexmodus oder Workload.")
    return request


def milliseconds(start):
    return (time.perf_counter_ns() - start) / 1e6


def safe_json(value):
    """Convert BSON types such as ObjectId and datetime into plain JSON values."""
    try:
        from bson.json_util import dumps

        return json.loads(dumps(value))
    except ImportError:
        return value


class Workbench:
    """Run workbench jobs one at a time and keep the last 50 in history.json."""

    def __init__(self, root=None, namespace="pokelab_lab", gate=None):
        self.root = Path(root or ROOT / ".runtime/workbench")
        self.fixtures = Fixtures(self.root, namespace)
        self.gate = gate or threading.Lock()
        self.lock = threading.RLock()
        self.active = None
        self.session = None
        self.jobs = []
        self.history_file = self.root / "history.json"
        if self.history_file.exists():
            self.jobs = json.loads(self.history_file.read_text())[:50]
            # A job still marked running was interrupted by a server restart.
            for job in self.jobs:
                if job["status"] == "running":
                    job.update(
                        status="failed",
                        error="Server während des Laufs beendet.",
                        progress="Unterbrochen",
                    )

    @property
    def busy(self):
        return self.gate.locked()

    @property
    def k6(self):
        return shutil.which(os.getenv("K6_BIN", "k6"))

    def history(self, identifier=None):
        with self.lock:
            if identifier:
                found = next(
                    (job for job in self.jobs if job["id"] == identifier), None
                )
                if found is None:
                    raise BenchError("Lauf nicht gefunden.", 404)
                return deepcopy(found)
            return deepcopy(self.jobs)

    def state(self):
        with self.lock:
            active = (
                {key: self.active[key] for key in ("id", "status", "progress")}
                if self.active
                else None
            )
        return {
            "databases": self.fixtures.state(),
            "k6Available": bool(self.k6),
            "active": active,
            "busy": self.busy,
            "grafanaUrl": os.getenv("GRAFANA_URL", ""),
            "environment": "Lokal · PostgreSQL + MongoDB · isolierte Benchmark-Daten",
            "writeIsolation": "postgres-rollback-mongo-copy",
            "maxPreview": 25,
        }

    def persist(self):
        with self.lock:
            temporary = self.history_file.with_suffix(".tmp")
            temporary.write_text(json.dumps(safe_json(self.jobs), ensure_ascii=False))
            temporary.replace(self.history_file)

    def start(self, data, base_url):
        """Validate the request, take the gate and start the job thread."""
        request = validate_request(data)
        if request["action"] == "suite" and not self.k6:
            raise BenchError(
                "k6 nicht verfügbar. Mit nix-shell starten oder K6_BIN setzen.", 503
            )
        if not self.gate.acquire(blocking=False):
            raise BenchError(
                "Ein Benchmark oder eine Datenänderung läuft bereits.", 409
            )
        job = {
            "id": uuid.uuid4().hex,
            "action": request["action"],
            "status": "running",
            "startedAt": datetime.now(timezone.utc).isoformat(),
            "progress": "Startet …",
            "result": {
                "request": request,
                "operations": [],
                "writeIsolation": "postgres-rollback-mongo-copy",
            },
        }
        with self.lock:
            self.active = job
            self.jobs.insert(0, job)
            self.jobs = self.jobs[:50]
        try:
            self.persist()
            threading.Thread(
                target=self.worker, args=(job, request, base_url), daemon=True
            ).start()
        except Exception:
            with self.lock:
                self.active = None
                job.update(status="failed", error="Lauf konnte nicht gestartet werden.")
            self.gate.release()
            raise
        return self.history(job["id"])

    def worker(self, job, request, base_url):
        """Job thread: run, record the outcome and always release the gate."""
        started = time.perf_counter_ns()
        try:
            self.perform(job, request, base_url)
            with self.lock:
                job.update(status="completed", progress="Abgeschlossen")
        except Exception as exc:
            import traceback

            traceback.print_exc()
            with self.lock:
                # Only expose bounded messages; never expose credentials or connection strings.
                message = (
                    str(exc)[:1000]
                    if isinstance(exc, (ValueError, BenchError, psycopg.Error))
                    else type(exc).__name__ + ": siehe Serverprotokoll."
                )
                job.update(status="failed", error=message, progress="Fehlgeschlagen")
        finally:
            with self.lock:
                job.update(
                    durationMs=milliseconds(started),
                    finishedAt=datetime.now(timezone.utc).isoformat(),
                )
                self.active = None
            try:
                self.persist()
            finally:
                self.gate.release()

    def progress(self, job, text):
        with self.lock:
            job["progress"] = text

    def perform(self, job, request, base_url):
        """Execute a non-suite job on each selected target in turn."""
        action, selected = request["action"], targets(request["target"])
        if action == "suite":
            self.suite(job, request, selected, base_url)
            return
        batch, generation_ms = None, 0
        if action == "insert":
            maxima = []
            for target in selected:
                with self.fixtures.open(target) as store:
                    maxima.append(maximum_id(store))
            started = time.perf_counter_ns()
            batch = generate(
                request["count"], request["seed"], max(maxima, default=0) + 1
            )
            generation_ms = milliseconds(started)
        for target in selected:
            self.progress(job, f"{target}: {action}")
            if action in ("query", "custom"):
                result = self.operation(
                    target, request.get("queryId", "custom"), request["commit"], request
                )
            else:
                began = time.perf_counter_ns()
                with self.fixtures.open(target) as store:
                    start_db = time.perf_counter_ns()
                    if action == "reset":
                        clear(store)
                        rows = 0
                    elif action == "indexes":
                        set_index(store, request["enabled"])
                        rows = store.count()
                    else:
                        rows = store.insert(batch)
                    database_ms = milliseconds(start_db)
                    result = {
                        "database": target,
                        "queryId": action,
                        "rows": rows,
                        "databaseMs": database_ms,
                        "generationMs": generation_ms,
                        "totalMs": milliseconds(began) + generation_ms,
                        "committed": True,
                        "indexEnabled": index_enabled(store),
                        "preview": [],
                    }
            with self.lock:
                job["result"]["operations"].append(safe_json(result))
            self.persist()  # Successful earlier targets remain visible if a later target fails.

    def operation(self, target, query_id, commit=False, request=None, preview_limit=25):
        """Run one preset or editor query on one target and time its phases.

        databaseMs covers only the database call; totalMs also includes generation,
        copying Mongo fixtures or connecting the SQL editor (preparation) and dropping
        the copy or closing the connection again (cleanup).
        """
        request = request or {}
        began = time.perf_counter_ns()
        preset = BY_ID.get(query_id)
        insert = query_id == "insert"
        constraint = query_id == "duplicate_id"
        source = None
        parsed = None
        if not insert:
            key = editor_key(target)
            source = (
                preset.get(key, preset.get("mongo")) if preset else request.get(key)
            )
            if target != "postgres":
                parsed = Parser(source).parse()
        # Arbitrary SQL is always isolated unless explicitly committed; CTEs can write.
        write = (
            insert
            or constraint
            or (
                preset["kind"] == "write"
                if preset
                else target == "postgres" or parsed["write"]
            )
        )
        # Unconfirmed writes are discarded: PostgreSQL rolls them back, Mongo runs them
        # on a disposable copy.
        isolated = (write and not commit) or constraint
        postgres = target == "postgres"
        context = (
            self.fixtures.copy(target)
            if isolated and not postgres
            else self.fixtures.open(target)
        )
        batch, generation_ms = None, 0
        with context as store, ExitStack() as stack:
            if insert:
                start_generation = time.perf_counter_ns()
                batch = generate(
                    request.get("insertCount", 1000),
                    request.get("seed", 42),
                    maximum_id(store) + 1,
                )
                generation_ms = milliseconds(start_generation)
            if postgres and insert:
                stack.enter_context(
                    store.connection.transaction(force_rollback=isolated)
                )
            elif postgres:
                editor = stack.enter_context(editor_connection(store.schema))
            preparation_ms = milliseconds(began) - generation_ms
            indexed = index_enabled(store)
            before_count = store.count() if insert else None
            db_start = time.perf_counter_ns()
            try:
                if insert:
                    rows = store.insert(batch)
                    result = {"rows": rows, "preview": [], "modified": rows}
                elif postgres:
                    result = execute_sql(editor, source, not isolated, preview_limit)
                else:
                    import pymongo

                    with pymongo.timeout(120):
                        result = execute_mongo(store, parsed, preview_limit)
            except Exception as exc:
                if not (constraint and is_duplicate_key_error(target, exc)):
                    raise
                result = {
                    "rows": 0,
                    "modified": 0,
                    "preview": [],
                    "expectedError": {
                        "code": exc.sqlstate if postgres else 11000,
                        "message": "Doppelte Primärschlüssel wurden von der Datenbank abgelehnt.",
                    },
                }
            else:
                if constraint:
                    raise AssertionError("Datenbank hat doppelte IDs akzeptiert.")
            database_ms = milliseconds(db_start)
            if insert and store.count() != before_count + len(batch):
                raise AssertionError("Insert count mismatch")
            cleanup_started = time.perf_counter_ns()
        return {
            **result,
            "database": target,
            "queryId": query_id,
            "command": source,
            "databaseMs": database_ms,
            "generationMs": generation_ms,
            "preparationMs": preparation_ms,
            "cleanupMs": milliseconds(cleanup_started),
            "totalMs": milliseconds(began),
            "committed": bool(commit and not constraint),
            "isolated": isolated,
            "indexEnabled": indexed,
        }

    def suite(self, job, request, selected, base_url):
        """Run a k6 suite once per index mode and restore the original indexes after."""
        queries = [q["id"] for q in QUERIES if q["kind"] != "constraint"]
        operations = (["insert"] if request["workload"] != "queries" else []) + (
            queries if request["workload"] != "inserts" else []
        )
        original = {}
        with self.lock:
            job["result"].update(
                phases=[], originalIndexes=original, restoredIndexes={}
            )
        # Reads must benchmark actual fixtures, not a silently empty database.
        for target in selected:
            with self.fixtures.open(target) as store:
                enabled = index_enabled(store)
                with self.lock:
                    original[target] = enabled
                if request["workload"] != "inserts" and store.count() == 0:
                    raise ValueError(
                        f"{target} ist leer. Zuerst gemeinsame Testdaten einfügen."
                    )
        try:
            for indexed in (
                [False, True]
                if request["indexes"] == "both"
                else [request["indexes"] == "on"]
            ):
                self.suite_phase(job, request, selected, operations, indexed, base_url)
        finally:
            errors = []
            for target, enabled in original.items():
                try:
                    with self.fixtures.open(target) as store:
                        set_index(store, enabled)
                        restored = index_enabled(store)
                        with self.lock:
                            job["result"]["restoredIndexes"][target] = restored
                except Exception as exc:
                    errors.append(target + ": " + type(exc).__name__)
            if errors:
                raise BenchError(
                    "Index-Wiederherstellung fehlgeschlagen: " + ", ".join(errors)
                )

    def suite_phase(self, job, request, selected, operations, indexed, base_url):
        """Set the index mode, warm up, let k6 drive the samples and analyze them."""
        phase = {
            "indexed": indexed,
            "indexOperations": [],
            "results": [],
            "completed": 0,
            "expected": request["iterations"] * len(selected) * len(operations),
        }
        with self.lock:
            job["result"]["phases"].append(phase)
        for target in selected:
            with self.fixtures.open(target) as store:
                start = time.perf_counter_ns()
                set_index(store, indexed)
                with self.lock:
                    phase["indexOperations"].append(
                        {
                            "database": target,
                            "enabled": indexed,
                            "durationMs": milliseconds(start),
                        }
                    )
        start = time.perf_counter_ns()
        if "postgres" in selected:
            with self.fixtures.open("postgres") as store:
                store.connection.execute("ANALYZE captures,species,moves,capture_moves")
        with self.lock:
            phase["analyzeMs"] = milliseconds(start)
        self.progress(job, f"Index {'an' if indexed else 'aus'}: Warm-up")
        start = time.perf_counter_ns()
        for target in selected:
            for operation in operations:
                self.operation(target, operation, False, request, 0)
        with self.lock:
            phase["warmupMs"] = milliseconds(start)
        self.progress(
            job, f"k6 · Index {'an' if indexed else 'aus'} · 0 / {phase['expected']}"
        )
        # Workbench.sample accepts requests only for this session's token and each
        # target/operation/iteration only once.
        session = {
            "token": secrets.token_urlsafe(32),
            "request": request,
            "targets": selected,
            "operations": operations,
            "samples": [],
            "phase": phase,
            "job": job,
            "inflight": 0,
            "accepting": True,
            "condition": threading.Condition(self.lock),
            "seen": set(),
        }
        with self.lock:
            self.session = session
        try:
            self.run_k6(job, request, session, indexed, base_url)
        finally:
            with self.lock:
                session["accepting"] = False
                # Do not restore indexes/start another job while timed-out HTTP handlers still run.
                while session["inflight"]:
                    session["condition"].wait(timeout=1)
                self.session = None
                phase["samples"] = deepcopy(session["samples"])
            self.analyze(phase, selected, operations, request["vus"] == 1)
            self.persist()

    def run_k6(self, job, request, session, indexed, base_url):
        """Run benchmarks/workload.js and check that k6 made every expected request."""
        phase = session["phase"]
        with tempfile.TemporaryDirectory(prefix="pokelab-k6-") as directory:
            summary_path = Path(directory) / "summary.json"
            env = {
                **os.environ,
                "BASE_URL": base_url,
                "BENCHMARK_TOKEN": session["token"],
                "DATABASES": ",".join(session["targets"]),
                "OPERATIONS": ",".join(session["operations"]),
                "ITERATIONS": str(request["iterations"]),
                "VUS": str(request["vus"]),
                "SUMMARY_PATH": str(summary_path),
                "RUN_ID": job["id"],
                "INDEX_MODE": "on" if indexed else "off",
            }
            # With `just serve`, k6 also streams its metrics to InfluxDB for Grafana.
            if os.getenv("BENCHMARK_INFLUX_URL"):
                env.update(
                    K6_OUT="influxdb=" + os.environ["BENCHMARK_INFLUX_URL"],
                    K6_INFLUXDB_PUSH_INTERVAL="1s",
                )
            completed = subprocess.run(
                [self.k6, "run", "--quiet", str(ROOT / "benchmarks/workload.js")],
                env=env,
                capture_output=True,
                text=True,
                timeout=660,
            )
            with self.lock:
                phase["log"] = (completed.stdout + "\n" + completed.stderr)[-20000:]
                phase["exitCode"] = completed.returncode
                if summary_path.exists():
                    phase["summary"] = json.loads(summary_path.read_text())
        if completed.returncode:
            raise BenchError("k6 fehlgeschlagen. Siehe gespeichertes k6-Protokoll.")
        metrics = phase.get("summary", {}).get("metrics", {})
        actual = metrics.get("http_reqs", {}).get("values", {}).get("count")
        if actual != phase["expected"] or phase["completed"] != phase["expected"]:
            raise AssertionError("Unvollständige k6-Messreihe")

    def analyze(self, phase, selected, operations, confidence):
        """Compute statistics per target and operation from the phase's samples."""
        for target in selected:
            for operation in operations:
                values = [
                    s
                    for s in phase["samples"]
                    if s["database"] == target and s["queryId"] == operation
                ]
                analysis = {
                    field: sample_statistics([s[field] for s in values], confidence)
                    for field in (
                        "databaseMs",
                        "totalMs",
                        "generationMs",
                        "preparationMs",
                        "cleanupMs",
                    )
                }
                with self.lock:
                    phase["results"].append(
                        {"database": target, "queryId": operation, "analysis": analysis}
                    )

    def sample(self, token, data):
        """Measure one operation on behalf of k6 and record it in the active session."""
        with self.lock:
            session = self.session
            if (
                not session
                or not session["accepting"]
                or not isinstance(token, str)
                or not hmac.compare_digest(token, session["token"])
            ):
                raise BenchError("Keine aktive k6-Sitzung.", 403)
            if not isinstance(data, dict) or set(data) != {
                "database",
                "queryId",
                "iteration",
            }:
                raise ValueError("Ungültiger k6-Request.")
            target, operation, iteration = (
                data["database"],
                data["queryId"],
                data["iteration"],
            )
            if (
                target not in session["targets"]
                or operation not in session["operations"]
                or type(iteration) is not int
                or not 0 <= iteration < session["request"]["iterations"]
            ):
                raise ValueError("Nicht konfigurierte k6-Operation.")
            key = (target, operation, iteration)
            if key in session["seen"]:
                raise BenchError("Doppelte k6-Messung.", 409)
            session["seen"].add(key)
            session["inflight"] += 1
        try:
            result = self.operation(target, operation, False, session["request"], 0)
            with self.lock:
                session["samples"].append(
                    {key: value for key, value in result.items() if key != "command"}
                )
                session["phase"]["completed"] += 1
                session["job"]["progress"] = (
                    f"k6 · {session['phase']['completed']} / {session['phase']['expected']} · {target}"
                )
            return result
        finally:
            with self.lock:
                session["inflight"] -= 1
                session["condition"].notify_all()
