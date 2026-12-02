// Benchmark workbench at /benchmark. Every request goes to /api/benchmark/*,
// handled by pokelab/bench_service.py.

const $ = (selector) => document.querySelector(selector);
const names = {
  postgres: "PostgreSQL",
  mongo_embedded: "MongoDB Embedded",
  mongo_referenced: "MongoDB Referenced",
  mongo_indexed: "MongoDB + Index",
  mongo_schema: "MongoDB + Schema",
};
const colors = {
  postgres: "sql",
  mongo_embedded: "embedded",
  mongo_referenced: "referenced",
  mongo_indexed: "indexed",
  mongo_schema: "schema",
};
const labels = {
  insert: "Testdaten einfügen",
  reset: "Testdaten zurücksetzen",
  indexes: "Index ändern",
  query: "Einzelabfrage",
  custom: "Eigene Abfrage",
  suite: "k6-Suite",
};
const escape = (text) =>
  String(text ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const number = (n) =>
  Number.isFinite(n)
    ? new Intl.NumberFormat("de-AT", { maximumFractionDigits: 3 }).format(n)
    : "—";
const duration = (n) => `${number(n)} ms`;
let catalog = [],
  jobs = [],
  selectedJob = null,
  timer = null,
  k6Available = false;
let metric = "databaseMs",
  statistic = "mean";
const metricNames = {
  databaseMs: "Datenbankoperation",
  totalMs: "Gesamte Operation",
  generationMs: "Datengenerierung",
  preparationMs: "Vorbereitung / Kopie",
  cleanupMs: "Aufräumen",
};
const statNames = {
  mean: "Mittelwert",
  median: "Median",
  p95: "p95",
  p99: "p99",
  min: "Minimum",
  max: "Maximum",
};

// GET when body is undefined, otherwise POST the body as JSON.
async function api(path, body) {
  const response = await fetch(
    "/api/benchmark/" + path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Anfrage fehlgeschlagen.");
  return data;
}

function showError(error) {
  $("#lab-error").textContent = error.message || String(error);
  $("#lab-error").hidden = false;
}

function guard(fn) {
  return async (...args) => {
    try {
      $("#lab-error").hidden = true;
      await fn(...args);
    } catch (error) {
      showError(error);
    }
  };
}

// Disable every job button while a job runs; only one job runs at a time.
function busy(value) {
  document
    .querySelectorAll("[data-action]")
    .forEach((button) => (button.disabled = value));
  $("#start-suite").disabled = value || !k6Available;
}

// Fill every database selector with the same options.
const targetOptions =
  '<option value="all">Alle drei</option><option value="both">SQL + Embedded</option>' +
  Object.entries(names)
    .map(([v, n]) => `<option value="${v}">${n}</option>`)
    .join("");
document
  .querySelectorAll("[data-target]")
  .forEach((select) => (select.innerHTML = targetOptions));

// Fixture overview: counts and index state per database, k6 and Grafana links.
function renderState(state) {
  k6Available = state.k6Available;
  $("#k6-status").textContent = k6Available
    ? "K6 BEREIT"
    : "K6 NICHT INSTALLIERT";
  $("#lab-state").innerHTML = Object.entries(state.databases)
    .map(
      ([target, value]) =>
        `<tr><td>${names[target]}</td>${value.online ? `<td>${number(value.counts.captures)}</td><td>${number(value.counts.species)}</td><td>${number(value.counts.moves)}</td><td>${value.indexed ? "Aktiv" : "Aus"}</td>` : `<td colspan="4" class="lab-state-error">Nicht erreichbar: ${escape(value.error)}</td>`}</tr>`,
    )
    .join("");
  busy(state.busy);
  if (/^https?:\/\//.test(state.grafanaUrl)) {
    $("#grafana").href = state.grafanaUrl;
    $("#grafana").hidden = false;
  }
}

// Job history and job details, including the k6 suite's comparison charts.
function renderHistory() {
  $("#lab-history").innerHTML = jobs.length
    ? jobs
        .map(
          (job) =>
            `<tr><td>${escape(new Date(job.startedAt).toLocaleString("de-AT"))}</td><td>${labels[job.action] || escape(job.action)}</td><td>${escape(names[job.result.request.target] || job.result.request.target)}</td><td>${escape(job.status)}</td><td>${duration(job.durationMs)}</td><td><button class="button" data-job="${job.id}">Ansehen</button></td></tr>`,
        )
        .join("")
    : '<tr><td class="empty-history" colspan="6">Noch keine Läufe.</td></tr>';
}

function operationTitle(id) {
  return id === "insert"
    ? "Insert"
    : catalog.find((q) => q.id === id)?.title || id;
}

function statsTable(phase) {
  return `<details class="stats-detail"><summary>Streuung und Intervalle</summary><p class="comparison-warning">${selectedJob?.result.request.vus > 1 ? "Bei parallelen VUs werden keine Konfidenzintervalle ausgewiesen." : "95%-t-Intervalle schätzen den Mittelwert innerhalb dieses Laufs; sie beweisen keine allgemeine Überlegenheit."}</p><div class="table-scroll"><table><thead><tr><th>Operation / Datenbank</th><th>n</th><th>Mittel</th><th>SD</th><th>CV</th><th>95%-Intervall</th></tr></thead><tbody>${phase.results
    .map((row) => {
      const s = row.analysis[metric];
      return `<tr><td>${escape(operationTitle(row.queryId))} · ${names[row.database]}</td><td>${s.n}</td><td>${duration(s.mean)}</td><td>${duration(s.standardDeviation)}</td><td>${number(s.coefficientOfVariation)} %</td><td>${s.confidence95 ? `${number(s.confidence95.lower)} … ${number(s.confidence95.upper)} ms` : "—"}</td></tr>`;
    })
    .join("")}</tbody></table></div></details>`;
}

function comparison(phase) {
  const operations = [...new Set(phase.results.map((row) => row.queryId))];
  return operations
    .map((op) => {
      const rows = phase.results
        .filter((row) => row.queryId === op)
        .map((row) => ({ ...row, value: row.analysis[metric][statistic] }))
        .filter((r) => r.value !== null);
      const max = Math.max(...rows.map((r) => r.value), 0.001),
        ordered = [...rows].sort((a, b) => a.value - b.value);
      const fastest = ordered[0],
        slowest = ordered.at(-1);
      return `<article class="operation-comparison"><h4>${escape(operationTitle(op))}</h4>${rows.map((row) => `<div class="lab-bar"><span>${names[row.database]}</span><div class="bar-track"><div class="bar-fill ${colors[row.database]}" style="width:${(100 * row.value) / max}%"></div></div><strong>${duration(row.value)}</strong></div>`).join("")}${ordered.length > 1 ? `<p>Schnellste: <strong>${names[fastest.database]}</strong>, ${fastest.value ? number(slowest.value / fastest.value) : "—"}× schneller als die langsamste.</p>` : ""}</article>`;
    })
    .join("");
}

function indexComparison(phases) {
  const off = phases.find((p) => !p.indexed),
    on = phases.find((p) => p.indexed);
  if (!off?.results.length || !on?.results.length) return "";
  return `<details class="stats-detail"><summary>Indexeffekt</summary><div class="table-scroll"><table><thead><tr><th>Datenbank / Operation</th><th>Ohne Index</th><th>Mit Index</th><th>Mit / ohne</th></tr></thead><tbody>${off.results
    .map((row) => {
      const other = on.results.find(
        (x) => x.database === row.database && x.queryId === row.queryId,
      );
      const before = row.analysis[metric][statistic],
        after = other?.analysis[metric][statistic];
      return `<tr><td>${names[row.database]} · ${escape(operationTitle(row.queryId))}</td><td>${duration(before)}</td><td>${duration(after)}</td><td>${before && after != null ? number(after / before) + "×" : "—"}</td></tr>`;
    })
    .join("")}</tbody></table></div></details>`;
}

function renderJob(job) {
  selectedJob = job;
  $("#lab-job").hidden = false;
  $("#lab-job").dataset.jobId = job.id;
  $("#lab-job-title").textContent = labels[job.action] || job.action;
  $("#lab-job-status").textContent = job.status.toUpperCase();
  $("#lab-job-progress").textContent =
    job.progress +
    (job.durationMs !== undefined ? " · " + duration(job.durationMs) : "");
  let html = job.error ? `<p class="error-box">${escape(job.error)}</p>` : "";
  for (const result of job.result.operations || []) {
    html += `<article class="job-operation"><h3>${names[result.database]} · ${escape(operationTitle(result.queryId))}</h3><p>${number(result.rows)} Treffer / Zeilen · DB: <strong>${duration(result.databaseMs)}</strong> · Gesamt: ${duration(result.totalMs)} · ${result.committed ? "Änderungen gespeichert." : result.isolated ? "Änderungen verworfen." : "Leseoperation."}${result.modified != null ? " Geändert: " + number(result.modified) + "." : ""}</p>`;
    if (result.expectedError)
      html += `<p>Erwartete Datenbankablehnung: <strong>${escape(result.expectedError.code)}</strong> · ${escape(result.expectedError.message)}</p>`;
    if (result.preparationMs !== undefined)
      html += `<p>Vorbereitung ${duration(result.preparationMs)} · Generierung ${duration(result.generationMs)} · Cleanup ${duration(result.cleanupMs)} · Index ${result.indexEnabled ? "an" : "aus"}</p>`;
    if (result.preview?.length)
      html += `<details><summary>Ergebnisvorschau · maximal 25 Zeilen</summary><pre>${escape(JSON.stringify(result.preview, null, 2))}</pre></details>`;
    if (result.command)
      html += `<details><summary>Ausgeführte Abfrage</summary><pre>${escape(result.command)}</pre></details>`;
    html += "</article>";
  }
  const phases = job.result.phases || [];
  if (phases.length) {
    html += `<div class="comparison-controls"><label>Zeitmaß<select id="comparison-metric">${Object.entries(
      metricNames,
    )
      .map(
        ([key, title]) =>
          `<option value="${key}" ${key === metric ? "selected" : ""}>${title}</option>`,
      )
      .join(
        "",
      )}</select></label><label>Statistik<select id="comparison-stat">${Object.entries(
      statNames,
    )
      .map(
        ([key, title]) =>
          `<option value="${key}" ${key === statistic ? "selected" : ""}>${title}</option>`,
      )
      .join(
        "",
      )}</select></label></div><p class="comparison-warning">DB-Zeit: Abfrage bis zum vollständigen Ergebnis. Gesamt: zusätzlich Vorbereitung und Aufräumen.</p>`;
    for (const phase of phases) {
      html += `<section class="lab-phase"><h3>${phase.indexed ? "Mit" : "Ohne"} Zusatzindex</h3><p class="muted">${phase.completed} / ${phase.expected} Messungen</p>`;
      if (phase.results.length) html += comparison(phase) + statsTable(phase);
      if (phase.summary)
        html += `<details class="stats-detail"><summary>k6-Zusammenfassung</summary><pre>${escape(JSON.stringify(phase.summary, null, 2))}</pre></details>`;
      if (phase.log)
        html += `<details class="stats-detail"><summary>k6-Protokoll</summary><pre>${escape(phase.log)}</pre></details>`;
      html += "</section>";
    }
    html += indexComparison(phases);
    if (Object.keys(job.result.restoredIndexes || {}).length)
      html += `<p class="muted">Index zurückgesetzt: ${Object.entries(
        job.result.restoredIndexes,
      )
        .map(([target, on]) => names[target] + ": " + (on ? "an" : "aus"))
        .join(" · ")}</p>`;
  }
  $("#lab-job-result").innerHTML = html;
}

// GET state and jobs; keep polling every second while a job runs.
async function refresh() {
  const [state, history] = await Promise.all([api("state"), api("jobs")]);
  renderState(state);
  jobs = history;
  renderHistory();
  if (selectedJob) {
    const fresh = jobs.find((j) => j.id === selectedJob.id);
    if (fresh) renderJob(fresh);
  } else if (state.active) {
    const job = jobs.find((j) => j.id === state.active.id);
    if (job) renderJob(job);
  }
  clearTimeout(timer);
  // State and history are fetched concurrently, so the history can still show
  // a job as running after the state already reports idle; poll until both agree.
  if (state.busy || selectedJob?.status === "running")
    timer = setTimeout(() => guard(refresh)(), 1000);
}

// POST jobs starts a job; its details then appear below the forms.
async function start(request) {
  busy(true);
  try {
    const job = await api("jobs", request);
    renderJob(job);
    $("#lab-job").scrollIntoView({
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth",
      block: "start",
    });
    await refresh();
  } catch (error) {
    await refresh().catch(() => busy(false));
    throw error;
  }
}

function formValues(form) {
  return Object.fromEntries(new FormData(form));
}

// Fixture batch: append generated captures to the selected databases.
$("#fixture-form").addEventListener(
  "submit",
  guard(async (event) => {
    event.preventDefault();
    const values = formValues(event.target);
    await start({
      action: "insert",
      target: values.target,
      count: Number(values.count),
      seed: Number(values.seed),
    });
  }),
);

// k6 suite: the server runs benchmarks/workload.js with these settings.
$("#suite-form").addEventListener(
  "submit",
  guard(async (event) => {
    event.preventDefault();
    const values = formValues(event.target);
    await start({
      action: "suite",
      ...values,
      insertCount: Number(values.insertCount),
      seed: Number(values.seed),
      iterations: Number(values.iterations),
      vus: Number(values.vus),
    });
  }),
);

// Index and reset buttons act on the database chosen next to them.
$("#index-on").onclick = guard(() =>
  start({ action: "indexes", target: $("#index-target").value, enabled: true }),
);
$("#index-off").onclick = guard(() =>
  start({
    action: "indexes",
    target: $("#index-target").value,
    enabled: false,
  }),
);
$("#reset-lab").onclick = guard(async () => {
  if (confirm("Ausgewählte Testdaten löschen? Die Sammlung bleibt erhalten."))
    await start({
      action: "reset",
      target: $("#index-target").value,
      confirm: "RESET BENCHMARK DATA",
    });
});

// GET jobs/<id> shows an earlier job.
$("#lab-history").onclick = guard(async (event) => {
  const button = event.target.closest("[data-job]");
  if (!button) return;
  renderJob(await api("jobs/" + button.dataset.job));
  $("#lab-job").scrollIntoView({ block: "start" });
});
$("#lab-job-result").onchange = (event) => {
  if (event.target.id === "comparison-metric") metric = event.target.value;
  if (event.target.id === "comparison-stat") statistic = event.target.value;
  renderJob(selectedJob);
};
$("#refresh-lab").onclick = guard(refresh);

// Export the whole job history, including raw samples, as JSON.
$("#download-history").onclick = guard(async () => {
  const history = await api("jobs");
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(history, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download =
    "pokelab-workbench-" +
    new Date().toISOString().replaceAll(":", "-") +
    ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});

// Startup: GET catalog for operation titles, then load the state.
guard(async () => {
  catalog = (await api("catalog")).queries;
  await refresh();
})();
