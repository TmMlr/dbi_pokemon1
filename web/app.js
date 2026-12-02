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
  polling = false,
  collectionRequest = 0;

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

// Mandatory benchmark: chart and table of the latest run, run form and polling.

function renderResults() {
  const size = Number($("#chart-size").value),
    operation = $("#chart-operation").value;
  const rows =
    result?.summary.filter(
      (r) => r.size === size && r.operation === operation,
    ) || [];
  const max = Math.max(...rows.map((r) => r.median_ms), 0.001);
  $("#chart").innerHTML = rows.length
    ? variants
        .filter((v) => rows.some((r) => r.variant === v))
        .map((v) => {
          const r = rows.find((r) => r.variant === v);
          return `<div class="bar-row"><div class="bar-label"><span>${names[v]}</span><strong>${format(r.median_ms)}<small>ms</small></strong></div><div class="bar-track"><div class="bar-fill ${colors[variants.indexOf(v)]}" style="width:${(100 * r.median_ms) / max}%"></div></div></div>`;
        })
        .join("")
    : '<p class="empty">Für diese Größe gibt es keine Messung.</p>';
  $("#chart").setAttribute(
    "aria-label",
    rows
      .map((r) => `${names[r.variant]}: ${format(r.median_ms)} Millisekunden`)
      .join("; ") || "Noch keine Messung",
  );
  // Each row marks its fastest variant and shows the others as a factor of it;
  // --heat scales that factor logarithmically up to 100× for the heatmap.
  const heat = (ratio) => Math.min(Math.log10(ratio) / 2, 1).toFixed(3);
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
            ? "<td>—</td>"
            : r.median_ms === best
              ? `<td class="best" style="--heat:0">${format(r.median_ms)}</td>`
              : `<td style="--heat:${heat(r.median_ms / best)}">${format(r.median_ms)}<small>×${format(r.median_ms / best)}</small></td>`,
        )
        .join("")}</tr>`;
    })
    .join("");
  renderQuery(operation);
}
function renderQuery(operation) {
  const query = models?.queries[operation];
  $("#query-title").textContent = operations[operation];
  for (const model of ["postgres", "embedded", "referenced"])
    $("#query-" + model).textContent = query ? query[model] : "…";
}
document.querySelectorAll("[data-mode]").forEach((button) =>
  button.addEventListener("click", () => {
    document
      .querySelectorAll("[data-mode]")
      .forEach((b) => b.classList.toggle("active", b === button));
    $(".matrix").classList.toggle("heat", button.dataset.mode === "heat");
  }),
);
$("#result-table").addEventListener("click", (event) => {
  const row = event.target.closest("tr[data-operation]");
  if (!row) return;
  $("#chart-operation").value = row.dataset.operation;
  renderResults();
});

// GET /api/results returns the latest saved run, or null before the first one.
async function loadResults() {
  result = await api("/api/results");
  if (result) {
    $("#measurement-count").textContent = result.rows.length;
    $("#result-date").textContent = new Date(result.created_at).toLocaleString(
      "de-AT",
    );
    $("#verified-label").textContent =
      `${result.config.repeats} Wiederholungen · ` +
      (result.rows.every((r) => r.verified) ? "alle geprüft" : "Prüfung offen");
    $("#run-id").textContent = result.run_id;
    if (!result.config.sizes.includes(Number($("#chart-size").value)))
      $("#chart-size").value = String(result.config.sizes.at(-1));
  }
  renderResults();
}

// GET /api/benchmark reports progress; poll until the background run ends.
async function poll() {
  if (polling) return;
  polling = true;
  try {
    const state = await api("/api/benchmark");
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
      // Report completion only once the new results are on screen.
      await loadResults();
      $("#job-state").textContent =
        "Abgeschlossen. Alle Ergebnisse wurden geprüft.";
    } else if (state.status === "failed") {
      $("#job-state").textContent = state.error;
      toast(state.error, true);
    }
  } catch (error) {
    $("#run-button").disabled = false;
    $("#job-state").textContent = error.message;
  } finally {
    polling = false;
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
    // Clear the previous run's status so it can't be mistaken for this one.
    $("#job-state").textContent = "Startet …";
    await api("/api/benchmark", "POST", {
      sizes: scale === "all" ? [100, 1000, 100000] : [Number(scale)],
      repeats: Number($("#repeats").value),
      variants: selected,
    });
    await poll();
  }),
);
$("#chart-size").addEventListener("change", renderResults);
$("#chart-operation").addEventListener("change", renderResults);
// Views are addressable as /#models etc., so the lab page can link to them.
async function showView(view) {
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== view));
  document
    .querySelectorAll("[data-view]")
    .forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  if (view === "collection") await loadCollection();
  if (view === "models") renderModels();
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
    return value.every((v) => typeof v !== "object")
      ? `[${value.map((v) => jsonHTML(v)).join(", ")}]`
      : `[\n${value.map((v) => inner + jsonHTML(v, inner)).join(",\n")}\n${indent}]`;
  // Flat objects such as a move fit on one line.
  if (
    value &&
    typeof value === "object" &&
    Object.values(value).every((v) => typeof v !== "object") &&
    Object.keys(value).length <= 4
  )
    return `{ ${Object.entries(value)
      .map(
        ([k, v]) => `<span class="k">"${escapeHTML(k)}"</span>: ${jsonHTML(v)}`,
      )
      .join(", ")} }`;
  if (value && typeof value === "object")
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
        '<p class="map-note">Keine eigene Struktur: das Array <code>moves</code> oben ersetzt die Verknüpfungstabelle.</p>',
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
  $("#capture-grid").innerHTML = '<p class="empty">Sammlung wird geladen …</p>';
  try {
    const data = await api(
      "/api/captures" +
        variantQuery() +
        ($("#collection-filter").checked ? "&filtered=true" : ""),
    );
    if (request !== collectionRequest) return;
    captures = data.items;
    $("#collection-count").textContent =
      data.total > data.items.length
        ? `${data.total} Fänge, die ersten ${data.items.length} angezeigt`
        : `${data.total} Fänge`;
    $("#capture-grid").innerHTML = captures.length
      ? captures
          .map((r) => {
            const moves = r.moves
              .map(
                (m) => `<li>${escapeHTML(m.name)}<span>${m.power}</span></li>`,
              )
              .join("");
            return `<article class="capture-card" style="--type:${typeColors[r.species.type] || "#888"}"><div class="card-top"><span class="type-badge">${escapeHTML(r.species.type)}</span>${r.shiny ? '<span class="card-shiny">★ Shiny</span>' : ""}<span class="card-number">#${String(r.id).padStart(4, "0")}</span></div><h2>${escapeHTML(r.nickname)}</h2><p class="card-meta">${escapeHTML(r.species.name)} · ${escapeHTML(r.region)}</p><div class="card-level"><span>Lv. ${r.level}</span><span class="level-bar"><i style="width:${r.level}%"></i></span></div><ul class="card-moves">${moves}</ul><div class="card-actions"><button class="text-button" data-edit="${r.id}">Bearbeiten</button><button class="text-button" data-json="${r.id}">JSON</button><button class="text-button" data-delete="${r.id}" aria-label="${escapeHTML(r.nickname)} löschen">Löschen</button></div></article>`;
          })
          .join("")
      : '<p class="empty">Keine Einträge gefunden. Lege ein Pokémon an oder ändere den Filter.</p>';
  } catch (error) {
    if (request === collectionRequest) {
      $("#capture-grid").innerHTML =
        '<p class="empty">Sammlung nicht erreichbar. Starte die Datenbanken mit just db.</p>';
      $("#collection-count").textContent = "Laden fehlgeschlagen";
    }
    throw error;
  }
}
$("#collection-variant").addEventListener("change", guard(loadCollection));
$("#collection-filter").addEventListener("change", guard(loadCollection));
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
  [...$("#moves").options].forEach(
    (o) => (o.selected = moves.includes(Number(o.value))),
  );
  $("#form-error").textContent = "";
  $("#capture-dialog").showModal();
}
$("#add-capture").addEventListener("click", () => openEditor());
$("#close-dialog").addEventListener("click", () =>
  $("#capture-dialog").close(),
);
$("#close-json").addEventListener("click", () => $("#json-dialog").close());

// Card buttons show the JSON, open the editor or DELETE /api/captures/<id>.
$("#capture-grid").addEventListener(
  "click",
  guard(async (event) => {
    const target = event.target.closest("button");
    if (!target) return;
    const id = Number(
      target.dataset.edit || target.dataset.json || target.dataset.delete,
    );
    const record = captures.find((r) => r.id === id);
    if (target.dataset.edit) openEditor(record);
    if (target.dataset.json) {
      $("#json-content").textContent = JSON.stringify(record, null, 2);
      $("#json-dialog").showModal();
    }
    if (
      target.dataset.delete &&
      confirm(
        `„${record.nickname}“ dauerhaft aus dieser Demo-Sammlung löschen?`,
      )
    ) {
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
    move_ids: [...$("#moves").selectedOptions].map((o) => Number(o.value)),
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
        `<option value="${m.id}">${escapeHTML(m.name)} · ${m.power}</option>`,
    )
    .join("");
  models = await api("/api/models");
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
