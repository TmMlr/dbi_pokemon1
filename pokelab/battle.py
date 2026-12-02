"""Database battle: Pokémon moves run as real database operations. Written by an AI (Claude).

Each side is bound to one storage variant and owns a copy of the same 1,000 seeded
captures: the Postgres schemas pokelab_battle_player and pokelab_battle_opponent and
the Mongo databases of the same names. A move's type picks an operation, both sides
run it on their own copy, and the attacker hits harder the faster its database was.
server.py routes /api/battle and /api/battle/attack to handle(); web/battle.js is the UI.
"""

import random
import threading
import time

from .bench_service import BenchError
from .domain import generate
from .stores import SQL_FILTER, MongoStore, PostgresStore, VARIANTS

SIZE = 1000
INSERT_BATCH = 10
TEAM_SIZE = 3
LOG_LIMIT = 60
SIDES = ("player", "opponent")
NAMES = {
    "postgres": "PostgreSQL",
    "mongo_embedded": "MongoDB Embedded",
    "mongo_indexed": "MongoDB + Index",
    "mongo_schema": "MongoDB + Schema",
    "mongo_referenced": "MongoDB Referenced",
}

# The catalog's moves carry no type, so the battle assigns the canonical one.
MOVE_TYPES = {
    "Tackle": "Normal",
    "Quick Attack": "Normal",
    "Thunderbolt": "Electric",
    "Ember": "Fire",
    "Water Gun": "Water",
    "Vine Whip": "Grass",
    "Shadow Ball": "Ghost",
    "Swift": "Normal",
    "Dragon Pulse": "Dragon",
    "Body Slam": "Normal",
    "Flamethrower": "Fire",
    "Surf": "Water",
    "Razor Leaf": "Grass",
    "Bite": "Dark",
    "Dazzling Gleam": "Fairy",
    "Psychic": "Psychic",
}
TYPE_OPERATIONS = {
    "Fire": "insert",
    "Water": "update_filter",
    "Grass": "find_filter",
    "Electric": "aggregate",
    "Ghost": "delete_filter",
    "Normal": "find_projection",
    "Dragon": "find_sorted",
    "Fairy": "update_all",
    "Dark": "find_all",
    "Psychic": "find_id",
}

JOIN = "SELECT c.*,s.name,s.type FROM captures c JOIN species s ON c.species_id=s.id"
MOVES_QUERY = "SELECT … FROM capture_moves cm JOIN moves m ON cm.move_id=m.id WHERE cm.capture_id IN (…)"
MONGO_FILTER = '{region: "Kanto", level: {$gte: 50}}'
PROJECTION = "{_id: 0, id: 1, nickname: 1, level: 1, region: 1}"
LOOKUPS = "{$lookup: species}, {$unwind: '$species'}, {$lookup: moves}, {$project: …}"

