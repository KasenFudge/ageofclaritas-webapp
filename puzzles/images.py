from io import BytesIO

from django.utils.crypto import salted_hmac
from PIL import Image, ImageOps

from . import board as rules
from .models import SlidePuzzle

TILE_PIXELS = 400


def tile_token(puzzle: SlidePuzzle, piece: int) -> str:
    """An opaque name for a piece. A piece's number is where it belongs, so it can't appear in
    anything sent to the browser."""
    return salted_hmac("puzzles.tile", f"{puzzle.pk}:{puzzle.image.name}:{piece}", algorithm="sha256").hexdigest()[:24]


def piece_for_token(puzzle: SlidePuzzle, token: str) -> int | None:
    return next((piece for piece in range(rules.CELLS) if tile_token(puzzle, piece) == token), None)


def render_tile(puzzle: SlidePuzzle, piece: int) -> bytes:
    row, column = divmod(piece, rules.SIZE)
    with puzzle.image.open("rb") as stored:
        # Phone photos are often stored sideways with a flag saying so.
        image = ImageOps.exif_transpose(Image.open(stored))
        side = min(image.size) // rules.SIZE
        box = (column * side, row * side, (column + 1) * side, (row + 1) * side)
        tile = image.crop(box).convert("RGB")
    tile.thumbnail((TILE_PIXELS, TILE_PIXELS))
    output = BytesIO()
    tile.save(output, format="JPEG", quality=88)
    return output.getvalue()
