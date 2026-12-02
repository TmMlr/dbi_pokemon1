// Dashboard at /: runs the mandatory benchmark and manages the capture
// collection. Routes are served by pokelab/server.py.

const $ = (selector) => document.querySelector(selector);
const variants = [
  "postgres",
  "mongo_embedded",
  "mongo_indexed",
  "mongo_schema",
  "mongo_referenced",
];
const names = {
  postgres: "PostgreSQL",
  mongo_embedded: "MongoDB Embedded",
  mongo_indexed: "MongoDB + Index",
  mongo_schema: "MongoDB + Schema",
  mongo_referenced: "MongoDB Referenced",
};
const colors = ["sql", "embedded", "indexed", "schema", "referenced"];
const operations = {
  insert: "Insert · alle",
  find_all: "Find · ohne Filter",
  find_filter: "Find · mit Filter",
  find_projection: "Find · Filter + Projektion",
  find_sorted: "Find · Filter + Projektion + Sort",
  aggregate: "Aggregation · nach Typ",
  update_filter: "Update · mit Filter",
  update_all: "Update · ohne Filter",
  delete_filter: "Delete · mit Filter",
};
const format = (number) =>
  new Intl.NumberFormat("de-AT", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(number);
const escapeHTML = (text) =>
  String(text).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
let result = null,
  captures = [],
  toastTimer,
  pollRequest = 0,
  collectionRequest = 0,
  selectedOperation = "insert",
  selectedCapture;

// Send a JSON request and throw the server's error message on failure.
async function api(path, method = "GET", body) {
  const response = await fetch(path, {
    method,
    headers: method === "GET" ? {} : { "Content-Type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "Anfrage fehlgeschlagen.");
  return value;
}

function toast(message, error = false) {
  clearTimeout(toastTimer);
  $("#toast").textContent = message;
  $("#toast").className = "toast" + (error ? " error" : "");
  $("#toast").hidden = false;
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 6000);
}

// Wrap an async handler so its errors appear as a toast.
function guard(fn) {
  return async (...args) => {
    try {
      await fn(...args);
    } catch (error) {
      toast(error.message, true);
    }
  };
}

// Mandatory benchmark: table and growth chart of the selected run.

function renderResults() {
  const size = Number($("#chart-size").value),
    operation = selectedOperation;
  // Each row marks its fastest variant and shows the others as a factor of it.
  $("#result-table").innerHTML = Object.entries(operations)
    .map(([op, label]) => {
      const cells = variants.map((v) =>
        result?.summary.find(
          (r) => r.variant === v && r.operation === op && r.size === size,
        ),
      );
      const best = Math.min(...cells.filter(Boolean).map((r) => r.median_ms));
      return `<tr data-operation="${op}" class="${op === operation ? "selected" : ""}"><td>${label}</td>${cells
        .map((r) =>
          !r
            ? '<td class="missing">—</td>'
            : r.median_ms === best
              ? `<td class="best">${format(r.median_ms)}</td>`
              : `<td>${format(r.median_ms)}<small>×${format(r.median_ms / best)}</small></td>`,
        )
        .join("")}</tr>`;
    })
    .join("");
  renderQuery(operation);
  $("#growth-title").textContent = operations[operation];
  renderGrowth(operation);
}

// Medians of one operation as [size, ms] per variant, for one run.
function mediansOf(run, operation, variant) {
  return (run?.summary || [])
    .filter((r) => r.variant === variant && r.operation === operation)
    .map((r) => [r.size, r.median_ms])
    .sort((a, b) => a[0] - b[0]);
}

// Measured exponent k in t ∝ n^k between the two largest sizes, where the
// fixed cost per call matters least: 1 means linear, 0 constant, 2 quadratic.
function exponent(points) {
  if (points.length < 2) return null;
  const [[n1, t1], [n2, t2]] = points.slice(-2);
  return Math.log(t2 / t1) / Math.log(n2 / n1);
}

function growthLabel(k) {
  if (k < 0.3) return "≈ konstant";
  if (k < 0.8) return "unter linear";
  if (k < 1.2) return "≈ linear";
  if (k < 1.8) return "über linear";
  return "≈ quadratisch";
}

// Linear axes: lines are the selected run, hollow dots every other run.
// Per capture divides each time by the dataset size, so a flat or falling
// line means the cost per capture does not grow.
let perItem = false;
$("#per-item").addEventListener("change", (event) => {
  perItem = event.target.checked;
  renderGrowth(selectedOperation);
});

function renderGrowth(operation) {
  const scale = (n, ms) => (perItem ? (ms * 1000) / n : ms);
  const unit = perItem ? "µs/Fang" : "ms";
  const pointsOf = (run, v) =>
    mediansOf(run, operation, v).map(([n, ms]) => [n, scale(n, ms)]);
  const medians = variants.map((v) => mediansOf(result, operation, v));
  const lines = variants.map((v) => pointsOf(result, v));
  const others = allResults
    .filter((run) => run && run.run_id !== result?.run_id)
    .flatMap((run) =>
      variants.flatMap((v, i) => pointsOf(run, v).map(([n, ms]) => [n, ms, i])),
    );
  // The axis follows the medians; outlier repetitions are clipped at the top.
  const all = [...lines.flat(), ...others];
  if (!all.length) {
    $("#growth-chart").innerHTML = '<p class="empty">Noch keine Messung.</p>';
    $("#growth-table").innerHTML = "";
    return;
  }

  const tick = (max) => {
    const step = 10 ** Math.floor(Math.log10(max / 4));
    return [1, 2, 5, 10].map((m) => m * step).find((s) => max / s <= 5);
  };
  const W = 560,
    H = 260,
    L = 70,
    R = 30,
    T = 12,
    B = 28;
  // Total time uses a linear x axis, so linear growth is a straight line.
  // Per capture, the small sizes matter, so x is logarithmic over whole decades.
  const ns = all.map(([n]) => n);
  const lo = Math.floor(Math.log10(Math.min(...ns))),
    hi = Math.max(Math.ceil(Math.log10(Math.max(...ns))), lo + 1);
  const maxMs = Math.max(...all.map(([, ms]) => ms)) * 1.15;
  const yStep = tick(maxMs);
  const top = yStep * Math.ceil(maxMs / yStep);
  const xStep = tick(Math.max(...ns));
  const right = xStep * Math.ceil(Math.max(...ns) / xStep);
  const x = (n) =>
    L + (perItem ? (Math.log10(n) - lo) / (hi - lo) : n / right) * (W - L - R);
  const y = (ms) => T + (1 - ms / top) * (H - T - B);

  let svg = "";
  const spread = {};
  for (let v = 0; v <= top + 1e-9; v += yStep)
    svg += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${v.toLocaleString("de-AT")} ${perItem ? "µs" : "ms"}</text>`;
  const xTicks = perItem
    ? Array.from({ length: hi - lo + 1 }, (_, e) => 10 ** (lo + e))
    : Array.from({ length: right / xStep + 1 }, (_, k) => k * xStep);
  for (const n of xTicks) {
    svg += `<text x="${x(n)}" y="${H - 8}" text-anchor="middle">${n.toLocaleString("de-AT")}</text>`;
  }
  for (const run of allResults)
    if (run && run.run_id !== result?.run_id)
      variants.forEach((v, i) => {
        const points = pointsOf(run, v);
        if (points.length > 1)
          svg += `<polyline class="other" style="--c:var(--${colors[i]})" points="${points.map(([n, ms]) => `${x(n)},${y(ms)}`).join(" ")}"/>`;
      });
  for (const [n, ms, i] of others)
    svg += `<circle class="other" cx="${x(n)}" cy="${y(ms)}" r="3.5" style="--c:var(--${colors[i]})"><title>${names[variants[i]]}, anderer Lauf: ${format(ms)} ${unit}</title></circle>`;
  // Vertical bars span the repetitions without outliers: values beyond
  // 1.5 interquartile ranges from the quartiles (Tukey) are left out.
  for (const r of result?.rows || [])
    if (r.operation === operation) {
      const key = r.size + r.variant;
      spread[key] ??= { n: r.size, i: variants.indexOf(r.variant), ms: [] };
      spread[key].ms.push(scale(r.size, r.ms));
    }
  for (const entry of Object.values(spread)) {
    const sorted = entry.ms.sort((a, b) => a - b);
    const quantile = (q) => sorted[Math.round(q * (sorted.length - 1))];
    const iqr = quantile(0.75) - quantile(0.25);
    const kept = sorted.filter(
      (ms) =>
        ms >= quantile(0.25) - 1.5 * iqr && ms <= quantile(0.75) + 1.5 * iqr,
    );
    entry.lo = kept[0];
    entry.hi = kept.at(-1);
  }
  for (const { n, i, lo, hi } of Object.values(spread))
    svg += `<line class="range" x1="${x(n)}" x2="${x(n)}" y1="${y(lo)}" y2="${y(Math.min(hi, top))}" style="--c:var(--${colors[i]})"><title>${names[variants[i]]}: ${format(lo)}–${format(hi)} ${unit}</title></line>`;
  lines.forEach((points, i) => {
    if (!points.length) return;
    svg += `<polyline class="series" style="--c:var(--${colors[i]})" points="${points.map(([n, ms]) => `${x(n)},${y(ms)}`).join(" ")}"/>`;
    svg += points
      .map(
        ([n, ms]) =>
          `<circle class="own" cx="${x(n)}" cy="${y(ms)}" r="4" style="--c:var(--${colors[i]})"><title>${names[variants[i]]}, ${n.toLocaleString("de-AT")} Fänge: ${format(ms)} ${unit}</title></circle>`,
      )
      .join("");
  });
  $("#growth-chart").innerHTML =
    `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Laufzeit nach Datenmenge: ${operations[operation]}">${svg}</svg>`;

  $("#growth-table").innerHTML = variants
    .map((v, i) => {
      const points = medians[i];
      const k = exponent(points);
      if (k === null) return "";
      const [, t1] = points.at(-2),
        [, t2] = points.at(-1);
      return `<tr><td><i class="swatch ${colors[i]}"></i>${names[v]}</td><td>${format(t1)} → ${format(t2)} ms</td><td><strong>${format(k)}</strong> · ${growthLabel(k)}</td></tr>`;
    })
    .join("");
}

function renderQuery(operation) {
  const query = models?.queries[operation];
  $("#query-title").textContent = operations[operation];
  for (const model of ["postgres", "embedded", "referenced"])
    $("#query-" + model).textContent = query ? query[model] : "…";
}
$("#result-table").addEventListener("click", (event) => {
  const row = event.target.closest("tr[data-operation]");
  if (!row) return;
  selectedOperation = row.dataset.operation;
  renderResults();
});

// GET /api/results returns the latest saved run, or null before the first one.
// GET /api/runs lists the reference, the last CLI run and every dashboard
// run; GET /api/results?run=<name> loads one of them.
let runs = [],
  allResults = [];

function runLabel(run) {
  const kind =
    run.name === "reference"
      ? "Referenz"
      : run.name === "latest"
        ? "CLI-Lauf"
        : "Live";
  const date = new Date(run.createdAt).toLocaleString("de-AT", {
    dateStyle: "short",
    timeStyle: "short",
  });
  const sizes =
    run.sizes.length === 4
      ? ""
      : " · " + run.sizes.map((n) => n.toLocaleString("de-AT")).join(" / ");
  return `${kind} · ${date} · ${run.repeats}×${sizes}`;
}

async function loadRuns(select) {
  runs = await api("/api/runs");
  $("#run-select").innerHTML = runs
    .map((r) => `<option value="${r.name}">${escapeHTML(runLabel(r))}</option>`)
    .join("");
  if (select && runs.some((r) => r.name === select))
    $("#run-select").value = select;
  // The growth chart combines the medians of every run.
  allResults = await Promise.all(
    runs.map((r) => api("/api/results?run=" + encodeURIComponent(r.name))),
  );
}

async function loadResults() {
  const name = $("#run-select").value;
  result = name
    ? await api("/api/results?run=" + encodeURIComponent(name))
    : null;
  if (result) {
    $("#measurement-count").textContent = result.rows.length;
    $("#result-date").textContent = new Date(result.created_at).toLocaleString(
      "de-AT",
    );
    $("#verified-label").textContent =
      `${result.config.repeats} Wiederholungen` +
      (result.rows.every((r) => r.verified) ? "" : " · ungeprüft");
    const size = $("#chart-size").value;
    $("#chart-size").innerHTML = [...result.config.sizes]
      .reverse()
      .map((n) => `<option value="${n}">${n.toLocaleString("de-AT")}</option>`)
      .join("");
    if (result.config.sizes.includes(Number(size)))
      $("#chart-size").value = size;
  }
  renderResults();
}
$("#run-select").addEventListener("change", guard(loadResults));

// Each call supersedes earlier ones, so a reply from before a new run started is ignored.
async function poll() {
  const request = ++pollRequest;
  try {
    const state = await api("/api/benchmark");
    if (request !== pollRequest) return;
    const running = state.status === "running";
    $("#run-button").disabled = running;
    $("#job-progress").hidden = !running;
    if (state.progress) {
      $("#job-progress").max = state.progress.total;
      $("#job-progress").value = state.progress.done;
    }
    if (running) {
      $("#job-state").textContent =
        `Läuft: ${state.progress.done} / ${state.progress.total} Messungen${state.progress.variant ? " · " + names[state.progress.variant] : ""}`;
      setTimeout(poll, 1200);
    } else if (state.status === "completed") {
      // Report completion only once the new run is selected and on screen.
      if (state.run_id && $("#run-select").value !== "local-" + state.run_id) {
        await loadRuns("local-" + state.run_id);
        await loadResults();
      }
      $("#job-state").textContent = "Abgeschlossen.";
    } else if (state.status === "failed") {
      $("#job-state").textContent = state.error;
      toast(state.error, true);
    }
  } catch (error) {
    if (request !== pollRequest) return;
    $("#run-button").disabled = false;
    $("#job-state").textContent = error.message;
  }
}

// POST /api/benchmark starts a run with the chosen sizes, repeats and variants.
$("#benchmark-form").addEventListener(
  "submit",
  guard(async (event) => {
    event.preventDefault();
    const selected = [
      ...document.querySelectorAll("input[name=variant]:checked"),
    ].map((e) => e.value);
    if (!selected.length)
      throw new Error("Mindestens eine Variante auswählen.");
    const scale = $("#scale").value;
    // Drop the previous run's status and any poll still reporting it.
    pollRequest++;
    $("#job-state").textContent = "Startet …";
    await api("/api/benchmark", "POST", {
      sizes: scale === "all" ? [100, 1000, 10000, 100000] : [Number(scale)],
      repeats: Number($("#repeats").value),
      variants: selected,
    });
    await poll();
  }),
);
$("#chart-size").addEventListener("change", renderResults);
// Views are addressable as /#models etc., so the lab page can link to them.
async function showView(view) {
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== view));
  document
    .querySelectorAll("[data-view]")
    .forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  if (view === "collection") await loadCollection();
  if (view === "models") {
    renderModels();
    await loadRunnerData();
  }
}
document.querySelectorAll("[data-view]").forEach((button) =>
  button.addEventListener(
    "click",
    guard(async () => {
      history.replaceState(null, "", "#" + button.dataset.view);
      await showView(button.dataset.view);
    }),
  ),
);

// GET /api/models returns the DDL, one generated capture in every storage
// form, the validator, the index and the benchmark's query texts.
let models;

// Renders a value as indented JSON with highlighted keys and literals.
function jsonHTML(value, indent = "") {
  const inner = indent + "  ";
  if (Array.isArray(value))
    return value.length
      ? `[\n${value.map((v) => inner + jsonHTML(v, inner)).join(",\n")}\n${indent}]`
      : "[]";
  if (value && typeof value === "object" && Object.keys(value).length)
    return `{\n${Object.entries(value)
      .map(
        ([k, v]) =>
          `${inner}<span class="k">"${escapeHTML(k)}"</span>: ${jsonHTML(v, inner)}`,
      )
      .join(",\n")}\n${indent}}`;
  return `<span class="${typeof value}">${escapeHTML(JSON.stringify(value))}</span>`;
}
const pick = (object, keys) =>
  Object.fromEntries(
    keys.filter((k) => k in object).map((k) => [k, object[k]]),
  );

// One table rendered with its column names from schema.sql; a single wide
// row is shown transposed so it fits next to the documents.
function sqlTable(name, rows) {
  const columns = models.tables[name].map((c) => c.name);
  if (rows.length === 1 && columns.length > 4)
    return `<div class="mini"><code>${name} · 1 Zeile</code><table class="transposed"><tbody>${columns
      .map((c) => `<tr><th>${c}</th><td>${escapeHTML(rows[0][c])}</td></tr>`)
      .join("")}</tbody></table></div>`;
  return `<div class="mini"><code>${name}</code><table><thead><tr>${columns
    .map((c) => `<th>${c}</th>`)
    .join("")}</tr></thead><tbody>${rows
    .map(
      (row) =>
        `<tr>${columns.map((c) => `<td>${escapeHTML(row[c])}</td>`).join("")}</tr>`,
    )
    .join("")}</tbody></table></div>`;
}
const doc = (label, value) =>
  `<div class="doc"><code>${label}</code><pre>${jsonHTML(value)}</pre></div>`;

function renderModels() {
  const { record, embedded, referenced } = models;
  const scalars = Object.keys(embedded).filter(
    (k) => typeof embedded[k] !== "object",
  );
  const rows = [
    {
      title: "Fang",
      note: "1 Zeile · Felder des Fang-Dokuments · Felder des Fang-Dokuments",
      postgres: sqlTable("captures", [
        { ...record, species_id: record.species.id },
      ]),
      embedded: doc("captures", pick(embedded, scalars)),
      referenced: doc("captures", pick(referenced, scalars)),
    },
    {
      title: "Spezies",
      note: "Fremdschlüssel · Kopie in jedem Fang · ID plus eigene Collection",
      postgres: sqlTable("species", [record.species]),
      embedded: doc("captures", { species: embedded.species }),
      referenced:
        doc("captures", { species_id: referenced.species_id }) +
        doc("species", models.speciesDocument),
    },
    {
      title: "Attacken",
      note: "4 Zeilen · 4 eingebettete Objekte · 4 Dokumente",
      postgres: sqlTable("moves", record.moves),
      embedded: doc("captures", { moves: embedded.moves }),
      referenced: doc("moves", models.moveDocuments),
    },
    {
      title: "m:n-Beziehung",
      note: "Verknüpfungstabelle · Array im Dokument · Array mit IDs",
      postgres: sqlTable(
        "capture_moves",
        record.moves.map((m) => ({ capture_id: record.id, move_id: m.id })),
      ),
      embedded:
        '<p class="map-note">Kein eigener Eintrag: <code>moves</code> steckt im Dokument.</p>',
      referenced: doc("captures", { move_ids: referenced.move_ids }),
    },
  ];
  $("#model-map").innerHTML = rows
    .map(
      (row) =>
        `<div class="map-row"><div class="map-title"><h3>${row.title}</h3><p>${row.note}</p></div><div data-model="PostgreSQL">${row.postgres}</div><div data-model="MongoDB Embedded">${row.embedded}</div><div data-model="MongoDB Referenced">${row.referenced}</div></div>`,
    )
    .join("");

  // Rules: each validator property next to the column(s) that hold it in SQL.
  const column = (table, name) => {
    const c = models.tables[table].find((c) => c.name === name);
    return `<code>${table}.${name}</code> ${c.type} ${escapeHTML(c.constraints)}`;
  };
  const sqlFor = {
    _id: "– (Primärschlüssel ist <code>id</code>)",
    species:
      column("captures", "species_id") +
      "<br>" +
      ["id", "name", "type"].map((n) => column("species", n)).join("<br>"),
    moves:
      ["capture_id", "move_id"]
        .map((n) => column("capture_moves", n))
        .join("<br>") +
      "<br>" +
      ["id", "name", "power"].map((n) => column("moves", n)).join("<br>"),
  };
  const rule = (p) => {
    if (p.enum) return "enum " + p.enum.join(", ");
    const parts = [p.bsonType];
    if ("minimum" in p) parts.push(`${p.minimum}–${p.maximum ?? "∞"}`);
    if ("minLength" in p) parts.push(`Länge ${p.minLength}–${p.maxLength}`);
    if ("minItems" in p) parts.push(`${p.minItems}–${p.maxItems} Einträge`);
    const object = p.items || p;
    if (object.properties)
      parts.push(
        "mit " +
          Object.entries(object.properties)
            .map(([k, v]) => `${k}: ${rule(v)}`)
            .join(", "),
      );
    return parts.join(", ");
  };
  $("#model-rules").innerHTML = Object.entries(models.jsonSchema.properties)
    .map(
      ([name, p]) =>
        `<tr><th><code>${name}</code></th><td>${sqlFor[name] || column("captures", name)}</td><td>${escapeHTML(rule(p))}, Pflichtfeld</td></tr>`,
    )
    .join("");

  $("#index-postgres").textContent =
    models.index.sql.replace(" ON ", "\n  ON ") + ";";
  $("#index-mongo").textContent =
    `db.captures.createIndex(\n  ${JSON.stringify(models.index.keys)},\n  {name: "${models.index.name}"}\n)`;
  $("#model-sql").textContent = models.sql;
  $("#model-schema").textContent = JSON.stringify(models.jsonSchema, null, 2);
  $("#model-embedded").textContent = JSON.stringify(embedded, null, 2);
  $("#model-referenced").textContent = JSON.stringify(referenced, null, 2);
}

// Query runner on the lab's fixture data. POST /api/benchmark/jobs starts a
// custom-query job; GET /api/benchmark/jobs/<id> is polled until it ends.
const editors = {
  postgres: "#custom-sql",
  mongo_embedded: "#custom-mongo",
  mongo_referenced: "#custom-mongoRef",
};
const kinds = { read: "Lesen", write: "Schreiben", constraint: "Constraint" };
let presets = [],
  running = false;

function renderPresets() {
  $("#runner-presets").innerHTML = Object.entries(kinds)
    .map(
      ([kind, title]) =>
        `<div><span>${title}</span>${presets
          .filter((q) => q.kind === kind)
          .map(
            (q) =>
              `<button type="button" class="chip" data-preset="${q.id}">${escapeHTML(q.title)}</button>`,
          )
          .join("")}</div>`,
    )
    .join("");
}

function saveDrafts() {
  try {
    localStorage.setItem(
      "pokelab-editors",
      JSON.stringify(
        Object.fromEntries(
          Object.values(editors).map((id) => [id, $(id).value]),
        ),
      ),
    );
  } catch {
    /* Drafts are optional in private browsing. */
  }
}

function loadPreset(id) {
  const query = presets.find((q) => q.id === id);
  $("#custom-sql").value = query.sql;
  $("#custom-mongo").value = query.mongo;
  $("#custom-mongoRef").value = query.mongoRef || query.mongo;
  document
    .querySelectorAll("[data-preset]")
    .forEach((b) => b.classList.toggle("active", b.dataset.preset === id));
  saveDrafts();
}

function renderRun(result) {
  let html = `<p><strong>${format(result.databaseMs)} ms</strong> · ${result.rows.toLocaleString("de-AT")} ${result.modified != null ? "geändert" : "Treffer"} · ${result.committed ? "gespeichert" : result.isolated ? "verworfen" : "nur gelesen"}</p>`;
  if (result.expectedError)
    html += `<p class="runner-error">Abgelehnt: ${escapeHTML(result.expectedError.code)} · ${escapeHTML(result.expectedError.message)}</p>`;
  if (!result.preview?.length) return html;
  if (result.database !== "postgres")
    return html + `<pre>${jsonHTML(result.preview)}</pre>`;
  const columns = Object.keys(result.preview[0]);
  return (
    html +
    `<div class="table-scroll"><table><thead><tr>${columns.map((c) => `<th>${escapeHTML(c)}</th>`).join("")}</tr></thead><tbody>${result.preview
      .map(
        (row) =>
          `<tr>${columns.map((c) => `<td>${escapeHTML(row[c])}</td>`).join("")}</tr>`,
      )
      .join("")}</tbody></table></div>`
  );
}

async function workbenchJob(body) {
  let job = await api("/api/benchmark/jobs", "POST", body);
  while (job.status === "running") {
    await new Promise((resolve) => setTimeout(resolve, 300));
    job = await api("/api/benchmark/jobs/" + job.id);
  }
  return job;
}

async function runQuery(target) {
  if (running) return;
  const commit = $("#custom-commit").checked;
  if (
    commit &&
    !confirm(
      "Änderungen behalten? Die Varianten können danach voneinander abweichen.",
    )
  )
    return;

  const targets = target === "all" ? Object.keys(editors) : [target];
  running = true;
  document.querySelectorAll("[data-run]").forEach((b) => (b.disabled = true));
  for (const t of targets)
    $("#result-" + t).innerHTML = '<p class="fine">Läuft …</p>';
  try {
    const job = await workbenchJob({
      action: "custom",
      target,
      commit,
      sql: $("#custom-sql").value,
      mongo: $("#custom-mongo").value,
      mongoRef: $("#custom-mongoRef").value,
    });

    for (const t of targets) $("#result-" + t).innerHTML = "";
    for (const run of job.result.operations || [])
      $("#result-" + run.database).innerHTML = renderRun(run);
    if (job.error)
      $("#result-" + targets[0]).innerHTML +=
        `<p class="runner-error">${escapeHTML(job.error)}</p>`;
  } catch (error) {
    for (const t of targets) $("#result-" + t).innerHTML = "";
    throw error;
  } finally {
    running = false;
    document
      .querySelectorAll("[data-run]")
      .forEach((b) => (b.disabled = false));
    await loadRunnerData();
  }
}

// Shows the captures per variant, since queries only compare on equal data.
async function loadRunnerData() {
  const state = await api("/api/benchmark/state");
  $("#runner-data").textContent =
    "Fänge: " +
    variants
      .map((v) => {
        const db = state.databases[v];
        return `${names[v]} ${db?.online ? db.counts.captures.toLocaleString("de-AT") : "offline"}`;
      })
      .join(" · ");
}

// Resets every variant and inserts the same 1.000 seeded captures.
$("#runner-seed").addEventListener("click", async () => {
  if (running) return;
  running = true;
  $("#runner-seed").disabled = true;
  $("#runner-data").textContent = "Lädt Testdaten …";
  try {
    await workbenchJob({ action: "reset", confirm: "RESET BENCHMARK DATA" });
    const job = await workbenchJob({ action: "insert", count: 1000, seed: 42 });
    if (job.error) $("#runner-data").textContent = job.error;
  } finally {
    running = false;
    $("#runner-seed").disabled = false;
    await loadRunnerData();
  }
});

async function initRunner() {
  presets = (await api("/api/benchmark/catalog")).queries;
  renderPresets();
  let drafts;
  try {
    drafts = JSON.parse(localStorage.getItem("pokelab-editors"));
  } catch {}
  if (drafts)
    for (const id of Object.values(editors))
      $(id).value = typeof drafts[id] === "string" ? drafts[id] : "";
  else loadPreset("find_sorted");
}

$("#runner-presets").addEventListener("click", (event) => {
  const button = event.target.closest("[data-preset]");
  if (button) loadPreset(button.dataset.preset);
});
document.querySelectorAll("[data-run]").forEach((button) =>
  button.addEventListener(
    "click",
    guard(() => runQuery(button.dataset.run)),
  ),
);
for (const [target, id] of Object.entries(editors)) {
  $(id).addEventListener("input", saveDrafts);
  $(id).addEventListener(
    "keydown",
    guard(async (event) => {
      if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
        event.preventDefault();
        await runQuery(target);
      }
    }),
  );
}

