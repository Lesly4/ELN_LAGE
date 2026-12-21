from django.urls import path

from . import views

app_name = "experiments"  # lets us write {% url 'experiments:detail' pk=1 %}

urlpatterns = [
    path("", views.ExperimentListView.as_view(), name="list"),
    path("new/", views.ExperimentCreateView.as_view(), name="create"),
    path("trash/", views.TrashListView.as_view(), name="trash"),
    path("trash/empty/", views.EmptyTrashView.as_view(), name="trash_empty"),
    path("trash/<int:pk>/restore/", views.ExperimentRestoreView.as_view(), name="trash_restore"),
    path("trash/<int:pk>/delete/", views.ExperimentDeletePermanentlyView.as_view(), name="trash_delete"),
    path("<int:pk>/trash/", views.ExperimentMoveToTrashView.as_view(), name="move_to_trash"),
    path("<int:pk>/", views.ExperimentDetailView.as_view(), name="detail"),
    path("<int:pk>/edit/", views.ExperimentUpdateView.as_view(), name="update"),
    path("<int:pk>/export/<str:fmt>/", views.ExperimentExportView.as_view(), name="export"),
    path("<int:pk>/entries/new/", views.EntryCreateView.as_view(), name="entry_create"),
    path("<int:pk>/entries/<int:child_pk>/edit/", views.EntryUpdateView.as_view(), name="entry_update"),
    path("<int:pk>/entries/<int:child_pk>/delete/", views.EntryDeleteView.as_view(), name="entry_delete"),
    path("<int:pk>/files/entry-image/", views.EntryImageUploadView.as_view(), name="entry_image_upload"),
    path("<int:pk>/files/images/", views.EntryImageListView.as_view(), name="entry_image_list"),
    path("<int:pk>/files/upload/", views.AttachmentUploadView.as_view(), name="attachment_upload"),
    path("<int:pk>/files/<int:child_pk>/", views.AttachmentDownloadView.as_view(), name="attachment_download"),
    path("<int:pk>/files/<int:child_pk>/edit/", views.AttachmentUpdateView.as_view(), name="attachment_update"),
    path("<int:pk>/files/<int:child_pk>/delete/", views.AttachmentDeleteView.as_view(), name="attachment_delete"),
    path("<int:pk>/files/delete/", views.AttachmentBulkDeleteView.as_view(), name="attachment_bulk_delete"),
    path("<int:pk>/samples/new/", views.SampleCreateView.as_view(), name="sample_create"),
    path("<int:pk>/samples/<int:child_pk>/edit/", views.SampleUpdateView.as_view(), name="sample_update"),
    path("<int:pk>/samples/<int:child_pk>/delete/", views.SampleDeleteView.as_view(), name="sample_delete"),
]
