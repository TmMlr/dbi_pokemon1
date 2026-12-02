compose := "podman compose"
db_tests := "RUN_POSTGRES_TESTS=1 RUN_MONGO_TESTS=1 RUN_HTTP_TESTS=1 RUN_K6_TESTS=1"

# Start MongoDB and PostgreSQL and wait until they accept connections
db:
    {{ compose }} up -d --wait mongo postgres

# Start InfluxDB and Grafana (http://127.0.0.1:3001) for live k6 metrics
monitoring:
    {{ compose }} --profile monitoring up -d --wait

# Stop all containers; volumes are kept
down:
    {{ compose }} --profile monitoring down

# Serve the dashboard, benchmark lab and slides on http://127.0.0.1:8000
serve:
    BENCHMARK_INFLUX_URL=http://127.0.0.1:8086/pokelab_benchmarks GRAFANA_URL=http://127.0.0.1:3001/d/pokelab-benchmarks python -m pokelab.server

# Run the tests that need neither databases nor a server
test:
    python -m unittest discover -s tests

# Run all tests; needs `just db` and `just serve`
test-all:
    {{ db_tests }} python -m unittest discover -s tests

# Quick benchmark of all variants with 100 captures
bench:
    python -m pokelab.benchmark --sizes 100 --repeats 1 --output results/local-smoke.json

# Full reference benchmark; replaces results/reference.* and the slide data
bench-full:
    python -m pokelab.benchmark --repeats 10 --output results/reference.json
    python scripts/embed_results.py results/reference.json

# Drive the dashboard, lab and slides in Chromium; needs `just db` and `just serve`
# Chromium's socket path exceeds the Unix limit under nix-shell's long TMPDIR.
browser-check:
    TMPDIR=/tmp python scripts/browser_check.py
    TMPDIR=/tmp python scripts/browser_workbench.py

# Format Python and the web frontend
fmt:
    ruff format pokelab scripts tests
    prettier --write web benchmarks
