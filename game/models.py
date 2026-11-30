from dataclasses import dataclass, field
from typing import List, Optional
import uuid


@dataclass(frozen=True)
class Tile:
    a: int
    b: int

    def __repr__(self):
        return f"[{self.a}|{self.b}]"

    def flipped(self) -> "Tile":
        return Tile(self.b, self.a)


@dataclass
class Player:
    id: str
    name: str
    is_bot: bool = False
    hand: List[Tile] = field(default_factory=list)

    @staticmethod
    def create(name: str, is_bot: bool = False) -> "Player":
        return Player(id=str(uuid.uuid4())[:8], name=name, is_bot=is_bot)