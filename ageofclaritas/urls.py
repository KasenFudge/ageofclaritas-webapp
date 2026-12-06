"""
URL configuration for ageofclaritas project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "Age of Claritas Administration"
admin.site.site_title = "Age of Claritas Administration"
admin.site.index_title = "Age of Claritas Administration"
admin.site.site_url = "/"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("accounts/", include("django.contrib.auth.urls")),
    path("payments/", include("payments.urls")),
    path("rulebook/", include("rulebook.urls")),
    path("events/", include("events.urls")),
    path("surveys/", include("surveys.urls")),
    path("tickets/", include("tickets.urls")),
    path("puzzles/", include("puzzles.urls")),
    path("ckeditor5/", include("django_ckeditor_5.urls")),
]

# Serve media files during development
if settings.DEBUG:  # Only serve media files if DEBUG is True
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
