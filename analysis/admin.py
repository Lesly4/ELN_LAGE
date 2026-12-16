from django.contrib import admin

from .models import AnalysisOutput, AnalysisRun, SubstrateMark


class OutputInline(admin.TabularInline):
    model = AnalysisOutput
    extra = 0
    readonly_fields = ["file", "source", "kind", "channel", "position", "image_info"]
    can_delete = False


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    list_display = ["experiment", "workflow", "status", "started_by", "started_at"]
    list_filter = ["workflow", "status"]
    readonly_fields = ["parameters", "input_info", "software", "log", "started_at", "finished_at"]
    inlines = [OutputInline]


@admin.register(SubstrateMark)
class SubstrateMarkAdmin(admin.ModelAdmin):
    list_display = ["file", "experiment", "substrate_start", "total_slices", "channel", "marked_by", "marked_at"]
