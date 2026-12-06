from django.urls import path

from . import views

app_name = "equipment"

urlpatterns = [
    # Lab catalogue
    path("equipment/", views.EquipmentListView.as_view(), name="list"),
    path("equipment/new/", views.EquipmentCreateView.as_view(), name="create"),
    path("equipment/<int:pk>/", views.EquipmentDetailView.as_view(), name="detail"),
    path("equipment/<int:pk>/edit/", views.EquipmentUpdateView.as_view(), name="update"),
    path("equipment/<int:pk>/delete/", views.EquipmentDeleteView.as_view(), name="delete"),
    # Equipment used in one experiment (pk = the experiment)
    path("<int:pk>/equipment/add/", views.UsageCreateView.as_view(), name="usage_create"),
    path("<int:pk>/equipment/<int:child_pk>/edit/", views.UsageUpdateView.as_view(), name="usage_update"),
    path("<int:pk>/equipment/<int:child_pk>/remove/", views.UsageDeleteView.as_view(), name="usage_delete"),
]
