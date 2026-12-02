import json
from datetime import timedelta

from flask import Blueprint, current_app, jsonify, request, session
from livekit import api

from game.engine import DominoGame
from game.models import Player, Tile

from .auth import current_username
from .database import database
from .game_state import (
    LOCK,
    PLAYER_COUNT,
    ROOMS,
    SCORE_TARGET,
    Room,
    acknowledge_room_closure,
    clear_room_session,
    close_active_room,
    finish_round,
    new_room_code,
    record_move,
    restart_match,
    room_state,
    session_room,
)

game_bp = Blueprint("games", __name__)


def _json_data() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _record_match_history(room) -> None:
    if room.history_saved or room.match_winner_id is None:
        return

    winner = next(
        (player for player in room.players if player.id == room.match_winner_id),
        None,
    )
    if winner is None:
        raise RuntimeError("Le vainqueur de la partie est introuvable")

    with database() as connection:
        for player in room.players:
            account_id = room.account_ids.get(player.id)
            if account_id is None:
                raise RuntimeError(f"Compte manquant pour le joueur {player.name}")
            opponents = [
                opponent.name
                for opponent in room.players
                if opponent.id != player.id
            ]
            connection.execute(
                """
                INSERT OR IGNORE INTO match_history
                    (match_id, user_id, result, winner_name, opponents_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    room.match_id,
                    account_id,
                    "won" if player.id == winner.id else "lost",
                    winner.name,
                    json.dumps(opponents, ensure_ascii=False),
                ),
            )
    room.history_saved = True


def _finish_round_and_record(room) -> None:
    finish_round(room)
    _record_match_history(room)


def _active_game():
    if not session.get("user_id"):
        return None, None, (jsonify({"error": "Connecte-toi pour jouer"}), 401)
    room, player_id = session_room()
    if room is None:
        return None, None, (jsonify({"error": "Aucune partie associée à cette session"}), 400)
    if room.game is None:
        return None, None, (jsonify({"error": "En attente des trois joueurs"}), 409)
    if room.closed_by_name is not None:
        return (
            None,
            None,
            (jsonify({"error": "Un joueur a quitté la partie"}), 410),
        )
    if room.game.finished:
        return None, None, (jsonify({"error": "Cette partie est terminée"}), 409)
    return room, player_id, None


@game_bp.post("/new")
def api_new():
    username = current_username()
    if username is None:
        return jsonify({"error": "Connecte-toi pour créer une partie"}), 401

    data = _json_data()
    score_target = data.get("score_target", SCORE_TARGET)
    zero_opponents_target = data.get("zero_opponents_target", SCORE_TARGET)
    minimum_points_to_activate = data.get("minimum_points_to_activate", 0)
    double_six_direct_win = data.get("double_six_direct_win", True)
    date_points_direct_win = data.get("date_points_direct_win", True)
    if (
        not isinstance(score_target, int)
        or isinstance(score_target, bool)
        or score_target < 1
        or not isinstance(zero_opponents_target, int)
        or isinstance(zero_opponents_target, bool)
        or zero_opponents_target < 1
        or not isinstance(minimum_points_to_activate, int)
        or isinstance(minimum_points_to_activate, bool)
        or minimum_points_to_activate < 0
        or not isinstance(double_six_direct_win, bool)
        or not isinstance(date_points_direct_win, bool)
    ):
        return (
            jsonify(
                {"error": "Les règles de la partie sont invalides"}
            ),
            400,
        )
    with LOCK:
        current_room, _ = session_room()
        if current_room is not None and current_room.game is not None and not current_room.game.finished:
            return jsonify({"error": "Termine la partie en cours avant d’en créer une autre"}), 409
        clear_room_session()
        code = new_room_code()
        player = Player.create(username)
        room = Room(
            code=code,
            players=[player],
            creator_id=player.id,
            account_ids={player.id: session["user_id"]},
            scores={player.id: 0},
            minimum_points_to_activate=minimum_points_to_activate,
            score_target=score_target,
            zero_opponents_target=zero_opponents_target,
            double_six_direct_win=double_six_direct_win,
            date_points_direct_win=date_points_direct_win,
        )
        ROOMS[code] = room
        session["room_code"] = code
        session["player_id"] = player.id
        return jsonify(room_state(room, player.id))


@game_bp.post("/join")
def api_join():
    username = current_username()
    if username is None:
        return jsonify({"error": "Connecte-toi pour rejoindre une partie"}), 401
    code = str(_json_data().get("room_code", "")).strip().upper()

    with LOCK:
        room = ROOMS.get(code)
        if room is None:
            return jsonify({"error": "Code de partie introuvable"}), 404

        current_room, current_player_id = session_room()
        if current_room is room:
            return jsonify(room_state(room, current_player_id))
        if current_room is not None and current_room.game is not None and not current_room.game.finished:
            return jsonify({"error": "Termine la partie en cours avant d’en rejoindre une autre"}), 409
        if any(player.name.casefold() == username.casefold() for player in room.players):
            return jsonify({"error": "Ce compte est déjà dans cette partie"}), 409
        if room.game is not None or len(room.players) >= PLAYER_COUNT:
            return jsonify({"error": "Cette partie est déjà complète"}), 400

        clear_room_session()
        player = Player.create(username)
        room.players.append(player)
        room.account_ids[player.id] = session["user_id"]
        room.scores[player.id] = 0
        if len(room.players) == PLAYER_COUNT:
            room.game = DominoGame(room.players, choose_smallest_double=True)
            room.starter_index = room.game.current_idx

        session["room_code"] = room.code
        session["player_id"] = player.id
        return jsonify(room_state(room, player.id))


@game_bp.post("/leave")
def api_leave():
    with LOCK:
        room, player_id = session_room()
        if room is not None and room.game is not None and not room.game.finished:
            leaver_name = close_active_room(room, player_id)
            acknowledge_room_closure(room, player_id)
            clear_room_session()
            return jsonify(
                {"ok": True, "room_closed": True, "ended_by": leaver_name}
            )
        if room is not None and room.closed_by_name is not None:
            leaver_name = room.closed_by_name
            acknowledge_room_closure(room, player_id)
            clear_room_session()
            return jsonify(
                {"ok": True, "room_closed": True, "ended_by": leaver_name}
            )
        clear_room_session()
    return jsonify({"ok": True})


@game_bp.get("/state")
def api_state():
    if not session.get("user_id"):
        return "", 204
    with LOCK:
        room, player_id = session_room()
        if room is None:
            return "", 204
        if room.closed_by_name is not None:
            ended_by = room.closed_by_name
            acknowledge_room_closure(room, player_id)
            clear_room_session()
            return jsonify({"room_closed": True, "ended_by": ended_by})
        _record_match_history(room)
        raw_after_move = request.args.get("after_move")
        try:
            after_move = (
                room.move_sequence
                if raw_after_move is None
                else max(0, int(raw_after_move))
            )
        except ValueError:
            return jsonify({"error": "Numéro de coup invalide"}), 400
        return jsonify(room_state(room, player_id, after_move))


@game_bp.get("/voice/token")
def api_voice_token():
    if not session.get("user_id"):
        return jsonify({"error": "Connecte-toi pour utiliser le chat vocal"}), 401

    with LOCK:
        room, player_id = session_room()
        if room is None:
            return jsonify({"error": "Aucune partie associée à cette session"}), 400
        if room.game is None:
            return jsonify({"error": "La partie n’a pas encore commencé"}), 409
        if room.closed_by_name is not None:
            return jsonify({"error": "Un joueur a quitté la partie"}), 410
        livekit_url = current_app.config.get("LIVEKIT_URL")
        api_key = current_app.config.get("LIVEKIT_API_KEY")
        api_secret = current_app.config.get("LIVEKIT_API_SECRET")
        if not all(
            isinstance(value, str) and value.strip()
            for value in (livekit_url, api_key, api_secret)
        ):
            return jsonify({"error": "Le service vocal n’est pas configuré"}), 503

        token = (
            api.AccessToken(api_key, api_secret)
            .with_identity(player_id)
            .with_ttl(timedelta(hours=2))
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=f"domino-{room.code}",
                    can_publish=True,
                    can_subscribe=True,
                    can_publish_sources=["microphone"],
                )
            )
            .to_jwt()
        )
        return jsonify({"url": livekit_url, "token": token})


@game_bp.post("/play")
def api_play():
    data = _json_data()
    after_move = data.get("after_move", 0)
    if (
        not isinstance(data.get("a"), int)
        or isinstance(data.get("a"), bool)
        or not isinstance(data.get("b"), int)
        or isinstance(data.get("b"), bool)
        or data["a"] not in range(7)
        or data["b"] not in range(7)
        or data.get("side") not in ("left", "right")
        or not isinstance(after_move, int)
        or isinstance(after_move, bool)
        or after_move < 0
    ):
        return jsonify({"error": "Coup invalide"}), 400

    with LOCK:
        room, player_id, error = _active_game()
        if error:
            return error
        player_name = room.game.current_player.name
        result = room.game.play(player_id, Tile(data["a"], data["b"]), data["side"])
        if "error" in result:
            return jsonify(result), 400
        record_move(room, player_id, player_name, data["side"])
        if room.game.finished:
            _finish_round_and_record(room)
        return jsonify(
            room_state(
                room,
                player_id,
                after_move,
            )
        )


@game_bp.post("/pass")
def api_pass():
    data = _json_data()
    after_move = data.get("after_move", 0)
    if (
        not isinstance(after_move, int)
        or isinstance(after_move, bool)
        or after_move < 0
    ):
        return jsonify({"error": "Numéro de coup invalide"}), 400
    with LOCK:
        room, player_id, error = _active_game()
        if error:
            return error
        result = room.game.pass_turn(player_id)
        if "error" in result:
            return jsonify(result), 400
        if room.game.finished:
            _finish_round_and_record(room)
        return jsonify(room_state(room, player_id, after_move))


@game_bp.get("/history")
def api_history():
    user_id = session.get("user_id")
    if not user_id:
        return jsonify({"error": "Connecte-toi pour consulter ton historique"}), 401

    with LOCK:
        room, _ = session_room()
        if room is not None:
            _record_match_history(room)

    with database() as connection:
        rows = connection.execute(
            """
            SELECT result, winner_name, opponents_json, played_at
            FROM match_history
            WHERE user_id = ?
            ORDER BY played_at DESC, id DESC
            """,
            (user_id,),
        ).fetchall()
    return jsonify(
        {
            "matches": [
                {
                    "result": row["result"],
                    "winner_name": row["winner_name"],
                    "opponents": json.loads(row["opponents_json"]),
                    "played_at": row["played_at"],
                }
                for row in rows
            ]
        }
    )


@game_bp.post("/replay")
def api_replay():
    action = _json_data().get("action")
    if action not in ("offer", "accept", "decline"):
        return jsonify({"error": "Action de revanche invalide"}), 400
    if not session.get("user_id"):
        return jsonify({"error": "Connecte-toi pour rejouer"}), 401

    with LOCK:
        room, player_id = session_room()
        if room is None:
            return jsonify({"error": "Aucune partie associée à cette session"}), 400
        _record_match_history(room)
        if room.match_winner_id is None:
            return jsonify({"error": "La partie n’est pas terminée"}), 409

        if action == "offer":
            if player_id != room.creator_id:
                return jsonify({"error": "Seul le créateur peut proposer de rejouer"}), 403
            if not room.replay_offered:
                room.replay_offered = True
                room.replay_accepted.clear()
        else:
            if player_id == room.creator_id:
                return jsonify({"error": "Le créateur ne peut pas répondre à sa proposition"}), 403
            if not room.replay_offered:
                return jsonify({"error": "Aucune proposition de revanche"}), 409
            if action == "decline":
                room.replay_offered = False
                room.replay_accepted.clear()
            else:
                room.replay_accepted.add(player_id)
                other_players = {
                    player.id for player in room.players
                    if player.id != room.creator_id
                }
                if room.replay_accepted >= other_players:
                    restart_match(room)

        return jsonify(room_state(room, player_id, room.move_sequence))
