from django.urls import path

from . import views

app_name = "tickets"

urlpatterns = [
    path("queue/", views.queue_view, name="queue"),
    path("create/student-status/", views.create_student_status_view, name="create_student_status"),
    path("attachments/<int:pk>/", views.attachment_view, name="attachment"),
    path("<int:pk>/", views.ticket_detail_view, name="detail"),
    path("<int:pk>/thread/", views.thread_view, name="thread"),
    path("<int:pk>/message/", views.post_message_view, name="post_message"),
    path("<int:pk>/resolve/", views.resolve_view, name="resolve"),
]
