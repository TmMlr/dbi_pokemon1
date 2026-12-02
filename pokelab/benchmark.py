"""Sequential, verified CRUD experiment; timing includes complete DTO materialization.

This is the mandatory benchmark (insert, four finds, aggregate, two updates, delete)
behind `just bench`, `just bench-full` and the dashboard's run button. Every timed
result is checked against an independent expectation from domain.py, so a fast but
wrong variant fails instead of winning. scripts/embed_results.py puts the saved
results into the slides.
"""

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import sqlite3
import statistics
import tempfile
from time import perf_counter_ns
import uuid

from .domain import aggregate, generate, matches, project
from .stores import MongoStore, SQLiteStore, VARIANTS, mongo_client

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = (
    "insert",
    "find_all",
    "find_filter",
    "find_projection",
    "find_sorted",
    "aggregate",
    "update_filter",
    "update_all",
    "delete_filter",
)


def fingerprint(value, ordered=False):
    """Hash a result; unordered results are sorted first so only content counts."""
    if isinstance(value, list) and value and not ordered:
        value = sorted(value, key=lambda x: x.get("id", x.get("type", "")))
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def schema_checks(store, sample):
    """Bypass API validation deliberately: the real database must reject these."""
    from pymongo.errors import WriteError

    cases = []
    mutations = {
        "missing_nickname": lambda d: d.pop("nickname"),
        "wrong_level_type": lambda d: d.update(level="high"),
        "level_out_of_range": lambda d: d.update(level=101),
        "invalid_region": lambda d: d.update(region="Atlantis"),
        "empty_moves": lambda d: d.update(moves=[]),
        "nested_negative_power": lambda d: d["moves"][0].update(power=-1),
        "unexpected_field": lambda d: d.update(surprise=True),
    }
    for offset, (name, mutate) in enumerate(mutations.items()):
        doc = deepcopy(sample)
        doc["id"] = doc["_id"] = 1_000_001 + offset
        mutate(doc)
        try:
            store.collection.insert_one(doc)
        except WriteError as exc:
            if exc.code != 121:
                raise
            cases.append({"case": name, "rejected": True, "code": exc.code})
        else:
            raise AssertionError(f"Schema accepted invalid case: {name}")
    # Also validate an invalid update to an existing, valid document.
    doc = {"_id": 2_000_000, **deepcopy(sample), "id": 2_000_000}
    store.collection.insert_one(doc)
    try:
        try:
            store.collection.update_one({"_id": doc["_id"]}, {"$set": {"level": 0}})
        except WriteError as exc:
            if exc.code != 121:
                raise
            cases.append({"case": "invalid_update", "rejected": True, "code": exc.code})
        else:
            raise AssertionError("Schema accepted invalid update")
    finally:
        store.collection.delete_one({"_id": doc["_id"]})
    return cases


def summarize(rows):
    """Aggregate the timings per size, variant and operation (median, p95 by nearest rank)."""
    summary = []
    keys = sorted({(r["size"], r["variant"], r["operation"]) for r in rows})
    for size, variant, operation in keys:
        samples = sorted(
            r["ms"]
            for r in rows
            if (r["size"], r["variant"], r["operation"]) == (size, variant, operation)
        )
        summary.append(
            {
                "size": size,
                "variant": variant,
                "operation": operation,
                "samples": len(samples),
                "median_ms": statistics.median(samples),
                "min_ms": min(samples),
                "max_ms": max(samples),
                "p95_ms": samples[math.ceil(0.95 * len(samples)) - 1],
            }
        )
    return summary


def expected_results(records):
    """Compute every operation's correct result in Python, independent of the stores."""
    selected = [r for r in records if matches(r)]
    projected = [project(r) for r in selected]
    return {
        "insert": len(records),
        "find_all": records,
        "find_filter": selected,
        "find_projection": projected,
        "find_sorted": sorted(projected, key=lambda r: (-r["level"], r["id"])),
        "aggregate": aggregate(records),
        "update_filter": len(selected),
        "update_all": len(records),
        "delete_filter": len(selected),
    }


def expected_state(records, operation):
    """Return the collection contents a store must hold after the given mutation."""
    state = deepcopy(records)
    for record in state:
        record["favorite"] = matches(record)
        record["reviewed"] = operation != "update_filter"
    if operation == "delete_filter":
        state = [r for r in state if not matches(r)]
    return state


def store_operations(store, records):
    """Map each operation name to the store call it times, in execution order."""
    return {
        "insert": lambda: store.insert(records),
        "find_all": lambda: store.find(),
        "find_filter": lambda: store.find(filtered=True),
        "find_projection": lambda: store.find(filtered=True, projection=True),
        "find_sorted": lambda: store.find(filtered=True, projection=True, sort=True),
        "aggregate": store.aggregate,
        "update_filter": lambda: store.update(True),
        "update_all": lambda: store.update(False),
        "delete_filter": store.delete,
    }


