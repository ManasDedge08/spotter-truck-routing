from django.urls import path

from routing import views
from routing.example import example

urlpatterns = [
    path("api/example", example),
    path("api/health", views.health),
    path("api/plan", views.plan),
]
