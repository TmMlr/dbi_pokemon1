import os
import unittest
import uuid

from pokelab.battle import (
    MOVE_TYPES,
    OPERATIONS,
    SIZE,
    TYPE_OPERATIONS,
    Battle,
    damage,
    open_store,
)
from pokelab.domain import MOVES
from pokelab.stores import mongo_client


class FakeStore:
    """Stands in for a store; returns plausible results without a database."""

    def reset(self):
        self.count = 0

    def insert(self, records):
        self.count += len(records)
        return len(records)

    def find(self, filtered=False, projection=False, sort=False, identifier=None):
        return [{}] * (1 if identifier else self.count)

    def update(self, filtered):
        return self.count

    def delete(self):
        return 1

    def aggregate(self):
        return [{}]

    def close(self):
        pass


def play(battle):
    """Always pick the first move until the battle ends; return the turn count."""
    while not battle.winner:
        battle.attack(battle.active("player")["moves"][0]["id"])
        if battle.turn > 200:
            raise AssertionError("battle does not end")
    return battle.turn


class BattleLogicTests(unittest.TestCase):
    def test_every_move_maps_to_an_operation(self):
        self.assertEqual(set(MOVE_TYPES), {move["name"] for move in MOVES})
        self.assertEqual(set(MOVE_TYPES.values()), set(TYPE_OPERATIONS))
        self.assertLessEqual(set(TYPE_OPERATIONS.values()), set(OPERATIONS))

    def test_damage_scales_with_speed_and_is_clamped(self):
        self.assertEqual(damage(90, 1.0, 1.0), (1.0, 30))
        self.assertEqual(damage(90, 1.0, 1.5), (1.5, 45))
        self.assertEqual(damage(90, 1.0, 100.0), (2.0, 60))
        self.assertEqual(damage(90, 100.0, 1.0), (0.5, 15))
        self.assertEqual(damage(90, 0.0, 0.0)[0], 0.5)

    def test_seeded_battle_runs_to_a_winner(self):
        def make(seed):
            return Battle(
                {"player": "postgres", "opponent": "mongo_embedded"},
                lambda side, variant: FakeStore(),
                seed,
            )

        battle = make(3)
        self.assertEqual(battle.stores["player"].count, SIZE)
        play(battle)
        self.assertIn(battle.winner, ("player", "opponent"))
        loser = battle.sides["opponent" if battle.winner == "player" else "player"]
        self.assertTrue(all(member["hp"] == 0 for member in loser["team"]))
        self.assertEqual(make(3).sides, make(3).sides)
        with self.assertRaises(ValueError):
            battle.attack(1)


@unittest.skipUnless(
    os.getenv("RUN_POSTGRES_TESTS") == "1" and os.getenv("RUN_MONGO_TESTS") == "1",
    "Set RUN_POSTGRES_TESTS=1 and RUN_MONGO_TESTS=1 for a real battle",
)
class RealBattleTests(unittest.TestCase):
    def test_battle_against_every_mongo_variant_keeps_the_dataset(self):
        client = mongo_client()
        prefix = "pokelab_test_battle_" + uuid.uuid4().hex[:8] + "_"
        try:
            for variant in ("mongo_embedded", "mongo_referenced", "mongo_schema"):
                with self.subTest(variant=variant):
                    battle = Battle(
                        {"player": "postgres", "opponent": variant},
                        lambda side, v: open_store(side, v, lambda: client, prefix),
                        5,
                    )
                    try:
                        for operation in OPERATIONS:
                            for side in battle.stores:
                                battle.execute(side, operation, 1)
                                self.assertEqual(battle.stores[side].count(), SIZE)
                        play(battle)
                    finally:
                        battle.close()
        finally:
            for side in ("player", "opponent"):
                store = open_store(side, "postgres", None, prefix)
                store.drop()
                store.close()
                client.drop_database(prefix + side)
            client.close()
