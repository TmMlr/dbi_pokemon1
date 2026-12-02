// k6 workload for the workbench suite, started by bench_service.Workbench.run_k6.
// Each iteration asks the server to measure every operation on every database;
// the server times the database call and k6 records those timings as metrics.

import http from "k6/http";
import { check } from "k6";
import exec from "k6/execution";
import { Trend, Counter, Rate } from "k6/metrics";

// Custom metrics, streamed to InfluxDB when K6_OUT is set, feed the Grafana panels.
const database = new Trend("pokelab_database_ms", true);
const operation = new Trend("pokelab_operation_ms", true);
const generation = new Trend("pokelab_generation_ms", true);
const preparation = new Trend("pokelab_preparation_ms", true);
const cleanup = new Trend("pokelab_cleanup_ms", true);
const requests = new Counter("pokelab_requests");
const success = new Rate("pokelab_success");
const databases = __ENV.DATABASES.split(",");
const operations = __ENV.OPERATIONS.split(",");

// shared-iterations splits exactly ITERATIONS iterations across VUS virtual users.
export const options = {
  scenarios: {
    workload: {
      executor: "shared-iterations",
      iterations: Number(__ENV.ITERATIONS),
      vus: Number(__ENV.VUS),
      maxDuration: "10m",
      gracefulStop: "10s",
    },
  },
  summaryTrendStats: ["avg", "min", "med", "max", "p(95)", "p(99)"],
  thresholds: { http_req_failed: ["rate==0"], checks: ["rate==1"] },
  tags: { run_id: __ENV.RUN_ID, index_mode: __ENV.INDEX_MODE },
};

export default function () {
  for (const target of databases) {
    for (const queryId of operations) {
      const tags = { database: target, operation: queryId };
      const response = http.post(
        `${__ENV.BASE_URL}/api/benchmark/sample`,
        JSON.stringify({
          database: target,
          queryId,
          iteration: exec.scenario.iterationInTest,
        }),
        {
          headers: {
            "Content-Type": "application/json",
            "X-Benchmark-Token": __ENV.BENCHMARK_TOKEN,
          },
          tags,
          timeout: "120s",
        },
      );
      const ok = check(response, {
        "operation succeeded": (r) => r.status === 200,
      });
      requests.add(1, tags);
      success.add(ok, tags);
      if (ok) {
        const value = response.json();
        database.add(value.databaseMs, tags);
        operation.add(value.totalMs, tags);
        generation.add(value.generationMs, tags);
        preparation.add(value.preparationMs, tags);
        cleanup.add(value.cleanupMs, tags);
      }
    }
  }
}

// Write the full summary to the file the server reads after the run.
export function handleSummary(data) {
  return {
    [__ENV.SUMMARY_PATH]: JSON.stringify(data),
    stdout: "PokéLab k6 run completed.\n",
  };
}
