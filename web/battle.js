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

// Each fighter is drawn as its database: a cylinder in the variant colour.
const dbLabels = {
  postgres: "SQL",
  mongo_embedded: "Embed",
  mongo_indexed: "Index",
  mongo_schema: "Schema",
  mongo_referenced: "Ref",
};
function database(variant) {
  const disk = (y) =>
    `<path d="M14 ${y}v14c0 7 16 12 36 12s36-5 36-12V${y}" fill="currentColor"/><ellipse cx="50" cy="${y}" rx="36" ry="12" fill="currentColor"/><ellipse cx="50" cy="${y}" rx="36" ry="12" fill="#fff" opacity=".25"/>`;
  return `<svg class="creature" viewBox="0 0 100 100" style="color:var(--${colors[variant]})" aria-hidden="true">${disk(62)}${disk(42)}${disk(22)}<text x="50" y="80" text-anchor="middle" font-size="13" font-weight="700" fill="#fff">${dbLabels[variant]}</text></svg>`;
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
    `<div class="fighter${lost ? " lost" : ""}">${database(state.variant)}</div>` +
    `<div class="status"><div class="status-top"><strong>${escapeHTML(active.nickname)}</strong><span>Lv. ${active.level}</span></div>` +
    `<div class="status-meta"><span class="fine">${escapeHTML(active.species.name)} · ${sideNames[side]}</span><ol class="team">${team}</ol></div>` +
    `<div class="hp" data-hp="${active.hp}" data-max="${active.max_hp}"><span class="hp-bar"><i style="width:${share(active)}%"></i></span><span class="hp-text">${active.hp}/${active.max_hp} KP</span></div>` +
    `<div class="side-db"><span class="swatch ${colors[state.variant]}"></span>${escapeHTML(state.name)}<span class="side-ms"></span></div>` +
    dataset() +
    `</div>`;
}

const wait = (time) => new Promise((resolve) => setTimeout(resolve, time));

// Plays one hit: both datasets run the operation, each animation lasting in
// proportion to that side's measured time, then the attacker strikes.
// A shot in the attack's type colour flies from the attacker's database to
// the defender's; it is cosmetic, the damage comes from the measurement.
function shoot(entry) {
  const other = entry.side === "player" ? "opponent" : "player";
  const arena = $("#arena").getBoundingClientRect();
  const centre = (side) => {
    const box = $(`#side-${side} .creature`).getBoundingClientRect();
    return [box.x + box.width / 2 - arena.x, box.y + box.height / 2 - arena.y];
  };
  const [x1, y1] = centre(entry.side),
    [x2, y2] = centre(other);
  const shot = document.createElement("i");
  shot.className = "shot";
  shot.style.setProperty("--type", typeColors[entry.type] || "#888");
  $("#arena").append(shot);
  return shot
    .animate(
      [
        { transform: `translate(${x1}px, ${y1}px) scale(0.4)` },
        { transform: `translate(${x2}px, ${y2}px) scale(1.2)` },
      ],
      { duration: 450, easing: "ease-in" },
    )
    .finished.then(() => shot.remove());
}

// The defender's HP bar drains by the hit's damage, with a floating number.
function drain(side, damage) {
  const hp = $(`#side-${side} .hp`);
  const left = Math.max(0, Number(hp.dataset.hp) - damage);
  hp.dataset.hp = left;
  hp.querySelector(".hp-bar i").style.width =
    `${(left / Number(hp.dataset.max)) * 100}%`;
  hp.querySelector(".hp-text").textContent = `${left}/${hp.dataset.max} KP`;
  hp.classList.toggle("low", left / Number(hp.dataset.max) < 0.25);
  const number = document.createElement("span");
  number.className = "damage";
  number.textContent = `−${damage}`;
  $(`#side-${side} .fighter`).append(number);
  number.addEventListener("animationend", () => number.remove());
}

async function playHit(entry) {
  // A fighter that fainted earlier in the turn does not attack.
  if (entry.skipped) return;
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
  $(`#side-${entry.side} .fighter`).classList.add("lunge");
  await shoot(entry);
  $(`#side-${other} .fighter`).classList.add("hurt");
  drain(other, entry.damage);
  $("#caption").innerHTML =
    `Faktor ${factor(entry.factor)} · <strong>${entry.damage} Schaden</strong>${entry.fainted ? " · kampfunfähig" : ""}`;
  await wait(900);
  if (entry.fainted) {
    $(`#side-${other} .fighter`).classList.add("faint");
    $("#caption").textContent = `${entry.defender} ist kampfunfähig.`;
    await wait(1200);
  }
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
    // A fainted fighter's replacement slides in after the turn.
    if (path === "/api/battle/attack")
      for (const entry of battle.log.filter(
        (e) => e.turn === battle.turn && e.enters,
      )) {
        $(`#side-${entry.side} .fighter`).classList.add("enter");
        $("#caption").textContent = `${entry.enters} kommt in den Kampf.`;
        await wait(900);
        $("#caption").textContent = "";
      }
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