# Each operation calls the same store method the benchmark times. sql and mongo show
# the statement it sends; referenced replaces mongo where that variant needs $lookup.
# Writes run on the pristine dataset and reset it afterwards, outside the measurement,
# so every turn starts from the same 1,000 captures.
OPERATIONS = {
    "insert": {
        "label": f"Insert · {INSERT_BATCH} Fänge",
        "write": True,
        "run": lambda store, target: store.insert(
            generate(INSERT_BATCH, seed=target, start_id=SIZE + 1)
        ),
        "sql": f"COPY captures FROM STDIN  -- {INSERT_BATCH} Zeilen\n"
        f"COPY capture_moves FROM STDIN  -- {INSERT_BATCH * 4} Zeilen",
        "mongo": f"db.captures.insertMany([…])  // {INSERT_BATCH} Dokumente",
    },
    "update_filter": {
        "label": "Update · mit Filter",
        "write": True,
        "run": lambda store, target: store.update(True),
        "sql": "UPDATE captures SET favorite=true WHERE " + SQL_FILTER,
        "mongo": f"db.captures.updateMany({MONGO_FILTER}, {{$set: {{favorite: true}}}})",
    },
    "update_all": {
        "label": "Update · ohne Filter",
        "write": True,
        "run": lambda store, target: store.update(False),
        "sql": "UPDATE captures SET reviewed=true",
        "mongo": "db.captures.updateMany({}, {$set: {reviewed: true}})",
    },
    "delete_filter": {
        "label": "Delete · mit Filter",
        "write": True,
        "run": lambda store, target: store.delete(),
        "sql": "DELETE FROM captures WHERE "
        + SQL_FILTER
        + "  -- capture_moves per CASCADE",
        "mongo": f"db.captures.deleteMany({MONGO_FILTER})",
    },
    "find_all": {
        "label": "Find · ohne Filter",
        "run": lambda store, target: store.find(),
        "sql": JOIN + "\n" + MOVES_QUERY,
        "mongo": "db.captures.find({}, {_id: 0})",
        "referenced": f"db.captures.aggregate([{{$match: {{}}}}, {LOOKUPS}])",
    },
    "find_filter": {
        "label": "Find · mit Filter",
        "run": lambda store, target: store.find(filtered=True),
        "sql": JOIN + " WHERE " + SQL_FILTER + "\n" + MOVES_QUERY,
        "mongo": f"db.captures.find({MONGO_FILTER}, {{_id: 0}})",
        "referenced": f"db.captures.aggregate([{{$match: {MONGO_FILTER}}}, {LOOKUPS}])",
    },
    "find_projection": {
        "label": "Find · mit Projektion",
        "run": lambda store, target: store.find(filtered=True, projection=True),
        "sql": "SELECT c.id,c.nickname,c.level,c.region FROM captures c WHERE "
        + SQL_FILTER,
        "mongo": f"db.captures.find({MONGO_FILTER}, {PROJECTION})",
    },
    "find_sorted": {
        "label": "Find · sortiert",
        "run": lambda store, target: store.find(True, True, True),
        "sql": "SELECT c.id,c.nickname,c.level,c.region FROM captures c WHERE "
        + SQL_FILTER
        + " ORDER BY c.level DESC,c.id ASC",
        "mongo": f"db.captures.find({MONGO_FILTER}, {PROJECTION})"
        ".sort({level: -1, id: 1})",
    },
    "aggregate": {
        "label": "Aggregation · nach Typ",
        "run": lambda store, target: store.aggregate(),
        "sql": "SELECT s.type,COUNT(*),SUM(c.level) FROM captures c "
        "JOIN species s ON c.species_id=s.id GROUP BY s.type",
        "mongo": "db.captures.aggregate([{$group: {_id: '$species.type', "
        "count: {$sum: 1}, level_sum: {$sum: '$level'}}}, {$sort: {type: 1}}])",
        "referenced": "db.captures.aggregate([{$lookup: species}, {$unwind: '$species'}, "
        "{$group: {_id: '$species.type', …}}, {$sort: {type: 1}}])",
    },
    "find_id": {
        "label": "Find · per ID (Ziel)",
        "run": lambda store, target: store.find(identifier=target),
        "sql": JOIN + " WHERE c.id={target}\n" + MOVES_QUERY,
        "mongo": "db.captures.find({{_id: {target}}}, {{_id: 0}})",
        "referenced": "db.captures.aggregate([{{$match: {{_id: {target}}}}}, "
        + LOOKUPS.replace("{", "{{").replace("}", "}}")
        + "])",
    },
}


def opposite(side):
    return "opponent" if side == "player" else "player"


def query_text(operation, variant, target):
    """Return the statement an operation sends to this variant."""
    spec = OPERATIONS[operation]
    if variant == "postgres":
        text = spec["sql"]
    elif variant == "mongo_referenced":
        text = spec.get("referenced", spec["mongo"])
    else:
        text = spec["mongo"]
    return text.format(target=target) if operation == "find_id" else text


