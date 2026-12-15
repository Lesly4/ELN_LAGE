from django.urls import path

from . import views

app_name = "analysis"

urlpatterns = [
    path("<int:pk>/analysis/nd2-to-tiff/", views.Nd2ToTiffView.as_view(), name="nd2_to_tiff"),
    path("<int:pk>/analysis/snapshot/", views.SnapshotView.as_view(), name="snapshot"),
    path("<int:pk>/analysis/view-upload/", views.ViewerUploadView.as_view(), name="view_upload"),
    path("<int:pk>/analysis/<int:child_pk>/", views.RunDetailView.as_view(), name="run_detail"),
    path("<int:pk>/files/<int:file_pk>/tiff/", views.TiffInfoView.as_view(), name="tiff_info"),
    path("<int:pk>/files/<int:file_pk>/tiff/plane/", views.TiffPlaneView.as_view(), name="tiff_plane"),
]
