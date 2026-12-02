"""Opt-in integration tests against the local running dashboard server."""

import json
import os
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pokelab.stores import VARIANTS


@unittest.skipUnless(
    os.getenv("RUN_HTTP_TESTS") == "1", "Start server; set RUN_HTTP_TESTS=1"
)
class HTTPTests(unittest.TestCase):
    base = os.getenv("POKELAB_TEST_URL", "http://127.0.0.1:8000")

    def request(self, path, method="GET", data=None, headers=None):
        request = Request(
            self.base + path,
            method=method,
            data=None if data is None else json.dumps(data).encode(),
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.loads(response.read())

    def test_create_read_update_delete_every_variant(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant):
                suffix = "?variant=" + variant
                status, original = self.request("/api/captures" + suffix)
                self.assertEqual(status, 200)
                payload = {
                    "nickname": "HTTP-Test",
                    "level": 54,
                    "species_id": 4,
                    "region": "Kanto",
                    "move_ids": [1, 3],
                    "shiny": True,
                }
                status, created = self.request(
                    "/api/captures" + suffix, "POST", payload
                )
                self.assertEqual(status, 201)
                path = "/api/captures/" + str(created["id"]) + suffix
                try:
                    status, read = self.request(path)
                    self.assertEqual(read, created)
                    payload.update(
                        nickname="Edited", level=99, move_ids=[2, 4], species_id=2
                    )
                    status, updated = self.request(path, "PUT", payload)
                    self.assertEqual(status, 200)
                    self.assertEqual(updated["nickname"], "Edited")
                    self.assertEqual(updated["species"]["id"], 2)
                    self.assertEqual([m["id"] for m in updated["moves"]], [2, 4])
                    self.assertEqual(self.request(path)[1], updated)
                finally:
                    self.assertEqual(self.request(path, "DELETE", {})[0], 200)
                self.assertEqual(self.request(path)[0], 404)
                self.assertEqual(
                    self.request("/api/captures" + suffix)[1]["total"],
                    original["total"],
                )

    def test_invalid_requests_do_not_mutate(self):
        self.assertEqual(
            self.request(
                "/api/captures?variant=postgres",
                "POST",
                {"nickname": "bad", "level": 101},
            )[0],
            400,
        )
        self.assertEqual(self.request("/api/captures?variant=unknown")[0], 400)
        self.assertEqual(
            self.request("/api/benchmark", "POST", {"sizes": [100001]})[0], 400
        )
        self.assertEqual(
            self.request("/api/benchmark", "POST", {"variants": []})[0], 400
        )
        self.assertEqual(
            self.request(
                "/api/captures?variant=postgres",
                "POST",
                {},
                {"Origin": "https://unrelated.invalid"},
            )[0],
            403,
        )
        self.assertEqual(
            self.request("/api/health", headers={"Host": "unrelated.invalid"})[0], 403
        )
        self.assertEqual(self.request("/../requirements.txt")[0], 404)

    def test_reference_results_and_health(self):
        status, result = self.request("/api/results")
        self.assertEqual(status, 200)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(all(row["verified"] for row in result["rows"]))
        health = self.request("/api/health")[1]
        self.assertEqual(health, {"postgres": "online", "mongodb": "online"})


if __name__ == "__main__":
    unittest.main()