def damage(power, own_ms, other_ms):
    """Return the speed factor (other ÷ own time, clamped to 0.5–2) and the damage."""
    factor = min(2.0, max(0.5, other_ms / max(own_ms, 0.001)))
    return factor, max(1, round(power * factor / 3))


def fighter(capture):
    """Turn a capture into a team member with HP and typed moves."""
    return {
        "id": capture["id"],
        "nickname": capture["nickname"],
        "species": capture["species"],
        "level": capture["level"],
        "hp": 60 + capture["level"] // 2,
        "max_hp": 60 + capture["level"] // 2,
        "moves": [
            {
                **move,
                "type": MOVE_TYPES[move["name"]],
                "operation": TYPE_OPERATIONS[MOVE_TYPES[move["name"]]],
            }
            for move in capture["moves"]
        ],
    }


def open_store(side, variant, get_client, prefix="pokelab_battle_"):
    """Open a side's store; both sides use separate schemas even for the same variant."""
    if variant == "postgres":
        return PostgresStore(prefix + side)
    return MongoStore(get_client(), prefix + side, variant)


class Battle:
    """One battle between two stores; open_store(side, variant) opens each side's store."""

    def __init__(self, variants, open_store, seed):
        self.seed = seed
        self.rng = random.Random(seed)
        self.dataset = generate(SIZE)
        picks = self.rng.sample(self.dataset, TEAM_SIZE * 2)
        self.stores, self.sides = {}, {}
        try:
            for index, side in enumerate(SIDES):
                self.stores[side] = open_store(side, variants[side])
                self.restore(self.stores[side])
                team = picks[index * TEAM_SIZE : (index + 1) * TEAM_SIZE]
                self.sides[side] = {
                    "variant": variants[side],
                    "name": NAMES[variants[side]],
                    "active": 0,
                    "team": [fighter(capture) for capture in team],
                }
        except Exception:
            self.close()
            raise
        self.turn = 0
        self.winner = None
        self.log = []

    def restore(self, store):
        store.reset()
        store.insert(self.dataset)

    def active(self, side):
        state = self.sides[side]
        return state["team"][state["active"]]

    def execute(self, side, operation, target):
        """Time one store method on a side; writes reset the dataset afterwards."""
        store = self.stores[side]
        started = time.perf_counter_ns()
        result = OPERATIONS[operation]["run"](store, target)
        elapsed = (time.perf_counter_ns() - started) / 1e6
        if OPERATIONS[operation].get("write"):
            self.restore(store)
        return elapsed, result if isinstance(result, int) else len(result)

    def attack(self, move_id):
        """Play one turn: the player's chosen move and a random opponent move."""
        if self.winner:
            raise ValueError("Der Kampf ist vorbei. Starte einen neuen Kampf.")
        player = self.active("player")
        move = next((m for m in player["moves"] if m["id"] == move_id), None)
        if move is None:
            raise ValueError("Diese Attacke kennt das aktive Pokémon nicht.")
        self.turn += 1
        chosen = {
            "player": move,
            "opponent": self.rng.choice(self.active("opponent")["moves"]),
        }

        # Both databases run each move's operation; the attacker's speed factor
        # compares its own time with the defender's time for the same operation.
        hits = []
        for side in SIDES:
            other = opposite(side)
            target = self.active(other)
            operation = chosen[side]["operation"]
            ms, rows = {}, {}
            for runner in (side, other):
                ms[runner], rows[runner] = self.execute(runner, operation, target["id"])
            factor, amount = damage(chosen[side]["power"], ms[side], ms[other])
            hits.append(
                {
                    "turn": self.turn,
                    "side": side,
                    "attacker": self.active(side)["nickname"],
                    "defender": target["nickname"],
                    "move": chosen[side]["name"],
                    "power": chosen[side]["power"],
                    "type": chosen[side]["type"],
                    "operation": operation,
                    "label": OPERATIONS[operation]["label"],
                    "queries": {
                        runner: query_text(
                            operation, self.sides[runner]["variant"], target["id"]
                        )
                        for runner in SIDES
                    },
                    "ms": ms,
                    "rows": rows,
                    "factor": factor,
                    "damage": amount,
                }
            )

        # The side whose database won its race by the larger factor moves first;
        # a Pokémon that faints before its move does not attack.
        hits.sort(key=lambda hit: -hit["factor"])
        fighters = {side: self.active(side) for side in SIDES}
        for hit in hits:
            attacker = fighters[hit["side"]]
            defender = fighters[opposite(hit["side"])]
            if attacker["hp"] == 0:
                hit.update(skipped=True, damage=0)
            else:
                defender["hp"] = max(0, defender["hp"] - hit["damage"])
                hit["fainted"] = defender["hp"] == 0
            self.log.append(hit)

        for side in SIDES:
            state = self.sides[side]
            if fighters[side]["hp"] > 0:
                continue
            if state["active"] + 1 < TEAM_SIZE:
                state["active"] += 1
                self.log.append(
                    {
                        "turn": self.turn,
                        "side": side,
                        "enters": self.active(side)["nickname"],
                    }
                )
            else:
                self.winner = opposite(side)
        self.log = self.log[-LOG_LIMIT:]

    def state(self):
        return {
            "seed": self.seed,
            "turn": self.turn,
            "winner": self.winner,
            "sides": self.sides,
            "log": self.log,
        }

    def close(self):
        for store in self.stores.values():
            store.close()


