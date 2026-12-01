import random
from dataclasses import dataclass
from typing import List, Optional, Tuple
from .models import Tile, Player


@dataclass(frozen=True)
class RoundScore:
    winner: Optional[Player]
    points: int
    blocked: bool
    tied: bool = False
    direct_win: bool = False


def create_deck() -> List[Tile]:
    return [Tile(i, j) for i in range(7) for j in range(i, 7)]


class DominoGame:
    def __init__(
        self,
        players: List[Player],
        starting_player_idx: int = 0,
        choose_smallest_double: bool = False,
    ):
        self.players = players
        self.deck: List[Tile] = create_deck()
        self.board: List[Tile] = []  # ligne de dominos posés
        self.current_idx = starting_player_idx % len(players)
        self.passed: set[str] = set()  # joueurs ayant passé ce tour
        self.finished = False
        self.winner: Optional[Player] = None
        self.winning_tile: Optional[Tile] = None
        self.opening_tile: Optional[Tile] = None
        self._deal()
        if choose_smallest_double:
            self.choose_opening_player_by_smallest_double()

    def _deal(self):
        random.shuffle(self.deck)
        for p in self.players:
            p.hand = [self.deck.pop() for _ in range(7)]

    def choose_opening_player_by_smallest_double(self) -> None:
        doubles = [
            (tile.a, player_index, tile)
            for player_index, player in enumerate(self.players)
            for tile in player.hand
            if tile.a == tile.b
        ]
        if doubles:
            _, self.current_idx, self.opening_tile = min(doubles, key=lambda item: item[0])

    @property
    def current_player(self) -> Player:
        return self.players[self.current_idx]

    @property
    def left_end(self) -> Optional[int]:
        return self.board[0].a if self.board else None

    @property
    def right_end(self) -> Optional[int]:
        return self.board[-1].b if self.board else None

    def can_play(self, tile: Tile) -> Tuple[bool, bool]:
        """Retourne (jouable_gauche, jouable_droite)."""
        if not self.board:
            return True, True
        return (tile.b == self.left_end, tile.a == self.right_end)

    def playable_tiles(self, player: Player) -> List[Tile]:
        if not self.board:
            return player.hand[:]
        return [t for t in player.hand if t.a in (self.left_end, self.right_end)
                or t.b in (self.left_end, self.right_end)]

    def play(self, player_id: str, tile: Tile, side: str) -> dict:
        player = self.current_player
        if player.id != player_id:
            return {"error": "Ce n'est pas ton tour"}
        if tile not in player.hand:
            return {"error": "Tu n'as pas ce domino"}

        if not self.board:
            if self.opening_tile is not None and tile != self.opening_tile:
                return {"error": "Tu dois commencer avec le plus petit double"}
            self.board.append(tile)
        else:
            if side == "left":
                if tile.b == self.left_end:
                    self.board.insert(0, tile)
                elif tile.a == self.left_end:
                    self.board.insert(0, tile.flipped())
                else:
                    return {"error": f"Ce domino ne se pose pas à gauche (bout={self.left_end})"}
            else:
                if tile.a == self.right_end:
                    self.board.append(tile)
                elif tile.b == self.right_end:
                    self.board.append(tile.flipped())
                else:
                    return {"error": f"Ce domino ne se pose pas à droite (bout={self.right_end})"}

        player.hand.remove(tile)
        self.passed.clear()
        if not player.hand:
            self.finished = True
            self.winner = player
            self.winning_tile = tile
        self._next_turn()
        return {"ok": True}

    def pass_turn(self, player_id: str) -> dict:
        if self.current_player.id != player_id:
            return {"error": "Ce n'est pas ton tour"}
        if self.playable_tiles(self.current_player):
            return {"error": "Tu as des dominos jouables"}

        self.passed.add(player_id)
        if len(self.passed) == len(self.players):
            self.finished = True  # blocage → compter les points
        self._next_turn()
        return {"ok": True}

    def score_round(self) -> RoundScore:
        if not self.finished:
            raise ValueError("La manche doit être terminée avant de calculer le score")

        blocked = self.winner is None
        winner = self.winner
        if blocked:
            hand_totals = [
                (player, sum(tile.a + tile.b for tile in player.hand))
                for player in self.players
            ]
            lowest_total = min(total for _, total in hand_totals)
            winners = [
                player for player, total in hand_totals if total == lowest_total
            ]
            if len(winners) != 1:
                return RoundScore(winner=None, points=0, blocked=True, tied=True)
            winner = winners[0]

        if winner is None:
            raise RuntimeError("La manche est terminée sans vainqueur")
        points = sum(
            tile.a + tile.b
            for player in self.players
            if player.id != winner.id
            for tile in player.hand
        )
        direct_win = self.winner is not None and self.winning_tile == Tile(6, 6)
        return RoundScore(
            winner=winner,
            points=points,
            blocked=blocked,
            direct_win=direct_win,
        )

    def _next_turn(self):
        self.current_idx = (self.current_idx + 1) % len(self.players)
        # sauter les joueurs qui ont déjà passé (sans dominos jouables)
        # (logique simplifiée ici)