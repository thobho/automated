from django.urls import path

from . import views

app_name = "inquiries"

urlpatterns = [
    path("zapytania/nowe/<slug:slug>/", views.new, name="new"),
    path("zapytania/<int:inquiry_id>/", views.detail, name="detail"),
]
