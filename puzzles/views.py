from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST

from accounts.models import CustomUser

from .images import piece_for_token, render_tile
from .models import SlidePuzzle
from .panel import board_state
from .services import PuzzleError, StaleBoard, can_view_board, make_move


def _visible_puzzle(user: CustomUser, pk: int) -> SlidePuzzle:
    puzzle = get_object_or_404(SlidePuzzle.objects.select_related("ticket"), pk=pk)
    if not can_view_board(puzzle, user):
        raise PermissionDenied
    return puzzle


@login_required
@require_GET
def state_view(request, pk):
    response = JsonResponse(board_state(_visible_puzzle(request.user, pk), request.user))
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_POST
def move_view(request, pk):
    puzzle = _visible_puzzle(request.user, pk)
    try:
        cell = int(request.POST.get("cell", ""))
        version = int(request.POST.get("version", ""))
    except ValueError:
        return JsonResponse({"error": "That move wasn't understood."}, status=400)

    error, status = None, 200
    try:
        make_move(puzzle, request.user, request.POST.get("kind"), cell, version)
    except StaleBoard as problem:
        error, status = str(problem), 409
    except PuzzleError as problem:
        error, status = str(problem), 400

    puzzle = _visible_puzzle(request.user, pk)
    return JsonResponse({"error": error, "state": board_state(puzzle, request.user)}, status=status)


@login_required
@require_GET
def tile_view(request, pk, token):
    puzzle = _visible_puzzle(request.user, pk)
    piece = piece_for_token(puzzle, token)
    if piece is None:
        raise Http404
    response = HttpResponse(render_tile(puzzle, piece), content_type="image/jpeg")
    response["Cache-Control"] = "private, max-age=86400"
    response["X-Content-Type-Options"] = "nosniff"
    return response