def catalog():
    """Describe the variants and the fixed type table for the UI."""
    return {
        "size": SIZE,
        "variants": [{"id": v, "name": NAMES[v]} for v in VARIANTS],
        "types": [
            {
                "type": kind,
                "operation": operation,
                "label": OPERATIONS[operation]["label"],
                "moves": [m for m, t in MOVE_TYPES.items() if t == kind],
            }
            for kind, operation in TYPE_OPERATIONS.items()
        ],
    }


BATTLE = None
LOCK = threading.Lock()


def handle(method, path, payload, gate, get_client):
    """Serve /api/battle*; return (body, status).

    LOCK serializes battle requests. Writes also take the benchmark gate without
    waiting, so no battle runs alongside a benchmark or workbench job.
    """
    global BATTLE
    if method == "GET" and path == "/api/battle":
        with LOCK:
            return {"catalog": catalog(), "battle": BATTLE and BATTLE.state()}, 200
    if method != "POST" or path not in ("/api/battle", "/api/battle/attack"):
        return {"error": "Battle-Route nicht gefunden."}, 404
    with LOCK:
        if not gate.acquire(blocking=False):
            raise BenchError("Während eines Benchmarks ist der Kampf gesperrt.", 409)
        try:
            if path == "/api/battle":
                variants = {
                    "player": payload.get("player", "postgres"),
                    "opponent": payload.get("opponent", "mongo_embedded"),
                }
                seed = payload.get("seed", random.randrange(1_000_000))
                if any(v not in VARIANTS for v in variants.values()):
                    raise ValueError("Unbekannte Variante.")
                if type(seed) is not int:
                    raise ValueError("Seed muss eine ganze Zahl sein.")
                if BATTLE:
                    BATTLE.close()
                    BATTLE = None
                BATTLE = Battle(
                    variants,
                    lambda side, variant: open_store(side, variant, get_client),
                    seed,
                )
                return {"battle": BATTLE.state()}, 201
            if BATTLE is None:
                raise BenchError("Kein Kampf aktiv.", 409)
            move_id = payload.get("move_id")
            if type(move_id) is not int:
                raise ValueError("move_id muss eine ganze Zahl sein.")
            BATTLE.attack(move_id)
            return {"battle": BATTLE.state()}, 200
        finally:
            gate.release()
