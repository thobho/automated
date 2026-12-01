from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.HomeView.as_view(), name="home"),
    path("healthz", views.healthz, name="healthz"),
    path("readyz", views.readyz, name="readyz"),
    path("robots.txt", views.robots_txt, name="robots"),
    path("media/private/<str:token>", views.private_media, name="private-media"),
    path("_styleguide/", views.styleguide, name="styleguide"),  # DEBUG only, 404 otherwise
]