// Capture collection: one card per Pokémon, colored by species type.

const typeColors = {
  Grass: "#5a9e3c",
  Fire: "#e0662c",
  Water: "#3d84c6",
  Electric: "#d9a700",
  Normal: "#8f8a78",
  Ghost: "#6d5aa6",
  Dragon: "#4f5fc9",
  Fairy: "#d0609a",
};
const variantQuery = () =>
  "?variant=" + encodeURIComponent($("#collection-variant").value);

// GET /api/captures lists up to 100 captures of the selected variant. A newer
// request supersedes older ones, so late responses cannot overwrite it.
async function loadCollection() {
  const request = ++collectionRequest;
  try {
    const data = await api("/api/captures" + variantQuery());
    if (request !== collectionRequest) return;
    captures = data.items;
    $("#collection-count").textContent =
      data.total > data.items.length
        ? `${data.total} Fänge, die ersten ${data.items.length} angezeigt`
        : `${data.total} Fänge`;
    $("#capture-rows").innerHTML = captures.length
      ? captures
          .map(
            (r) =>
              `<tr data-select="${r.id}" style="--type:${typeColors[r.species.type] || "#888"}"><td class="num">${r.id}</td><td><strong>${escapeHTML(r.nickname)}</strong>${r.shiny ? ' <span class="card-shiny">★</span>' : ""}</td><td><i class="type-dot"></i>${escapeHTML(r.species.name)}</td><td>${escapeHTML(r.region)}</td><td><div class="level-cell"><span>${r.level}</span><span class="level-bar"><i style="width:${r.level}%"></i></span></div></td><td class="moves-cell">${r.moves.map((m) => escapeHTML(m.name)).join(", ")}</td></tr>`,
          )
          .join("")
      : '<tr><td colspan="6" class="empty">Keine Einträge.</td></tr>';
    if (!captures.some((r) => r.id === selectedCapture))
      selectedCapture = captures[0]?.id;
    renderDetail();
  } catch (error) {
    if (request === collectionRequest) {
      $("#capture-rows").innerHTML =
        '<tr><td colspan="6" class="empty">Sammlung nicht erreichbar.</td></tr>';
      $("#collection-count").textContent = "Laden fehlgeschlagen";
    }
    throw error;
  }
}
// Detail of the selected capture, including the document the API returned.
function renderDetail() {
  document
    .querySelectorAll("[data-select]")
    .forEach((row) =>
      row.classList.toggle(
        "selected",
        Number(row.dataset.select) === selectedCapture,
      ),
    );
  const r = captures.find((c) => c.id === selectedCapture);
  if (!r) {
    $("#capture-detail").innerHTML =
      '<p class="empty">Keinen Fang ausgewählt.</p>';
    return;
  }
  const moves = r.moves
    .map(
      (m) =>
        `<li><span>${escapeHTML(m.name)}</span><span class="level-bar"><i style="width:${m.power}%"></i></span><span>${m.power}</span></li>`,
    )
    .join("");
  $("#capture-detail").style.setProperty(
    "--type",
    typeColors[r.species.type] || "#888",
  );
  $("#capture-detail").innerHTML =
    `<div class="card-top"><span class="type-badge">${escapeHTML(r.species.type)}</span>${r.shiny ? '<span class="card-shiny">★ Shiny</span>' : ""}<span class="card-number">#${String(r.id).padStart(4, "0")}</span></div><h2>${escapeHTML(r.nickname)}</h2><p class="card-meta">${escapeHTML(r.species.name)} · ${escapeHTML(r.region)} · Lv. ${r.level}</p><ul class="detail-moves">${moves}</ul><div class="card-actions"><button class="button" data-edit="${r.id}">Bearbeiten</button><button class="button danger" data-delete="${r.id}" aria-label="${escapeHTML(r.nickname)} löschen">Löschen</button></div><h3>Dokument</h3><pre>${jsonHTML(r)}</pre>`;
}

