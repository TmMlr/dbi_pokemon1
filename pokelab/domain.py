"""Deterministic, offline fixtures. One test case is one captured Pokémon.

Holds the species and move catalogs, the seeded capture generator and pure-Python
reference versions of the benchmark's filter, projection and aggregation.
benchmark.py checks every database result against these functions.
"""

from copy import deepcopy
import random

SPECIES = [
    {"id": i + 1, "name": name, "type": kind}
    for i, (name, kind) in enumerate(
        [
            ("Bulbasaur", "Grass"),
            ("Charmander", "Fire"),
            ("Squirtle", "Water"),
            ("Pikachu", "Electric"),
            ("Eevee", "Normal"),
            ("Gengar", "Ghost"),
            ("Snorlax", "Normal"),
            ("Dragonite", "Dragon"),
            ("Chikorita", "Grass"),
            ("Cyndaquil", "Fire"),
            ("Totodile", "Water"),
            ("Togepi", "Fairy"),
        ]
    )
]
MOVES = [
    {"id": i + 1, "name": name, "power": power}
    for i, (name, power) in enumerate(
        [
            ("Tackle", 40),
            ("Quick Attack", 40),
            ("Thunderbolt", 90),
            ("Ember", 40),
            ("Water Gun", 40),
            ("Vine Whip", 45),
            ("Shadow Ball", 80),
            ("Swift", 60),
            ("Dragon Pulse", 85),
            ("Body Slam", 85),
            ("Flamethrower", 90),
            ("Surf", 90),
            ("Razor Leaf", 55),
            ("Bite", 60),
            ("Dazzling Gleam", 80),
            ("Psychic", 90),
        ]
    )
]
REGIONS = ["Kanto", "Johto", "Hoenn", "Sinnoh"]


def generate(count: int, seed: int = 42, start_id: int = 1) -> list[dict]:
    """Generate captures with IDs from start_id; the same seed yields the same data."""
    if type(count) is not int or not 1 <= count <= 100_000:
        raise ValueError("count must be between 1 and 100000")
    rng = random.Random(seed)
    records = []
    for identifier in range(start_id, start_id + count):
        species = deepcopy(rng.choice(SPECIES))
        records.append(
            {
                "id": identifier,
                "nickname": f"{species['name']}-{identifier:06d}",
                "level": rng.randint(1, 100),
                "region": rng.choice(REGIONS),
                "shiny": rng.randrange(32) == 0,
                "favorite": False,
                "reviewed": False,
                "species": species,
                "moves": sorted(deepcopy(rng.sample(MOVES, 4)), key=lambda m: m["id"]),
            }
        )
    return records


def matches(record: dict) -> bool:
    """Reference for the benchmark filter: Kanto captures at level 50 or above."""
    return record["region"] == "Kanto" and record["level"] >= 50


def project(record: dict) -> dict:
    """Reference for the benchmark projection."""
    return {key: record[key] for key in ("id", "nickname", "level", "region")}


def aggregate(records: list[dict]) -> list[dict]:
    """Reference for the aggregation: count and level sum per species type."""
    groups = {}
    for record in records:
        group = groups.setdefault(
            record["species"]["type"], {"count": 0, "level_sum": 0}
        )
        group["count"] += 1
        group["level_sum"] += record["level"]
    return [{"type": kind, **value} for kind, value in sorted(groups.items())]


def make_capture(payload: dict, identifier: int) -> dict:
    """Strict UI contract; catalogs remain immutable in this experiment."""
    level = payload.get("level", 5)
    species_id = payload.get("species_id", 4)
    nickname = payload.get("nickname", "")
    region = payload.get("region", "Kanto")
    move_ids = payload.get("move_ids", [1, 2, 3, 8])
    shiny = payload.get("shiny", False)
    if type(level) is not int or not 1 <= level <= 100:
        raise ValueError("Level muss eine ganze Zahl zwischen 1 und 100 sein.")
    if type(species_id) is not int or not 1 <= species_id <= len(SPECIES):
        raise ValueError("Unbekannte Spezies.")
    if not isinstance(nickname, str) or not 1 <= len(nickname.strip()) <= 60:
        raise ValueError("Spitzname: 1–60 Zeichen.")
    if region not in REGIONS or type(shiny) is not bool:
        raise ValueError("Ungültige Region oder Shiny-Angabe.")
    if (
        not isinstance(move_ids, list)
        or not 1 <= len(move_ids) <= 4
        or any(type(i) is not int or not 1 <= i <= len(MOVES) for i in move_ids)
        or len(set(move_ids)) != len(move_ids)
    ):
        raise ValueError("Ein bis vier unterschiedliche Attacken erforderlich.")
    return {
        "id": identifier,
        "nickname": nickname.strip(),
        "level": level,
        "region": region,
        "shiny": shiny,
        "favorite": False,
        "reviewed": False,
        "species": deepcopy(SPECIES[species_id - 1]),
        "moves": [deepcopy(MOVES[i - 1]) for i in sorted(move_ids)],
    }
