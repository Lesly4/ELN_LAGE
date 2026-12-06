from django.contrib import admin

from .models import Equipment, EquipmentSetting, EquipmentUsage


@admin.register(Equipment)
class EquipmentAdmin(admin.ModelAdmin):
    list_display = ["name", "category", "manufacturer", "model", "serial_number", "last_calibration", "in_service"]
    list_filter = ["in_service", "category"]
    search_fields = ["name", "manufacturer", "model", "serial_number", "inventory_number"]
    readonly_fields = ["created_by", "created_at", "updated_at"]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


class EquipmentSettingInline(admin.TabularInline):
    model = EquipmentSetting
    extra = 0


@admin.register(EquipmentUsage)
class EquipmentUsageAdmin(admin.ModelAdmin):
    list_display = ["equipment", "experiment", "purpose", "added_by", "added_at"]
    list_filter = ["equipment"]
    readonly_fields = ["added_by", "added_at", "updated_at"]
    inlines = [EquipmentSettingInline]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.added_by = request.user
        super().save_model(request, obj, form, change)