$("#capture-rows").addEventListener("click", (event) => {
  const row = event.target.closest("[data-select]");
  if (!row) return;
  selectedCapture = Number(row.dataset.select);
  renderDetail();
  if (matchMedia("(max-width: 900px)").matches)
    $("#capture-detail").scrollIntoView({ block: "start" });
});
$("#collection-variant").addEventListener("change", guard(loadCollection));
$("#refresh").addEventListener("click", guard(loadCollection));

// POST /api/captures/seed appends 24 generated captures.
$("#seed").addEventListener(
  "click",
  guard(async () => {
    await api("/api/captures/seed" + variantQuery(), "POST", {});
    await loadCollection();
    toast("24 Datensätze gespeichert.");
  }),
);

// Capture dialog: empty for new captures, prefilled for editing.
function openEditor(record) {
  $("#capture-form").reset();
  $("#capture-id").value = record?.id || "";
  $("#dialog-title").textContent = record
    ? "Pokémon bearbeiten"
    : "Pokémon hinzufügen";
  $("#nickname").value = record?.nickname || "";
  $("#species").value = String(record?.species.id || 4);
  $("#level").value = record?.level || 5;
  $("#region").value = record?.region || "Kanto";
  $("#shiny").checked = record?.shiny || false;
  const moves = record?.moves.map((m) => m.id) || [1, 2, 3, 8];
  $("#moves")
    .querySelectorAll("input")
    .forEach((box) => (box.checked = moves.includes(Number(box.value))));
  updateMoves();
  $("#form-error").textContent = "";
  $("#capture-dialog").showModal();
}
$("#add-capture").addEventListener("click", () => openEditor());
$("#close-dialog").addEventListener("click", () =>
  $("#capture-dialog").close(),
);

