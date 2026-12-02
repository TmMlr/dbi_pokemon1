// Database battle at /battle, written by an AI (Claude). Talks to /api/battle
// and /api/battle/attack in pokelab/battle.py; every turn runs real queries.

const $ = (selector) => document.querySelector(selector);
const colors = {
  postgres: "sql",
  mongo_embedded: "embedded",
  mongo_indexed: "indexed",
  mongo_schema: "schema",
  mongo_referenced: "referenced",
};
const typeColors = {
  Grass: "#5a9e3c",
  Fire: "#e0662c",
  Water: "#3d84c6",
  Electric: "#d9a700",
  Normal: "#8f8a78",
  Ghost: "#6d5aa6",
  Dragon: "#4f5fc9",
  Fairy: "#d0609a",
  Dark: "#5a4a42",
  Psychic: "#d44f7c",
};
const sideNames = { player: "Du", opponent: "Gegner" };
const ms = (value) =>
  new Intl.NumberFormat("de-AT", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(value) + " ms";
const factor = (value) =>
  new Intl.NumberFormat("de-AT", { maximumFractionDigits: 2 }).format(value);
const escapeHTML = (text) =>
  String(text).replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const badge = (type) =>
  `<span class="type-badge" style="--type:${typeColors[type] || "#888"}">${escapeHTML(type)}</span>`;

let catalog = null;
let busy = false;

async function api(path, data) {
  const response = await fetch(
    path,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        },
  );
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}

function showError(error) {
  $("#battle-error").textContent = error ? error.message : "";
  $("#battle-error").hidden = !error;
}

function setBusy(value) {
  busy = value;
  document
    .querySelectorAll("#start, #moves button")
    .forEach((button) => (button.disabled = value || button.dataset.locked));
}

// Setup and the fixed type table come from the catalog.

function renderCatalog() {
  $("#size").textContent = catalog.size.toLocaleString("de-AT");
  const options = catalog.variants
    .map((v) => `<option value="${v.id}">${escapeHTML(v.name)}</option>`)
    .join("");
  $("#player-variant").innerHTML = options;
  $("#opponent-variant").innerHTML = options;
  $("#player-variant").value = "postgres";
  $("#opponent-variant").value = "mongo_embedded";
  $("#types").innerHTML = catalog.types
    .map(
      (t) =>
        `<tr><td>${badge(t.type)}</td><td>${escapeHTML(t.label)}</td><td>${t.moves.map(escapeHTML).join(", ")}</td></tr>`,
    )
    .join("");
}

// Battle state: both sides, the move buttons and the log.

function renderSide(side, state, battle) {
  const active = state.team[state.active];
  const share = (member) => Math.round((member.hp / member.max_hp) * 100);
  const team = state.team
    .map(
      (member, index) =>
        `<li class="${member.hp === 0 ? "fainted" : ""}${index === state.active ? " current" : ""}">${escapeHTML(member.nickname)} <span>${member.hp}/${member.max_hp}</span></li>`,
    )
    .join("");
  const lost = battle.winner && battle.winner !== side;
  $(`#side-${side}`).innerHTML =
    `<div class="panel-head"><h2>${sideNames[side]}</h2><span class="side-db"><span class="swatch ${colors[state.variant]}"></span>${escapeHTML(state.name)}</span></div>` +
    `<div class="fighter${lost ? " lost" : ""}" style="--type:${typeColors[active.species.type] || "#888"}">` +
    `<div class="fighter-top">${badge(active.species.type)}<span class="fine">#${String(active.id).padStart(4, "0")}</span></div>` +
    `<h3>${escapeHTML(active.nickname)}</h3>` +
    `<p class="fine">${escapeHTML(active.species.name)} · Lv. ${active.level}</p>` +
    `<div class="hp"><span class="hp-bar"><i style="width:${share(active)}%"></i></span><span>${active.hp}/${active.max_hp} KP</span></div>` +
    `</div><ol class="team">${team}</ol>`;
}

