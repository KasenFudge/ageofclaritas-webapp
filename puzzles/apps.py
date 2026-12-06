from django.apps import AppConfig


class PuzzlesConfig(AppConfig):
    name = "puzzles"

    def ready(self):
        from tickets import panels

        from . import signals  # noqa: F401
        from .panel import ticket_panel

        panels.register(ticket_panel)
