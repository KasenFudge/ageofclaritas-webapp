"""The rules of the 4x4 slide puzzle, with no database involved.

A board is a list of 16 cells read row by row. A cell is None for the gap, or [piece, turns]:
piece is the cell (0-15) where that piece belongs, and turns is how many quarter turns
clockwise it currently is from upright. In a solved board the gap sits where the set-aside
piece belongs.
"""

import random

SIZE = 4
CELLS = SIZE * SIZE
SLIDE = "slide"
ROTATE = "rotate"

# [piece, turns]: the cell (0-15) where this tile belongs, and its clockwise quarter turns (0-3).
Piece = list[int]
# 16 cells read row by row. None is the gap.
Board = list[Piece | None]


class IllegalMove(Exception):
    pass


# The target: every piece home and upright, with the gap where the held-out piece goes.
def solved_board(set_aside: int) -> Board:
    return [None if cell == set_aside else [cell, 0] for cell in range(CELLS)]


# Cells directly above, below, left and right; diagonals and row wrap-around don't count.
def neighbours(cell: int) -> list[int]:
    row, column = divmod(cell, SIZE)
    steps = ((row - 1, column), (row + 1, column), (row, column - 1), (row, column + 1))
    return [r * SIZE + c for r, c in steps if 0 <= r < SIZE and 0 <= c < SIZE]


def apply_move(board: Board, kind: str, cell: int) -> tuple[Board, int]:
    """Returns (new_board, piece_moved). The board passed in is left alone."""
    if not 0 <= cell < CELLS or board[cell] is None:
        raise IllegalMove("There is no piece there.")
    # Work on a copy so a rejected move can't leave the board half changed.
    new_board = [list(entry) if entry else None for entry in board]
    piece = new_board[cell][0]
    # A slide swaps the piece with the gap; a rotate turns it where it sits.
    if kind == SLIDE:
        gap = new_board.index(None)
        if cell not in neighbours(gap):
            raise IllegalMove("That piece isn't next to the gap.")
        new_board[gap], new_board[cell] = new_board[cell], None
    elif kind == ROTATE:
        # Turns wrap 0-3, so a fourth rotation brings the piece upright again.
        new_board[cell][1] = (new_board[cell][1] + 1) % 4
    else:
        raise IllegalMove("Unknown move.")
    return new_board, piece


# Solved means both position and rotation match for all 15 pieces.
def is_solved(board: Board, set_aside: int) -> bool:
    return board == solved_board(set_aside)


def scramble(set_aside: int, slides: int, turned_pieces: int, rng: random.Random | None = None) -> Board:
    """Scrambles by playing legal moves from the solved board, so it can always be solved."""
    rng = rng or random.SystemRandom()
    while True:
        board = solved_board(set_aside)
        previous_gap = None
        for _ in range(slides):
            gap = board.index(None)
            # Never undo the slide just made.
            cell = rng.choice([c for c in neighbours(gap) if c != previous_gap])
            board, _ = apply_move(board, SLIDE, cell)
            previous_gap = gap
        # Rotate after sliding; any rotation can be undone, so the board stays solvable.
        occupied = [cell for cell in range(CELLS) if board[cell]]
        for cell in rng.sample(occupied, min(turned_pieces, len(occupied))):
            board[cell][1] = rng.randint(1, 3)
        # Try again if the scramble happened to land on the solved board.
        if not is_solved(board, set_aside) or (slides == 0 and turned_pieces == 0):
            return board
