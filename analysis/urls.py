from django.urls import path

from . import views

app_name = "analysis"

urlpatterns = [
    path("<int:pk>/analysis/nd2-to-tiff/", views.Nd2ToTiffView.as_view(), name="nd2_to_tiff"),
    path("<int:pk>/analysis/<int:child_pk>/", views.RunDetailView.as_view(), name="run_detail"),
]
