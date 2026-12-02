import secrets
import threading
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from flask import session

from game.engine import DominoGame
from game.models import Player

PLAYER_COUNT = 3
SCORE_TARGET = 120
ROOMS: dict[str, "Room"] = {}
LOCK = threading.RLock()


@dataclass
class Room:
    code: str
    players: list[Player] = field(default_factory=list)
    creator_id: Optional[str] = None
    account_ids: dict[str, str] = field(default_factory=dict)
    match_id: str = field(default_factory=lambda: secrets.token_hex(16))
    history_saved: bool = False
    game: Optional[DominoGame] = None
    scores: dict[str, int] = field(default_factory=dict)
    minimum_points_to_activate: int = 0
    scoring_activated: set[str] = field(default_factory=set)
    score_target: int = SCORE_TARGET
    zero_opponents_target: int = SCORE_TARGET
    double_six_direct_win: bool = True
    date_points_direct_win: bool = True
    round_number: int = 1
    starter_index: int = 0
    match_winner_id: Optional[str] = None
    last_round: Optional[dict] = None
    move_sequence: int = 0
    move_events: list[dict] = field(default_factory=list)
    replay_offered: bool = False
    replay_accepted: set[str] = field(default_factory=set)
    voice_signal_sequence: int = 0
    voice_signals: list[dict] = field(default_factory=list)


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
        room.account_ids.pop(player_id, None)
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


def room_state(
    room: Room,
    player_id: str,
    after_move: Optional[int] = None,
    after_voice: Optional[int] = None,
) -> dict:
    voice_state = (
        {
            "voice_sequence": room.voice_signal_sequence,
            "voice_signals": [
                {
                    "sequence": signal["sequence"],
                    "from_player_id": signal["from_player_id"],
                    "type": signal["type"],
                    "data": signal["data"],
                }
                for signal in room.voice_signals
                if signal["to_player_id"] == player_id
                and signal["sequence"] > after_voice
            ],
        }
        if after_voice is not None
        else {}
    )
    if room.game is None:
        return {
            "room_code": room.code,
            "started": False,
            "required_players": PLAYER_COUNT,
            "round_number": room.round_number,
            "score_target": room.score_target,
            "zero_opponents_target": room.zero_opponents_target,
            "minimum_points_to_activate": room.minimum_points_to_activate,
            "double_six_direct_win": room.double_six_direct_win,
            "date_points_direct_win": room.date_points_direct_win,
            "date_points_target": date.today().day,
            "is_creator": room.creator_id == player_id,
            "move_sequence": room.move_sequence,
            "players": [
                {
                    "player_key": player.id,
                    "name": player.name,
                    "is_me": player.id == player_id,
                    "score": room.scores.get(player.id, 0),
                    "target": _target_for_player(room, player),
                    "scoring_activated": player.id in room.scoring_activated,
                }
                for player in room.players
            ],
            **voice_state,
        }

    player = next(player for player in room.players if player.id == player_id)
    game = room.game
    match_winner = next(
        (current for current in room.players if current.id == room.match_winner_id),
        None,
    )
    moves = [
        {
            "sequence": event["sequence"],
            "player_name": event["player_name"],
            "is_me": event["player_id"] == player_id,
            "index": event["index"],
            "board": event["board"],
        }
        for event in room.move_events
        if after_move is not None and event["sequence"] > after_move
    ]
    return {
        "room_code": room.code,
        "started": True,
        "board": [{"a": tile.a, "b": tile.b} for tile in game.board],
        "hand": [{"a": tile.a, "b": tile.b} for tile in player.hand],
        "round_number": room.round_number,
        "score_target": room.score_target,
        "zero_opponents_target": room.zero_opponents_target,
        "minimum_points_to_activate": room.minimum_points_to_activate,
        "double_six_direct_win": room.double_six_direct_win,
        "date_points_direct_win": room.date_points_direct_win,
        "date_points_target": date.today().day,
        "is_creator": room.creator_id == player_id,
        "replay": {
            "offered": room.replay_offered,
            "accepted_count": len(room.replay_accepted),
            "required_count": len(room.players) - 1,
            "accepted_by_me": player_id in room.replay_accepted,
        },
        "last_round": room.last_round,
        "move_sequence": room.move_sequence,
        "moves": moves,
        "opening_tile": (
            {"a": game.opening_tile.a, "b": game.opening_tile.b}
            if not game.board and game.opening_tile
            else None
        ),
        "players": [
            {
                "player_key": current.id,
                "name": current.name,
                "count": len(current.hand),
                "score": room.scores.get(current.id, 0),
                "target": _target_for_player(room, current),
                "scoring_activated": current.id in room.scoring_activated,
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
        **voice_state,
    }


def _target_for_player(room: Room, player: Player) -> int:
    if all(
        room.scores.get(opponent.id, 0) == 0
        for opponent in room.players
        if opponent.id != player.id
    ):
        return room.zero_opponents_target
    return room.score_target


def record_move(room: Room, player_id: str, player_name: str, side: str) -> None:
    room.move_sequence += 1
    room.move_events.append(
        {
            "sequence": room.move_sequence,
            "player_id": player_id,
            "player_name": player_name,
            "side": side,
            "index": 0 if side == "left" else len(room.game.board) - 1,
            "board": [
                {"a": tile.a, "b": tile.b}
                for tile in room.game.board
            ],
        }
    )


def finish_round(room: Room) -> None:
    result = room.game.score_round()
    winner = result.winner
    points_awarded = 0
    scoring_activated = winner is not None and winner.id in room.scoring_activated
    if winner is not None:
        if scoring_activated or result.points >= room.minimum_points_to_activate:
            points_awarded = result.points
            room.scores[winner.id] = room.scores.get(winner.id, 0) + points_awarded
            room.scoring_activated.add(winner.id)
            scoring_activated = True

    date_points_target = date.today().day
    direct_win_reason = None
    if result.direct_win and room.double_six_direct_win:
        direct_win_reason = "double_six"
    elif (
        room.date_points_direct_win
        and result.points == date_points_target
    ):
        direct_win_reason = "date_points"
    direct_win = direct_win_reason is not None
    room.last_round = {
        "number": room.round_number,
        "winner": winner.name if winner else None,
        "points": points_awarded,
        "round_points": result.points,
        "points_locked": winner is not None and not scoring_activated,
        "blocked": result.blocked,
        "tied": result.tied,
        "direct_win": direct_win,
        "direct_win_reason": direct_win_reason,
        "date_points_target": date_points_target,
    }

    if winner is not None:
        winner_target = _target_for_player(room, winner)
        if direct_win or room.scores[winner.id] >= winner_target:
            room.match_winner_id = winner.id
            return

    room.starter_index = (room.starter_index + 1) % len(room.players)
    room.round_number += 1
    room.game = DominoGame(room.players, starting_player_idx=room.starter_index)


def restart_match(room: Room) -> None:
    room.scores = {player.id: 0 for player in room.players}
    room.scoring_activated.clear()
    room.round_number = 1
    room.starter_index = 0
    room.match_winner_id = None
    room.last_round = None
    room.match_id = secrets.token_hex(16)
    room.history_saved = False
    room.replay_offered = False
    room.replay_accepted.clear()
    room.move_events.clear()
    room.game = DominoGame(room.players, choose_smallest_double=True)
    room.starter_index = room.game.current_idx