// Detail buttons open the editor or DELETE /api/captures/<id>.
$("#capture-detail").addEventListener(
  "click",
  guard(async (event) => {
    const target = event.target.closest("button");
    if (!target) return;
    const id = Number(target.dataset.edit || target.dataset.delete);
    const record = captures.find((r) => r.id === id);
    if (target.dataset.edit) openEditor(record);
    if (target.dataset.delete && confirm(`„${record.nickname}“ löschen?`)) {
      await api("/api/captures/" + id + variantQuery(), "DELETE", {});
      await loadCollection();
      toast("Eintrag gelöscht.");
    }
  }),
);

// POST /api/captures creates a capture; PUT /api/captures/<id> replaces one.
$("#capture-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = $("#capture-id").value;
  const payload = {
    nickname: $("#nickname").value,
    level: Number($("#level").value),
    species_id: Number($("#species").value),
    region: $("#region").value,
    shiny: $("#shiny").checked,
    move_ids: [...$("#moves").querySelectorAll(":checked")].map((box) =>
      Number(box.value),
    ),
  };
  try {
    await api(
      "/api/captures" + (id ? "/" + id : "") + variantQuery(),
      id ? "PUT" : "POST",
      payload,
    );
    $("#capture-dialog").close();
    await loadCollection();
    toast(id ? "Änderungen gespeichert." : "Pokémon gespeichert.");
  } catch (error) {
    $("#form-error").textContent = error.message;
  }
});

