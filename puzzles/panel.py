"""The puzzle section of a ticket page, and the board state it and the polling endpoint share."""

from django.http import HttpRequest
from django.urls import reverse

from accounts.models import CustomUser
from tickets.models import Ticket

from . import board as rules
from .images import tile_token
from .models import SlidePuzzle
from .services import can_view_board, player_for

HISTORY_LENGTH = 20


def _tile_url(puzzle: SlidePuzzle, piece: int) -> str:
    return reverse("puzzles:tile", args=[puzzle.pk, tile_token(puzzle, piece)])


def board_state(puzzle: SlidePuzzle, user: CustomUser) -> dict:
    player = player_for(puzzle, user)
    eligible = bool(player and player.is_eligible)
    cells = [
        None if entry is None else {"src": _tile_url(puzzle, entry[0]), "turns": entry[1]} for entry in puzzle.board
    ]
    set_aside = _tile_url(puzzle, puzzle.set_aside_cell)
    # Once solved, the held-out piece drops into the gap.
    if puzzle.is_solved:
        cells[puzzle.set_aside_cell] = {"src": set_aside, "turns": 0}
    history = puzzle.moves.select_related("user")[:HISTORY_LENGTH]
    return {
        "version": puzzle.version,
        "solved": puzzle.is_solved,
        "locked": puzzle.is_solved or not puzzle.ticket.is_open,
        "cells": cells,
        "setAside": set_aside,
        "isPlayer": eligible,
        "dailyMoves": player.daily_moves if eligible else 0,
        "movesLeft": player.moves_left() if eligible else 0,
        "history": [
            {
                "id": move.pk,
                "who": (move.user.get_full_name() or move.user.username) if move.user else "Former user",
                "what": f"{'slid' if move.kind == rules.SLIDE else 'rotated'} the piece in {move.position_label}",
                "when": move.created_at.isoformat(),
            }
            for move in history
        ],
    }


def ticket_panel(request: HttpRequest, ticket: Ticket) -> tuple[str, dict] | None:
    puzzle = getattr(ticket, "slide_puzzle", None)
    if puzzle is None:
        return None
    if not can_view_board(puzzle, request.user):
        return "puzzles/locked.html", {"is_parent": player_for(puzzle, request.user) is None}
    return "puzzles/panel.html", {
        "puzzle": puzzle,
        "state": board_state(puzzle, request.user),
        "state_url": reverse("puzzles:state", args=[puzzle.pk]),
        "move_url": reverse("puzzles:move", args=[puzzle.pk]),
    }