function renderMoves(battle) {
  const player = battle.sides.player;
  const active = player.team[player.active];
  const ops = Object.fromEntries(catalog.types.map((t) => [t.type, t.label]));
  $("#turn").textContent = `Runde ${battle.turn} · Seed ${battle.seed}`;
  $("#moves-title").textContent = battle.winner
    ? battle.winner === "player"
      ? `Gewonnen: ${player.name} gegen ${battle.sides.opponent.name}`
      : `Verloren: ${battle.sides.opponent.name} gegen ${player.name}`
    : `${active.nickname}: Attacke wählen`;
  $("#moves").innerHTML = active.moves
    .map(
      (m) =>
        `<button class="move" style="--type:${typeColors[m.type] || "#888"}" data-move="${m.id}"${battle.winner ? ' data-locked="1" disabled' : ""}><span class="move-name">${escapeHTML(m.name)}</span>${badge(m.type)}<span class="move-op">${escapeHTML(ops[m.type])}</span><span class="fine">Stärke ${m.power}</span></button>`,
    )
    .join("");
}

function renderHit(entry, battle) {
  const other = entry.side === "player" ? "opponent" : "player";
  const slowest = Math.max(entry.ms.player, entry.ms.opponent, 0.001);
  const races = [entry.side, other]
    .map((runner) => {
      const state = battle.sides[runner];
      return `<div class="race"><span class="race-name"><span class="swatch ${colors[state.variant]}"></span>${escapeHTML(state.name)}</span><span class="race-bar"><i class="${colors[state.variant]}" style="width:${(entry.ms[runner] / slowest) * 100}%"></i></span><span class="race-ms">${ms(entry.ms[runner])} · ${entry.rows[runner]} Zeilen</span></div><pre class="query">${escapeHTML(entry.queries[runner])}</pre>`;
    })
    .join("");
  const result = entry.skipped
    ? `${escapeHTML(entry.attacker)} ist schon kampfunfähig und greift nicht an.`
    : `Faktor ${factor(entry.factor)} · <strong>${entry.damage} Schaden</strong> an ${escapeHTML(entry.defender)}${entry.fainted ? " · kampfunfähig" : ""}`;
  return `<li class="hit ${entry.side}"><p><span class="fine">Runde ${entry.turn} · ${sideNames[entry.side]}</span><br />${escapeHTML(entry.attacker)} setzt <strong>${escapeHTML(entry.move)}</strong> ein: ${badge(entry.type)} → ${escapeHTML(entry.label)}</p>${races}<p>${result}</p></li>`;
}

function renderLog(battle) {
  $("#log").innerHTML = battle.log
    .slice()
    .reverse()
    .map((entry) =>
      entry.enters
        ? `<li class="enters"><span class="fine">Runde ${entry.turn} · ${sideNames[entry.side]}</span> ${escapeHTML(entry.enters)} kommt in den Kampf.</li>`
        : renderHit(entry, battle),
    )
    .join("");
}

function render(battle) {
  for (const id of ["#arena", "#moves-panel", "#log-panel"]) {
    $(id).hidden = !battle;
  }
  if (!battle) return;
  renderSide("player", battle.sides.player, battle);
  renderSide("opponent", battle.sides.opponent, battle);
  renderMoves(battle);
  renderLog(battle);
}

async function run(path, data) {
  if (busy) return;
  setBusy(true);
  showError(null);
  try {
    render((await api(path, data)).battle);
  } catch (error) {
    showError(error);
  } finally {
    setBusy(false);
  }
}

$("#setup").addEventListener("submit", (event) => {
  event.preventDefault();
  run("/api/battle", {
    player: $("#player-variant").value,
    opponent: $("#opponent-variant").value,
  });
});
$("#moves").addEventListener("click", (event) => {
  const button = event.target.closest("[data-move]");
  if (button)
    run("/api/battle/attack", { move_id: Number(button.dataset.move) });
});

api("/api/battle")
  .then((body) => {
    catalog = body.catalog;
    renderCatalog();
    if (body.battle) {
      $("#player-variant").value = body.battle.sides.player.variant;
      $("#opponent-variant").value = body.battle.sides.opponent.variant;
    }
    render(body.battle);
  })
  .catch(showError);