// At most four moves: further boxes are disabled once four are checked.
function updateMoves() {
  const checked = $("#moves").querySelectorAll(":checked").length;
  $("#move-count").textContent = `${checked} / 4`;
  $("#moves")
    .querySelectorAll("input:not(:checked)")
    .forEach((box) => (box.disabled = checked >= 4));
}
$("#moves").addEventListener("change", updateMoves);

// Startup: GET /api/catalog fills the form options, GET /api/health shows
// whether both databases are reachable.
async function init() {
  const catalog = await api("/api/catalog");
  $("#species").innerHTML = catalog.species
    .map((s) => `<option value="${s.id}">${escapeHTML(s.name)}</option>`)
    .join("");
  $("#region").innerHTML = catalog.regions
    .map((r) => `<option>${escapeHTML(r)}</option>`)
    .join("");
  $("#moves").innerHTML = catalog.moves
    .map(
      (m) =>
        `<label class="move-chip"><input type="checkbox" value="${m.id}" /><span>${escapeHTML(m.name)}</span><small>${m.power}</small></label>`,
    )
    .join("");
  models = await api("/api/models");
  await initRunner();
  await loadRuns();
  await loadResults();
  await poll();
  const view = location.hash.slice(1);
  if (document.querySelector(`[data-view="${CSS.escape(view)}"]`))
    await showView(view);
  const health = await api("/api/health");
  for (const [engine, status] of [
    ["postgres", health.postgres],
    ["mongo", health.mongodb],
  ]) {
    $(`#${engine}-status`).textContent = status;
    $(`#${engine}-dot`).className =
      "status-dot" + (status === "online" ? "" : " offline");
  }
}
guard(init)();
