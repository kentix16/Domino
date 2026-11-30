from .engine import DominoGame
from .models import Tile


class DominoBot:
    """Le bot décide via la MÊME méthode `play` que les humains.
    → Aucun changement d'API quand on remplace par un joueur LAN."""

    def __init__(self, player_id: str):
        self.player_id = player_id

    def choose_move(self, game: DominoGame):
        player = next(p for p in game.players if p.id == self.player_id)
        options = game.playable_tiles(player)
        if not options:
            return None

        # priorité : jouer le domino le plus lourd
        tile = max(options, key=lambda t: t.a + t.b)

        if not game.board:
            return tile, "right"

        left, right = game.left_end, game.right_end

        # le côté est décidé par ce que le domino peut toucher
        fits_left = tile.a == left or tile.b == left
        fits_right = tile.a == right or tile.b == right

        if fits_right:
            return tile, "right"
        if fits_left:
            return tile, "left"
        return None