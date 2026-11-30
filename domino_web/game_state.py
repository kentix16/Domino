import secrets
import threading
from dataclasses import dataclass, field
from typing import Optional

from flask import session

from game.engine import DominoGame
from game.models import Player

PLAYER_COUNT = 3
SCORE_TARGET = 20#
ROOMS: dict[str, "Room"] = {}
LOCK = threading.RLock()


@dataclass
class Room:
    code: str
    players: list[Player] = field(default_factory=list)
    game: Optional[DominoGame] = None
    scores: dict[str, int] = field(default_factory=dict)
    round_number: int = 1
    match_winner_id: Optional[str] = None
    last_round: Optional[dict] = None


def session_room() -> tuple[Optional[Room], Optional[str]]:
    room = ROOMS.get(session.get("room_code", ""))
    player_id = session.get("player_id")
    if room is None or not any(player.id == player_id for player in room.players):
        return None, None
    return room, player_id


def clear_room_session() -> None:
    room, player_id = session_room()
    if room is not None and room.game is None:
        room.players = [player for player in room.players if player.id != player_id]
        if not room.players:
            ROOMS.pop(room.code, None)
    session.pop("room_code", None)
    session.pop("player_id", None)


def prepare_logout() -> Optional[str]:
    with LOCK:
        room, _ = session_room()
        if room is not None and room.game is not None and not room.game.finished:
            return "Termine la partie avant de te déconnecter"
        clear_room_session()
    return None


def new_room_code() -> str:
    while True:
        code = secrets.token_hex(3).upper()
        if code not in ROOMS:
            return code


def room_state(room: Room, player_id: str) -> dict:
    if room.game is None:
        return {
            "room_code": room.code,
            "started": False,
            "required_players": PLAYER_COUNT,
            "round_number": room.round_number,
            "score_target": SCORE_TARGET,
            "players": [
                {
                    "name": player.name,
                    "is_me": player.id == player_id,
                    "score": room.scores.get(player.id, 0),
                }
                for player in room.players
            ],
        }

    player = next(player for player in room.players if player.id == player_id)
    game = room.game
    match_winner = next(
        (current for current in room.players if current.id == room.match_winner_id),
        None,
    )
    return {
        "room_code": room.code,
        "started": True,
        "board": [{"a": tile.a, "b": tile.b} for tile in game.board],
        "hand": [{"a": tile.a, "b": tile.b} for tile in player.hand],
        "round_number": room.round_number,
        "score_target": SCORE_TARGET,
        "last_round": room.last_round,
        "players": [
            {
                "name": current.name,
                "count": len(current.hand),
                "score": room.scores.get(current.id, 0),
                "is_me": current.id == player_id,
                "is_current": current.id == game.current_player.id,
            }
            for current in room.players
        ],
        "my_turn": game.current_player.id == player_id,
        "finished": match_winner is not None,
        "winner": match_winner.name if match_winner else None,
        "left_end": game.left_end,
        "right_end": game.right_end,
    }


def finish_round(room: Room) -> None:
    result = room.game.score_round()
    winner = result.winner
    if winner is not None:
        room.scores[winner.id] = room.scores.get(winner.id, 0) + result.points

    room.last_round = {
        "number": room.round_number,
        "winner": winner.name if winner else None,
        "points": result.points,
        "blocked": result.blocked,
        "tied": result.tied,
    }

    if winner is not None and room.scores[winner.id] >= SCORE_TARGET:
        room.match_winner_id = winner.id
        return

    room.round_number += 1
    room.game = DominoGame(room.players)
