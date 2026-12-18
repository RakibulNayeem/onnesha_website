from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="web_home"),
    path("course/<slug:slug>/", views.course, name="web_course"),
    path("academic/", views.academic, name="web_academic"),
]
