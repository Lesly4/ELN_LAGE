from django.urls import path

from . import views

app_name = "analysis"

urlpatterns = [
    path("<int:pk>/analysis/nd2-to-tiff/", views.Nd2ToTiffView.as_view(), name="nd2_to_tiff"),
    path("<int:pk>/analysis/snapshot/", views.SnapshotView.as_view(), name="snapshot"),
    path("<int:pk>/analysis/view-upload/", views.ViewerUploadView.as_view(), name="view_upload"),
    path("<int:pk>/analysis/<int:child_pk>/", views.RunDetailView.as_view(), name="run_detail"),
    path("<int:pk>/files/<int:file_pk>/tiff/", views.TiffInfoView.as_view(), name="tiff_info"),
    path("<int:pk>/files/<int:file_pk>/tiff/zprofile/", views.TiffZIntensityView.as_view(), name="tiff_zprofile"),
    path("<int:pk>/files/<int:file_pk>/tiff/value/", views.TiffValueView.as_view(), name="tiff_value"),
    path("<int:pk>/files/<int:file_pk>/tiff/side/", views.TiffSideView.as_view(), name="tiff_side"),
    path("<int:pk>/analysis/substrate/", views.SubstrateSaveView.as_view(), name="substrate_save"),
    path("<int:pk>/analysis/substrate/<int:mark_pk>/delete/", views.SubstrateDeleteView.as_view(), name="substrate_delete"),
    path("<int:pk>/analysis/substrate/near/", views.SubstrateNearView.as_view(), name="substrate_near"),
    path("<int:pk>/analysis/substrate/remove/", views.SubstrateRemoveView.as_view(), name="substrate_remove"),
    path("<int:pk>/analysis/substrate/file/<int:file_pk>/", views.SubstrateStateView.as_view(), name="substrate_state"),
    path("<int:pk>/analysis/substrate/file/<int:file_pk>/download.zip", views.SubstrateZipView.as_view(), name="substrate_zip"),
    path("<int:pk>/analysis/count/", views.CountSaveView.as_view(), name="count_save"),
    path("<int:pk>/analysis/count/file/<int:file_pk>/", views.CountStateView.as_view(), name="count_state"),
    path("<int:pk>/files/<int:file_pk>/tiff/projection/", views.CountProjectionView.as_view(), name="count_projection"),
    path("<int:pk>/files/<int:file_pk>/tiff/plane/", views.TiffPlaneView.as_view(), name="tiff_plane"),
]