def measure_variant(store, records, expected_hashes, plans):
    """Run all operations on one fresh store; yield (operation, ms, value, digest)."""
    store.reset()
    for operation, action in store_operations(store, records).items():
        # One untimed warm-up run per read, so all variants are measured with warm caches.
        if operation.startswith("find") or operation == "aggregate":
            action()
        # Only the operation itself is timed; verification below is not.
        started = perf_counter_ns()
        value = action()
        elapsed = (perf_counter_ns() - started) / 1_000_000
        digest = fingerprint(value, operation == "find_sorted")
        if digest != expected_hashes[operation]:
            raise AssertionError(f"Result mismatch: {store.name}/{operation}")
        if operation == "insert":
            if fingerprint(store.find()) != expected_hashes["find_all"]:
                raise AssertionError("Inserted state mismatch")
            if plans is not None:
                plans.append(store.explain())
        if operation in ("update_filter", "update_all", "delete_filter"):
            state = expected_state(records, operation)
            if fingerprint(store.find()) != fingerprint(state):
                raise AssertionError(f"State mismatch after {operation}")
        yield operation, elapsed, value, digest


def run(
    sizes=(100, 1000, 100000), repeats=3, variants=VARIANTS, seed=42, progress=None
):
    """Benchmark every variant at every size; return rows, summary, plans and environment."""
    if not sizes or any(type(n) is not int or not 10 <= n <= 100000 for n in sizes):
        raise ValueError("sizes must be between 10 and 100000")
    if type(repeats) is not int or not 1 <= repeats <= 20:
        raise ValueError("repeats must be between 1 and 20")
    if not variants or any(v not in VARIANTS for v in variants):
        raise ValueError("Unknown variant")
    variants = list(dict.fromkeys(variants))
    client = mongo_client() if any(v != "sqlite" for v in variants) else None
    run_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-"
        + uuid.uuid4().hex[:8]
    )
    result = {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "config": {
            "sizes": list(sizes),
            "repeats": repeats,
            "variants": variants,
            "seed": seed,
            "batch_size_mongo": 1000,
            "read_warmups": 1,
            "filter": {"region": "Kanto", "minimum_level": 50},
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "sqlite": sqlite3.sqlite_version,
            "sqlite_durability": "WAL / synchronous=FULL / foreign_keys=ON",
            "mongo_durability": "w=1 / j=true (standalone, no multi-document transaction)",
            "transport": "SQLite in-process; MongoDB via configured URI (default loopback)",
            "cache": "warm reads; OS/DB caches not flushed; validation also warms caches",
        },
        "rows": [],
        "plans": [],
        "schema_checks": [],
        "execution_order": [],
    }
    if client:
        import pymongo

        result["environment"].update(
            mongodb=client.server_info()["version"], pymongo=pymongo.version
        )
    done, total = 0, len(sizes) * repeats * len(variants) * len(OPERATIONS)
    try:
        with tempfile.TemporaryDirectory(prefix="pokelab-") as temp:
            for size in sizes:
                records = generate(size, seed)
                expected_hashes = {
                    op: fingerprint(value, op == "find_sorted")
                    for op, value in expected_results(records).items()
                }
                for repetition in range(repeats):
                    order = variants.copy()
                    # A reproducible shuffle per repetition spreads warm-up and drift over all variants.
                    random.Random(seed + size + repetition).shuffle(order)
                    result["execution_order"].append(
                        {"size": size, "repetition": repetition + 1, "variants": order}
                    )
                    for variant in order:
                        # Every run gets a fresh, uniquely named database that is dropped afterwards.
                        database = "pokelab_bench_" + uuid.uuid4().hex
                        store = (
                            SQLiteStore(Path(temp) / (database + ".sqlite"))
                            if variant == "sqlite"
                            else MongoStore(client, database, variant)
                        )
                        plans = []
                        try:
                            for operation, elapsed, value, digest in measure_variant(
                                store,
                                records,
                                expected_hashes,
                                plans if repetition == 0 else None,
                            ):
                                result["rows"].append(
                                    {
                                        "variant": variant,
                                        "size": size,
                                        "repetition": repetition + 1,
                                        "operation": operation,
                                        "ms": elapsed,
                                        "count": len(value)
                                        if isinstance(value, list)
                                        else value,
                                        "verified": True,
                                        "sha256": digest,
                                    }
                                )
                                done += 1
                                if progress:
                                    progress(
                                        {
                                            "done": done,
                                            "total": total,
                                            "variant": variant,
                                            "size": size,
                                            "operation": operation,
                                        }
                                    )
                            result["plans"] += [
                                {"variant": variant, "size": size, "plan": plan}
                                for plan in plans
                            ]
                            if (
                                variant == "mongo_schema"
                                and repetition == 0
                                and size == sizes[0]
                            ):
                                result["schema_checks"] = schema_checks(
                                    store, records[0]
                                )
                        finally:
                            store.close()
                            if variant != "sqlite":
                                client.drop_database(database)
        result["summary"] = summarize(result["rows"])
        result["status"] = "completed"
        return result
    finally:
        if client:
            client.close()


def save(result, destination):
    """Write the result as JSON plus a CSV of the raw rows next to it."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(destination)
    with destination.with_suffix(".csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(result["rows"][0]))
        writer.writeheader()
        writer.writerows(result["rows"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 100000])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--variants", nargs="+", choices=VARIANTS, default=list(VARIANTS)
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "latest.json")
    args = parser.parse_args()

    def report(event):
        print(
            f"[{event['done']:3}/{event['total']}] {event['variant']:18} n={event['size']:6} {event['operation']}",
            flush=True,
        )

    result = run(args.sizes, args.repeats, args.variants, args.seed, report)
    save(result, args.output)
    print(f"Verified {len(result['rows'])} measurements. Saved: {args.output}")


if __name__ == "__main__":
    main()
