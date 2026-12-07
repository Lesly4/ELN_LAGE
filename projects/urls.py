from django.urls import path

from . import views

app_name = "projects"

urlpatterns = [
    path("projects/", views.ProjectListView.as_view(), name="list"),
    path("projects/new/", views.ProjectCreateView.as_view(), name="create"),
    path("projects/<int:pk>/", views.ProjectDetailView.as_view(), name="detail"),
    path("projects/<int:pk>/edit/", views.ProjectUpdateView.as_view(), name="update"),
    path("projects/<int:pk>/delete/", views.ProjectDeleteView.as_view(), name="delete"),
    path("projects/<int:pk>/members/", views.ProjectMembersView.as_view(), name="members"),
]
