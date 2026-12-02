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
  Grass: "#6f9a58",
  Fire: "#d0794a",
  Water: "#5a8bb5",
  Electric: "#c9a43a",
  Normal: "#99937f",
  Ghost: "#7a6b9e",
  Dragon: "#6470a8",
  Fairy: "#c47a9e",
  Dark: "#6b5d55",
  Psychic: "#b8667f",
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
  `<span class="type" style="--type:${typeColors[type] || "#888"}">${escapeHTML(type)}</span>`;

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

// Original creature drawing: one body, recolored per type, with a type accent.
const accents = {
  Fire: '<path d="M70 30c-6-10 2-18 0-26 10 8 14 18 8 28z" fill="#f6b13c"/>',
  Water: '<path d="M50 18c-8 0-14-8-10-16 6 4 16 6 20 14z" fill="#9fd0f2"/>',
  Grass:
    '<path d="M50 22c-2-12 6-20 18-20-2 12-8 18-18 20zM50 22c-4-8-12-12-20-10 2 8 10 12 20 10z" fill="#9ad07a"/>',
  Electric:
    '<path d="M30 24l-6-16 8 4 2-10 6 18-8-4z" fill="#ffe26a" stroke="#8a6d00" stroke-width="1.5"/>',
  Ghost:
    '<path d="M20 86q8 8 15 0t15 0 15 0 15 0" fill="none" stroke="#fff" stroke-width="3" opacity=".6"/>',
  Dragon: '<path d="M34 22l-6-16 12 12zM66 22l6-16-12 12z" fill="#e8e2c8"/>',
  Fairy:
    '<path d="M50 4l3 7 8 1-6 5 2 8-7-4-7 4 2-8-6-5 8-1z" fill="#ffd1ea"/>',
  Dark: '<path d="M28 26l-4-20 14 14zM72 26l4-20-14 14z" fill="currentColor"/>',
  Psychic: '<circle cx="50" cy="34" r="5" fill="#ffd6f0" stroke="#fff"/>',
  Normal:
    '<circle cx="30" cy="22" r="8" fill="currentColor"/><circle cx="70" cy="22" r="8" fill="currentColor"/>',
};
function creature(type) {
  return `<svg class="creature" viewBox="0 0 100 100" style="color:${typeColors[type] || "#888"}" aria-hidden="true">${accents[type] || ""}<ellipse cx="50" cy="60" rx="34" ry="30" fill="currentColor"/><ellipse cx="50" cy="70" rx="20" ry="15" fill="#fff" opacity=".35"/><circle cx="62" cy="52" r="6" fill="#222"/><circle cx="64" cy="50" r="2" fill="#fff"/><circle cx="40" cy="52" r="6" fill="#222"/><circle cx="42" cy="50" r="2" fill="#fff"/><path d="M46 64q5 4 10 0" stroke="#222" stroke-width="2" fill="none"/><ellipse cx="34" cy="89" rx="8" ry="4" fill="currentColor"/><ellipse cx="66" cy="89" rx="8" ry="4" fill="currentColor"/></svg>`;
}

// 48 cells stand for the side's 1,000 captures; every seventh one matches
// the filter, as about 14 % of the real rows do.
const CELLS = 48;
const dataset = () =>
  `<div class="dataset">${Array.from(
    { length: CELLS },
    (_, i) =>
      `<i class="cell${i % 7 === 3 ? " match" : ""}${i === 26 ? " target" : ""}" style="--i:${i};--g:${(i % 8) * 45}"></i>`,
  ).join("")}</div>`;

function renderSide(side, state, battle) {
  const active = state.team[state.active];
  const share = (member) => Math.round((member.hp / member.max_hp) * 100);
  const team = state.team
    .map(
      (member, index) =>
        `<li class="${member.hp === 0 ? "fainted" : ""}${index === state.active ? " current" : ""}" title="${escapeHTML(member.nickname)} ${member.hp}/${member.max_hp}"></li>`,
    )
    .join("");
  const lost = battle.winner && battle.winner !== side;
  $(`#side-${side}`).innerHTML =
    `<div class="fighter${lost ? " lost" : ""}">${creature(active.species.type)}</div>` +
    `<div class="status"><div class="status-top"><strong>${escapeHTML(active.nickname)}</strong><span>Lv. ${active.level}</span></div>` +
    `<div class="status-meta"><span class="fine">${escapeHTML(active.species.name)} · ${sideNames[side]}</span><ol class="team">${team}</ol></div>` +
    `<div class="hp"><span class="hp-bar"><i style="width:${share(active)}%"></i></span><span>${active.hp}/${active.max_hp} KP</span></div>` +
    `<div class="side-db"><span class="swatch ${colors[state.variant]}"></span>${escapeHTML(state.name)}<span class="side-ms"></span></div>` +
    dataset() +
    `</div>`;
}

const wait = (time) => new Promise((resolve) => setTimeout(resolve, time));

// Plays one hit: both datasets run the operation, each animation lasting in
// proportion to that side's measured time, then the attacker strikes.
async function playHit(entry) {
  const other = entry.side === "player" ? "opponent" : "player";
  const slowest = Math.max(entry.ms.player, entry.ms.opponent, 0.001);
  $("#caption").innerHTML =
    `${escapeHTML(entry.attacker)} setzt <strong>${escapeHTML(entry.move)}</strong> ein ${badge(entry.type)} → ${escapeHTML(entry.label)}`;
  let longest = 0;
  for (const runner of ["player", "opponent"]) {
    const side = $(`#side-${runner}`);
    const grid = side.querySelector(".dataset");
    const duration = 500 + 1500 * (entry.ms[runner] / slowest);
    longest = Math.max(longest, duration);
    grid.className = "dataset";
    grid.querySelectorAll(".new").forEach((cell) => cell.remove());
    if (entry.operation === "insert")
      for (let k = 0; k < 4; k++)
        grid.insertAdjacentHTML(
          "beforeend",
          `<i class="cell new" style="--i:${CELLS + k}"></i>`,
        );
    void grid.offsetWidth;
    grid.style.setProperty("--d", `${duration}ms`);
    grid.classList.add("op-" + entry.operation);
    setTimeout(() => {
      side.querySelector(".side-ms").textContent = " · " + ms(entry.ms[runner]);
      side.classList.add("done");
    }, duration);
  }
  await wait(longest + 150);
  if (entry.skipped) {
    $("#caption").textContent = `${entry.attacker} ist kampfunfähig.`;
    await wait(500);
    return;
  }
  $(`#side-${entry.side} .fighter`).classList.add("lunge");
  $(`#side-${other} .fighter`).classList.add("hurt");
  $("#caption").innerHTML =
    `Faktor ${factor(entry.factor)} · <strong>${entry.damage} Schaden</strong>${entry.fainted ? " · kampfunfähig" : ""}`;
  await wait(700);
  for (const runner of ["player", "opponent"]) {
    $(`#side-${runner}`).classList.remove("done");
    $(`#side-${runner} .fighter`).classList.remove("lunge", "hurt");
  }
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
        `<button class="move" style="--type:${typeColors[m.type] || "#888"}" data-move="${m.id}"${battle.winner ? ' data-locked="1" disabled' : ""}><span class="move-name">${escapeHTML(m.name)}</span><span class="move-op">${escapeHTML(ops[m.type])}</span></button>`,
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
    const battle = (await api(path, data)).battle;
    if (path === "/api/battle/attack")
      for (const entry of battle.log.filter(
        (e) => e.turn === battle.turn && !e.enters,
      ))
        await playHit(entry);
    $("#caption").textContent = "";
    render(battle);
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
