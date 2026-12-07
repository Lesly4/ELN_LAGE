from django.contrib import admin

from .models import Attachment, AttachmentRevision, Entry, EntryRevision, Experiment, Sample


class SampleInline(admin.TabularInline):
    model = Sample
    extra = 0


@admin.register(Experiment)
class ExperimentAdmin(admin.ModelAdmin):
    list_display = ["identifier", "title", "project", "status", "responsible", "start_date", "is_deleted"]
    list_filter = ["is_deleted", "project", "status", "responsible", "start_date"]
    search_fields = ["identifier", "title", "summary", "objective"]
    readonly_fields = ["identifier", "created_by", "created_at", "updated_at", "is_deleted", "deleted_at", "deleted_by"]
    inlines = [SampleInline]

    def get_queryset(self, request):
        # Administrators also see experiments that are in the trash.
        return Experiment.all_objects.all()

    def save_model(self, request, obj, form, change):
        if not change:  # record who created it, only on first save
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


class EntryRevisionInline(admin.TabularInline):
    model = EntryRevision
    extra = 0
    can_delete = False
    readonly_fields = ["edited_at", "edited_by", "reason", "entry_type", "occurred_at", "content", "sample_labels"]

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Entry)
class EntryAdmin(admin.ModelAdmin):
    list_display = ["experiment", "entry_type", "occurred_at", "author", "last_edited_at", "is_deleted"]
    list_filter = ["is_deleted", "entry_type", "experiment"]
    search_fields = ["content"]
    readonly_fields = ["author", "recorded_at", "last_edited_at", "is_deleted", "deleted_at", "deleted_by", "deletion_reason"]
    inlines = [EntryRevisionInline]

    def get_readonly_fields(self, request, obj=None):
        # Edits go through the normal pages, which record the history.
        # In the admin, saved entries are read-only so no change escapes the history.
        if obj is not None:
            return [*self.readonly_fields, "experiment", "entry_type", "content", "occurred_at", "amends", "samples"]
        return self.readonly_fields

    def save_model(self, request, obj, form, change):
        if not change:
            obj.author = request.user
        super().save_model(request, obj, form, change)


@admin.register(Sample)
class SampleAdmin(admin.ModelAdmin):
    list_display = ["label", "experiment", "sample_type", "condition"]
    search_fields = ["label", "sample_type", "condition"]


class AttachmentRevisionInline(admin.TabularInline):
    model = AttachmentRevision
    extra = 0
    can_delete = False
    readonly_fields = ["edited_at", "edited_by", "category", "description", "entry_label"]

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Attachment)
class AttachmentAdmin(admin.ModelAdmin):
    inlines = [AttachmentRevisionInline]
    list_display = ["original_name", "experiment", "category", "size", "uploaded_by", "uploaded_at", "is_deleted"]
    list_filter = ["is_deleted", "category"]
    search_fields = ["original_name", "description", "sha256"]
    readonly_fields = ["original_name", "size", "content_type", "sha256", "uploaded_by", "uploaded_at",
                       "is_deleted", "deleted_at", "deleted_by", "file", "experiment", "last_edited_at",
                       "category", "description", "entry"]  # edit through the experiment page (keeps history)

    def has_add_permission(self, request):
        return False  # upload through the experiment page, which computes the checksum
