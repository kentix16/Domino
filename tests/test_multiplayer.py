import os
import sqlite3
import tempfile
import unittest

from domino_web import create_app
from domino_web.game_state import ROOMS
from game.models import Tile


class MultiplayerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database_path = os.path.join(self.temp_dir.name, "test.sqlite3")
        self.app = create_app(
            {
                "DATABASE": database_path,
                "SECRET_KEY": "test-secret",
                "TESTING": True,
            }
        )
        ROOMS.clear()
        self.host = self.app.test_client()
        self.player_two = self.app.test_client()
        self.player_three = self.app.test_client()

    def tearDown(self):
        ROOMS.clear()
        self.temp_dir.cleanup()

    def register(self, client, username, password="secure-pass-123"):
        response = client.post(
            "/api/register",
            json={"username": username, "password": password},
        )
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def test_application_uses_separate_auth_game_and_page_blueprints(self):
        self.assertEqual(
            set(self.app.blueprints),
            {"auth", "games", "pages"},
        )

    def create_started_game(self):
        self.register(self.host, "Alice")
        self.register(self.player_two, "Bob")
        self.register(self.player_three, "Charlie")
        waiting = self.host.post("/api/new", json={}).get_json()
        self.assertFalse(waiting["started"])
        self.assertNotIn("hand", waiting)

        self.player_two.post(
            "/api/join", json={"room_code": waiting["room_code"]}
        )
        started = self.player_three.post(
            "/api/join", json={"room_code": waiting["room_code"]}
        ).get_json()
        self.assertTrue(started["started"])
        return waiting["room_code"]

    def test_account_creation_hashes_password_and_login_checks_it(self):
        self.register(self.host, "Alice")

        database = sqlite3.connect(self.app.config["DATABASE"])
        try:
            password_hash = database.execute(
                "SELECT password_hash FROM users WHERE username = ?",
                ("Alice",),
            ).fetchone()[0]
        finally:
            database.close()
        self.assertNotEqual(password_hash, "secure-pass-123")

        duplicate = self.player_two.post(
            "/api/register",
            json={"username": "alice", "password": "secure-pass-123"},
        )
        self.assertEqual(duplicate.status_code, 409)

        self.host.post("/api/logout", json={})
        wrong_password = self.host.post(
            "/api/login",
            json={"username": "Alice", "password": "incorrect-password"},
        )
        self.assertEqual(wrong_password.status_code, 401)

        login = self.host.post(
            "/api/login",
            json={"username": "alice", "password": "secure-pass-123"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.get_json()["username"], "Alice")

    def test_registration_requires_a_valid_username_and_long_password(self):
        response = self.host.post(
            "/api/register",
            json={"username": "ab", "password": "short"},
        )
        self.assertEqual(response.status_code, 400)

    def test_game_starts_for_three_authenticated_players_with_private_hands(self):
        self.create_started_game()
        states = [
            self.host.get("/api/state").get_json(),
            self.player_two.get("/api/state").get_json(),
            self.player_three.get("/api/state").get_json(),
        ]

        self.assertEqual([len(state["hand"]) for state in states], [7, 7, 7])
        hands = [
            {(tile["a"], tile["b"]) for tile in state["hand"]}
            for state in states
        ]
        self.assertTrue(hands[0].isdisjoint(hands[1]))
        self.assertTrue(hands[0].isdisjoint(hands[2]))
        self.assertTrue(hands[1].isdisjoint(hands[2]))
        self.assertEqual(len(states[0]["players"]), 3)

    def test_turn_moves_are_shared_and_out_of_turn_play_is_rejected(self):
        self.create_started_game()
        host_state = self.host.get("/api/state").get_json()
        tile = host_state["hand"][0]

        rejected = self.player_two.post(
            "/api/play",
            json={"a": tile["a"], "b": tile["b"], "side": "right"},
        )
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(rejected.get_json()["error"], "Ce n'est pas ton tour")

        played = self.host.post(
            "/api/play",
            json={"a": tile["a"], "b": tile["b"], "side": "right"},
        )
        self.assertEqual(played.status_code, 200)
        next_state = self.player_two.get("/api/state").get_json()
        self.assertEqual(next_state["board"], played.get_json()["board"])
        self.assertTrue(next_state["my_turn"])

    def test_same_account_cannot_join_twice(self):
        account = self.register(self.host, "Alice")
        room = self.host.post("/api/new", json={}).get_json()
        self.player_two.post(
            "/api/login",
            json={"username": account["username"], "password": "secure-pass-123"},
        )

        response = self.player_two.post(
            "/api/join", json={"room_code": room["room_code"]}
        )
        self.assertEqual(response.status_code, 409)

    def test_full_room_rejects_a_fourth_account(self):
        room_code = self.create_started_game()
        fourth_player = self.app.test_client()
        self.register(fourth_player, "Dina")
        response = fourth_player.post(
            "/api/join", json={"room_code": room_code}
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "Cette partie est déjà complète")

    def test_game_creation_requires_login(self):
        response = self.host.post("/api/new", json={})
        self.assertEqual(response.status_code, 401)

    def test_round_score_is_carried_into_a_new_round(self):
        room_code = self.create_started_game()
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        response = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        )
        state = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(state["finished"])
        self.assertEqual(state["round_number"], 2)
        self.assertEqual(state["last_round"]["winner"], "Alice")
        self.assertEqual(state["last_round"]["points"], 6)
        self.assertEqual(state["players"][0]["score"], 6)
        self.assertEqual(len(state["hand"]), 7)

    def test_first_player_to_120_wins_the_match(self):
        room_code = self.create_started_game()
        room = ROOMS[room_code]
        winner = room.players[0]
        room.scores[winner.id] = 114
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        response = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        )
        state = response.get_json()

        self.assertTrue(state["finished"])
        self.assertEqual(state["winner"], "Alice")
        self.assertEqual(state["players"][0]["score"], 20#)

    def test_blocked_round_is_won_by_lowest_hand_total(self):
        room_code = self.create_started_game()
        room = ROOMS[room_code]
        room.game.board = [Tile(6, 6)]
        room.game.players[0].hand = [Tile(0, 1)]
        room.game.players[1].hand = [Tile(2, 2)]
        room.game.players[2].hand = [Tile(3, 3)]

        self.host.post("/api/pass")
        self.player_two.post("/api/pass")
        response = self.player_three.post("/api/pass")
        state = response.get_json()

        self.assertFalse(state["finished"])
        self.assertTrue(state["last_round"]["blocked"])
        self.assertEqual(state["last_round"]["winner"], "Alice")
        self.assertEqual(state["last_round"]["points"], 10)
        self.assertEqual(state["players"][0]["score"], 10)

    def test_blocked_tie_awards_no_points(self):
        room_code = self.create_started_game()
        room = ROOMS[room_code]
        room.game.board = [Tile(6, 6)]
        room.game.players[0].hand = [Tile(0, 1)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(3, 3)]

        self.host.post("/api/pass")
        self.player_two.post("/api/pass")
        state = self.player_three.post("/api/pass").get_json()

        self.assertTrue(state["last_round"]["tied"])
        self.assertIsNone(state["last_round"]["winner"])
        self.assertTrue(all(player["score"] == 0 for player in state["players"]))


if __name__ == "__main__":
    unittest.main()
