from django.urls import path

from . import views

app_name = "puzzles"

urlpatterns = [
    path("<int:pk>/state/", views.state_view, name="state"),
    path("<int:pk>/move/", views.move_view, name="move"),
    path("<int:pk>/tiles/<slug:token>.jpg", views.tile_view, name="tile"),
]
