import base64
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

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
                "LIVEKIT_URL": "wss://voice.example.test",
                "LIVEKIT_API_KEY": "test-api-key",
                "LIVEKIT_API_SECRET": "test-livekit-api-secret-for-testing-only",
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

    def create_started_game(self, normalize=True, rules=None):
        self.register(self.host, "Alice")
        self.register(self.player_two, "Bob")
        self.register(self.player_three, "Charlie")
        game_rules = {"date_points_direct_win": False}
        game_rules.update(rules or {})
        waiting = self.host.post("/api/new", json=game_rules).get_json()
        self.assertFalse(waiting["started"])
        self.assertNotIn("hand", waiting)

        self.player_two.post(
            "/api/join", json={"room_code": waiting["room_code"]}
        )
        started = self.player_three.post(
            "/api/join", json={"room_code": waiting["room_code"]}
        ).get_json()
        self.assertTrue(started["started"])
        if normalize:
            room = ROOMS[waiting["room_code"]]
            room.game.current_idx = 0
            room.game.opening_tile = None
            room.starter_index = 0
        return waiting["room_code"]

    def test_livekit_token_is_scoped_to_the_current_player_and_room(self):
        room_code = self.create_started_game()
        host_state = self.host.get("/api/state").get_json()
        host_id = next(
            player["player_key"]
            for player in host_state["players"]
            if player["is_me"]
        )

        response = self.host.get("/api/voice/token")

        self.assertEqual(response.status_code, 200, response.get_json())
        payload = response.get_json()
        token_payload = payload["token"].split(".")[1]
        token_payload += "=" * (-len(token_payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(token_payload))
        self.assertEqual(payload["url"], "wss://voice.example.test")
        self.assertEqual(claims["sub"], host_id)
        self.assertEqual(claims["video"]["room"], f"domino-{room_code}")
        self.assertTrue(claims["video"]["roomJoin"])
        self.assertTrue(claims["video"]["canPublish"])
        self.assertTrue(claims["video"]["canSubscribe"])
        self.assertEqual(
            claims["video"]["canPublishSources"],
            ["microphone"],
        )

    def test_livekit_token_requires_server_credentials(self):
        self.create_started_game()
        self.app.config["LIVEKIT_API_SECRET"] = ""

        response = self.host.get("/api/voice/token")

        self.assertEqual(response.status_code, 503)

    def test_leaving_active_game_notifies_players_and_returns_them_to_lobby(self):
        room_code = self.create_started_game()

        response = self.host.post("/api/leave", json={})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["room_closed"])
        self.assertEqual(self.host.get("/api/state").status_code, 204)
        blocked_move = self.player_two.post(
            "/api/pass",
            json={"after_move": 0},
        )
        self.assertEqual(blocked_move.status_code, 410)

        bob_notice = self.player_two.get("/api/state")
        charlie_notice = self.player_three.get("/api/state")

        self.assertEqual(
            bob_notice.get_json(),
            {"room_closed": True, "ended_by": "Alice"},
        )
        self.assertEqual(
            charlie_notice.get_json(),
            {"room_closed": True, "ended_by": "Alice"},
        )
        self.assertNotIn(room_code, ROOMS)
        self.assertEqual(self.player_two.get("/api/state").status_code, 204)
        self.assertEqual(self.player_three.get("/api/state").status_code, 204)

    def test_logging_out_during_active_game_notifies_remaining_players(self):
        self.create_started_game()

        response = self.host.post("/api/logout", json={})

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])
        for client in (self.player_two, self.player_three):
            notice = client.get("/api/state")
            self.assertEqual(
                notice.get_json(),
                {"room_closed": True, "ended_by": "Alice"},
            )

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

    def test_initial_starter_has_the_smallest_double_and_must_open_with_it(self):
        room_code = self.create_started_game(normalize=False)
        room = ROOMS[room_code]
        dealt_doubles = [
            (tile.a, player)
            for player in room.players
            for tile in player.hand
            if tile.a == tile.b
        ]
        if dealt_doubles:
            smallest_value = min(value for value, _ in dealt_doubles)
            expected_player = next(
                player for value, player in dealt_doubles if value == smallest_value
            )
            self.assertEqual(room.game.current_player.id, expected_player.id)
            self.assertEqual(room.game.opening_tile, Tile(smallest_value, smallest_value))
        else:
            self.assertEqual(room.game.current_idx, 0)
            self.assertIsNone(room.game.opening_tile)

        room.game.players[0].hand = [Tile(3, 3), Tile(0, 4)]
        room.game.players[1].hand = [Tile(1, 1), Tile(2, 5)]
        room.game.players[2].hand = [Tile(2, 2), Tile(4, 5)]
        room.game.choose_opening_player_by_smallest_double()
        room.starter_index = room.game.current_idx

        self.assertEqual(room.game.current_player.name, "Bob")
        self.assertEqual(room.game.opening_tile, Tile(1, 1))

        wrong_opening = self.player_two.post(
            "/api/play", json={"a": 2, "b": 5, "side": "right"}
        )
        self.assertEqual(wrong_opening.status_code, 400)
        self.assertEqual(
            wrong_opening.get_json()["error"],
            "Tu dois commencer avec le plus petit double",
        )

        opened = self.player_two.post(
            "/api/play", json={"a": 1, "b": 1, "side": "right"}
        )
        self.assertEqual(opened.status_code, 200)
        self.assertEqual(opened.get_json()["board"], [{"a": 1, "b": 1}])

    def test_starting_player_rotates_clockwise_after_a_round(self):
        room_code = self.create_started_game()
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1), Tile(3, 4)]
        room.game.players[2].hand = [Tile(2, 3)]

        result = self.host.post(
            "/api/play", json={"a": 1, "b": 2, "side": "right"}
        )
        state = result.get_json()

        self.assertEqual(result.status_code, 200)
        self.assertEqual(state["round_number"], 2)
        self.assertEqual(room.starter_index, 1)
        self.assertEqual(room.game.current_player.name, "Bob")
        self.assertEqual(
            [player["is_current"] for player in state["players"]],
            [False, True, False],
        )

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

    def test_move_events_are_delivered_once_with_player_relative_identity(self):
        self.create_started_game()
        tile = self.host.get("/api/state").get_json()["hand"][0]

        played = self.host.post(
            "/api/play",
            json={
                "a": tile["a"],
                "b": tile["b"],
                "side": "right",
                "after_move": 0,
            },
        )
        self.assertEqual(played.status_code, 200)
        own_event = played.get_json()["moves"][0]
        self.assertTrue(own_event["is_me"])
        self.assertEqual(own_event["sequence"], 1)

        other_player_state = self.player_two.get(
            "/api/state?after_move=0"
        ).get_json()
        remote_event = other_player_state["moves"][0]
        self.assertFalse(remote_event["is_me"])
        self.assertEqual(remote_event["player_name"], "Alice")
        self.assertEqual(remote_event["index"], 0)
        self.assertEqual(remote_event["board"], played.get_json()["board"])

        consumed = self.player_two.get("/api/state?after_move=1").get_json()
        self.assertEqual(consumed["moves"], [])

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

    def test_calendar_day_direct_win_is_enabled_by_default(self):
        self.register(self.host, "Alice")

        state = self.host.post("/api/new", json={}).get_json()

        self.assertTrue(state["date_points_direct_win"])

    def test_match_history_is_per_user_and_includes_opponents(self):
        room_code = self.create_started_game(
            rules={"score_target": 1, "zero_opponents_target": 1}
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        finished = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        )
        self.assertTrue(finished.get_json()["finished"])

        alice_history = self.host.get("/api/history").get_json()["matches"]
        bob_history = self.player_two.get("/api/history").get_json()["matches"]
        charlie_history = self.player_three.get("/api/history").get_json()["matches"]
        self.assertEqual(len(alice_history), 1)
        self.assertEqual(len(bob_history), 1)
        self.assertEqual(len(charlie_history), 1)
        self.assertEqual(alice_history[0]["result"], "won")
        self.assertEqual(alice_history[0]["opponents"], ["Bob", "Charlie"])
        self.assertEqual(alice_history[0]["winner_name"], "Alice")
        self.assertEqual(bob_history[0]["result"], "lost")
        self.assertEqual(bob_history[0]["opponents"], ["Alice", "Charlie"])
        self.assertEqual(charlie_history[0]["result"], "lost")
        self.assertEqual(charlie_history[0]["opponents"], ["Alice", "Bob"])

        self.host.post("/api/logout", json={})
        self.host.post(
            "/api/login",
            json={"username": "Alice", "password": "secure-pass-123"},
        )
        self.assertEqual(
            len(self.host.get("/api/history").get_json()["matches"]),
            1,
        )

    def test_history_requires_authentication(self):
        response = self.host.get("/api/history")
        self.assertEqual(response.status_code, 401)

    def test_creator_configures_and_shares_match_targets(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 150,
                "zero_opponents_target": 45,
                "minimum_points_to_activate": 25,
                "double_six_direct_win": False,
                "date_points_direct_win": True,
            }
        )
        waiting_state = self.host.get("/api/state").get_json()
        joined_state = self.player_two.get("/api/state").get_json()

        self.assertEqual(waiting_state["score_target"], 150)
        self.assertEqual(waiting_state["zero_opponents_target"], 45)
        self.assertEqual(waiting_state["minimum_points_to_activate"], 25)
        self.assertFalse(waiting_state["double_six_direct_win"])
        self.assertTrue(waiting_state["date_points_direct_win"])
        self.assertEqual(joined_state["score_target"], 150)
        self.assertEqual(joined_state["zero_opponents_target"], 45)
        self.assertEqual(joined_state["minimum_points_to_activate"], 25)
        self.assertFalse(joined_state["double_six_direct_win"])
        self.assertTrue(joined_state["date_points_direct_win"])
        self.assertEqual(
            [player["score"] for player in joined_state["players"]],
            [0, 0, 0],
        )
        self.assertEqual(ROOMS[room_code].score_target, 150)

    def test_game_creation_rejects_non_positive_or_non_integer_targets(self):
        self.register(self.host, "Alice")

        for rules in (
            {"score_target": 0},
            {"score_target": True},
            {"zero_opponents_target": 20.5},
            {"minimum_points_to_activate": -1},
            {"minimum_points_to_activate": 2.5},
            {"double_six_direct_win": 1},
            {"date_points_direct_win": 1},
        ):
            with self.subTest(rules=rules):
                response = self.host.post("/api/new", json=rules)
                self.assertEqual(response.status_code, 400)

    def test_zero_score_opponents_use_the_creator_configured_target(self):
        self.create_started_game(
            rules={"score_target": 100, "zero_opponents_target": 5}
        )
        room = ROOMS[self.host.get("/api/state").get_json()["room_code"]]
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
        self.assertEqual(state["players"][0]["score"], 6)
        self.assertEqual(state["players"][0]["target"], 5)

    def test_regular_target_applies_when_an_opponent_has_points(self):
        self.create_started_game(
            rules={"score_target": 100, "zero_opponents_target": 5}
        )
        room = ROOMS[self.host.get("/api/state").get_json()["room_code"]]
        room.scores[room.players[1].id] = 1
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        response = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        )
        state = response.get_json()

        self.assertFalse(state["finished"])
        self.assertEqual(state["players"][0]["score"], 6)
        self.assertEqual(state["players"][0]["target"], 100)

    def test_final_double_six_wins_the_match_immediately(self):
        self.create_started_game(
            rules={"score_target": 100, "zero_opponents_target": 100}
        )
        room = ROOMS[self.host.get("/api/state").get_json()["room_code"]]
        room.game.players[0].hand = [Tile(6, 6)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        response = self.host.post(
            "/api/play",
            json={"a": 6, "b": 6, "side": "right"},
        )
        state = response.get_json()

        self.assertTrue(state["finished"])
        self.assertEqual(state["winner"], "Alice")
        self.assertTrue(state["last_round"]["direct_win"])

    def test_double_six_direct_win_can_be_disabled(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 100,
                "zero_opponents_target": 100,
                "double_six_direct_win": False,
            }
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(6, 6)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        response = self.host.post(
            "/api/play",
            json={"a": 6, "b": 6, "side": "right"},
        )
        state = response.get_json()

        self.assertFalse(state["finished"])
        self.assertFalse(state["last_round"]["direct_win"])
        self.assertEqual(state["round_number"], 2)
        self.assertEqual(state["players"][0]["score"], 6)

    def test_round_points_matching_day_of_month_win_even_below_activation_threshold(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 100,
                "zero_opponents_target": 100,
                "minimum_points_to_activate": 25,
                "double_six_direct_win": False,
                "date_points_direct_win": True,
            }
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        with patch("domino_web.game_state.date") as mocked_date:
            mocked_date.today.return_value = date(2026, 12, 6)
            response = self.host.post(
                "/api/play",
                json={"a": 1, "b": 2, "side": "right"},
            )
        state = response.get_json()

        self.assertTrue(state["finished"])
        self.assertEqual(state["winner"], "Alice")
        self.assertTrue(state["last_round"]["direct_win"])
        self.assertEqual(state["last_round"]["direct_win_reason"], "date_points")
        self.assertEqual(state["last_round"]["round_points"], 6)
        self.assertEqual(state["last_round"]["points"], 0)
        self.assertEqual(state["players"][0]["score"], 0)

    def test_date_direct_win_requires_an_exact_match(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 100,
                "zero_opponents_target": 100,
                "minimum_points_to_activate": 25,
                "double_six_direct_win": False,
                "date_points_direct_win": True,
            }
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 4)]

        with patch("domino_web.game_state.date") as mocked_date:
            mocked_date.today.return_value = date(2026, 12, 6)
            response = self.host.post(
                "/api/play",
                json={"a": 1, "b": 2, "side": "right"},
            )
        state = response.get_json()

        self.assertFalse(state["finished"])
        self.assertEqual(state["last_round"]["round_points"], 7)
        self.assertFalse(state["last_round"]["direct_win"])
        self.assertEqual(state["players"][0]["score"], 0)

    def test_first_win_below_activation_threshold_awards_no_points(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 100,
                "zero_opponents_target": 100,
                "minimum_points_to_activate": 25,
            }
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(6, 6)]
        room.game.players[2].hand = [Tile(6, 5), Tile(1, 0)]

        response = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        )
        state = response.get_json()

        self.assertFalse(state["finished"])
        self.assertEqual(state["last_round"]["round_points"], 24)
        self.assertEqual(state["last_round"]["points"], 0)
        self.assertTrue(state["last_round"]["points_locked"])
        self.assertEqual(state["players"][0]["score"], 0)
        self.assertFalse(state["players"][0]["scoring_activated"])

        room.game.current_idx = 0
        room.game.players[0].hand = [Tile(0, 0)]
        room.game.players[1].hand = [Tile(1, 2)]
        room.game.players[2].hand = [Tile(0, 3)]
        second_win = self.host.post(
            "/api/play",
            json={"a": 0, "b": 0, "side": "right"},
        ).get_json()

        self.assertEqual(second_win["last_round"]["round_points"], 6)
        self.assertEqual(second_win["last_round"]["points"], 0)
        self.assertEqual(second_win["players"][0]["score"], 0)
        self.assertFalse(second_win["players"][0]["scoring_activated"])

    def test_qualifying_win_activates_future_points_for_that_player(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 100,
                "zero_opponents_target": 100,
                "minimum_points_to_activate": 25,
            }
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(6, 6)]
        room.game.players[2].hand = [Tile(6, 5), Tile(2, 1)]

        first_win = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        ).get_json()
        self.assertEqual(first_win["players"][0]["score"], 26)
        self.assertTrue(first_win["players"][0]["scoring_activated"])

        room.game.current_idx = 0
        room.game.players[0].hand = [Tile(0, 0)]
        room.game.players[1].hand = [Tile(1, 2)]
        room.game.players[2].hand = [Tile(0, 3)]
        second_win = self.host.post(
            "/api/play",
            json={"a": 0, "b": 0, "side": "right"},
        ).get_json()

        self.assertEqual(second_win["last_round"]["points"], 6)
        self.assertEqual(second_win["players"][0]["score"], 32)
        self.assertTrue(second_win["players"][0]["scoring_activated"])

    def test_creator_replay_offer_restarts_after_both_other_players_accept(self):
        room_code = self.create_started_game(
            rules={
                "score_target": 5,
                "zero_opponents_target": 5,
                "minimum_points_to_activate": 5,
            }
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]

        ended = self.host.post(
            "/api/play",
            json={"a": 1, "b": 2, "side": "right"},
        )
        self.assertTrue(ended.get_json()["finished"])

        forbidden_offer = self.player_two.post(
            "/api/replay", json={"action": "offer"}
        )
        self.assertEqual(forbidden_offer.status_code, 403)

        offered = self.host.post("/api/replay", json={"action": "offer"})
        self.assertTrue(offered.get_json()["replay"]["offered"])

        first_acceptance = self.player_two.post(
            "/api/replay", json={"action": "accept"}
        )
        self.assertEqual(first_acceptance.status_code, 200)
        self.assertTrue(first_acceptance.get_json()["finished"])
        self.assertEqual(
            first_acceptance.get_json()["replay"]["accepted_count"],
            1,
        )
        repeated_offer = self.host.post(
            "/api/replay", json={"action": "offer"}
        )
        self.assertEqual(
            repeated_offer.get_json()["replay"]["accepted_count"],
            1,
        )

        restarted = self.player_three.post(
            "/api/replay", json={"action": "accept"}
        )
        state = restarted.get_json()

        self.assertFalse(state["finished"])
        self.assertEqual(state["round_number"], 1)
        self.assertEqual([player["score"] for player in state["players"]], [0, 0, 0])
        self.assertFalse(any(player["scoring_activated"] for player in state["players"]))
        self.assertEqual(state["score_target"], 5)
        self.assertEqual(state["minimum_points_to_activate"], 5)
        self.assertFalse(state["replay"]["offered"])
        self.assertEqual(state["move_sequence"], ended.get_json()["move_sequence"])

    def test_declining_replay_cancels_the_offer(self):
        room_code = self.create_started_game(
            rules={"score_target": 1, "zero_opponents_target": 1}
        )
        room = ROOMS[room_code]
        room.game.players[0].hand = [Tile(1, 2)]
        room.game.players[1].hand = [Tile(0, 1)]
        room.game.players[2].hand = [Tile(2, 3)]
        self.host.post("/api/play", json={"a": 1, "b": 2, "side": "right"})
        self.host.post("/api/replay", json={"action": "offer"})

        declined = self.player_two.post(
            "/api/replay", json={"action": "decline"}
        )
        self.assertEqual(declined.status_code, 200)
        self.assertFalse(declined.get_json()["replay"]["offered"])
        self.assertEqual(declined.get_json()["replay"]["accepted_count"], 0)

        stale_acceptance = self.player_three.post(
            "/api/replay", json={"action": "accept"}
        )
        self.assertEqual(stale_acceptance.status_code, 409)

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
        self.assertEqual(
            self.host.get("/api/history").get_json()["matches"],
            [],
        )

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
        self.assertEqual(state["players"][0]["score"], 120)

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
