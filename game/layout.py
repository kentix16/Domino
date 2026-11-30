# game/layout.py
from dataclasses import dataclass
from typing import List
from .models import Tile

@dataclass
class PlacedTile:
    a: int
    b: int
    x: int          # colonne logique
    y: int          # rangée logique
    horizontal: bool  # orientée dans le sens du serpentin ?

# dimensions d'une tuile en "unités logiques" (pas en px)
TILE_W = 1      # une tuile "normale" occupe 2 unités dans le sens horizontal
                 # en fait on gère ça dans le calcul des x

MAX_PER_ROW = 6   # tuiles par rangée avant de descendre


def compute_layout(board, max_units_per_row=12):
    result = []
    row = 0
    used = 0
    direction = 1  # 1 = gauche vers droite, -1 = droite vers gauche

    for t in board:
        is_double = (t.a == t.b)
        w = 2  # On considère que tout le monde prend 2 unités (112px)

        # Si on dépasse la largeur max
        if used + w > max_units_per_row:
            row += 1
            used = 0
            direction *= -1  # On inverse le sens !

        # Calcul de la position X selon le sens
        if direction > 0:
            x = used
        else:
            # Si on va vers la gauche, on commence par la fin de la ligne
            x = max_units_per_row - used - w

        y = row

        result.append({
            "a": t.a, "b": t.b,
            "x": x,
            "y": y,
            "horizontal": not is_double,
        })

        used += w

    return result