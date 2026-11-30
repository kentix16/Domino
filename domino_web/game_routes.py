from flask import Blueprint, jsonify, request, session

from game.engine import DominoGame
from game.models import Player, Tile

from .auth import current_username
from .game_state import (
    LOCK,
    PLAYER_COUNT,
    ROOMS,
    Room,
    clear_room_session,
    finish_round,
    new_room_code,
    room_state,
    session_room,
)

game_bp = Blueprint("games", __name__)


def _json_data() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _active_game():
    if not session.get("user_id"):
        return None, None, (jsonify({"error": "Connecte-toi pour jouer"}), 401)
    room, player_id = session_room()
    if room is None:
        return None, None, (jsonify({"error": "Aucune partie associée à cette session"}), 400)
    if room.game is None:
        return None, None, (jsonify({"error": "En attente des trois joueurs"}), 409)
    if room.game.finished:
        return None, None, (jsonify({"error": "Cette partie est terminée"}), 409)
    return room, player_id, None


@game_bp.post("/new")
def api_new():
    username = current_username()
    if username is None:
        return jsonify({"error": "Connecte-toi pour créer une partie"}), 401

    with LOCK:
        current_room, _ = session_room()
        if current_room is not None and current_room.game is not None and not current_room.game.finished:
            return jsonify({"error": "Termine la partie en cours avant d’en créer une autre"}), 409
        clear_room_session()
        code = new_room_code()
        player = Player.create(username)
        room = Room(code=code, players=[player], scores={player.id: 0})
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
        room.scores[player.id] = 0
        if len(room.players) == PLAYER_COUNT:
            room.game = DominoGame(room.players)

        session["room_code"] = room.code
        session["player_id"] = player.id
        return jsonify(room_state(room, player.id))


@game_bp.post("/leave")
def api_leave():
    with LOCK:
        room, _ = session_room()
        if room is not None and room.game is not None and not room.game.finished:
            return jsonify({"error": "Termine la partie avant de revenir au menu"}), 409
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
        return jsonify(room_state(room, player_id))


@game_bp.post("/play")
def api_play():
    data = _json_data()
    if (
        not isinstance(data.get("a"), int)
        or isinstance(data.get("a"), bool)
        or not isinstance(data.get("b"), int)
        or isinstance(data.get("b"), bool)
        or data["a"] not in range(7)
        or data["b"] not in range(7)
        or data.get("side") not in ("left", "right")
    ):
        return jsonify({"error": "Coup invalide"}), 400

    with LOCK:
        room, player_id, error = _active_game()
        if error:
            return error
        result = room.game.play(player_id, Tile(data["a"], data["b"]), data["side"])
        if "error" in result:
            return jsonify(result), 400
        if room.game.finished:
            finish_round(room)
        return jsonify(room_state(room, player_id))


@game_bp.post("/pass")
def api_pass():
    with LOCK:
        room, player_id, error = _active_game()
        if error:
            return error
        result = room.game.pass_turn(player_id)
        if "error" in result:
            return jsonify(result), 400
        if room.game.finished:
            finish_round(room)
        return jsonify(room_state(room, player_id))
