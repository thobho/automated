from django.urls import path

from . import views

app_name = "inquiries"

urlpatterns = [
    path("panel/zapytania/", views.inbox, name="inbox"),
    path("zapytania/nowe/", views.new_many, name="new_many"),
    path("zapytania/nowe/<slug:slug>/", views.new, name="new"),
    path("zapytania/<int:inquiry_id>/", views.detail, name="detail"),
    path("zapytania/<int:inquiry_id>/wyslij/", views.send, name="send"),
    path("zapytania/<int:inquiry_id>/wyslane/", views.sent, name="sent"),
    path("zapytania/<int:inquiry_id>/otrzymane/", views.received, name="received"),
    path("zapytania/<int:inquiry_id>/oferta/", views.offer, name="offer"),
    path("zapytania/<int:inquiry_id>/odmowa/", views.decline, name="decline"),
    path(
        "zapytania/<int:inquiry_id>/adresaci/<int:recipient_id>/akceptuj/",
        views.accept,
        name="accept",
    ),
    path("zapytania/<int:inquiry_id>/wystep/", views.performance, name="performance"),
    path(
        "zapytania/<int:inquiry_id>/adresaci/<int:recipient_id>/watek/",
        views.thread,
        name="thread",
    ),
    path(
        "zapytania/<int:inquiry_id>/adresaci/<int:recipient_id>/odrzuc/",
        views.reject,
        name="reject",
    ),
]
