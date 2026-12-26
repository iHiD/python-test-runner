import interop

__all__ = ["move", "turn_left", "can_move"]


def move() -> None:
    interop.exec("move")


def turn_left() -> None:
    interop.exec("turn_left")


def can_move() -> bool:
    return interop.exec("can_move") == "true"
