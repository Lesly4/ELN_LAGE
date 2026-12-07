"""Projects: the top level of the notebook. A project groups as many
experiments as needed (Project 1 -> N Experiment), like a folder."""

from django.conf import settings
from django.db import models
from django.urls import reverse
from django.utils import timezone

from experiments.identifiers import next_identifier


class Project(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        ON_HOLD = "on_hold", "On hold"
        COMPLETED = "completed", "Completed"
        ARCHIVED = "archived", "Archived"

    identifier = models.CharField(
        max_length=50,
        unique=True,
        blank=True,
        help_text="Your own ID for this project (e.g. LIVER-OXSTRESS). "
                  "Leave empty to get one automatically, e.g. PRJ-2026-001.",
    )
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, help_text="What the project is about.")
    aims = models.TextField("aims", blank=True, help_text="The questions the project wants to answer.")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    responsible = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="projects_responsible",
        help_text="Principal investigator or project lead.",
    )
    start_date = models.DateField(default=timezone.localdate)
    end_date = models.DateField(null=True, blank=True)
    funding = models.CharField(max_length=200, blank=True, help_text="Grant or funding source, if any.")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="projects_created", editable=False,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "-created_at"]

    def __str__(self):
        return f"{self.identifier} {self.title}"

    def get_absolute_url(self):
        return reverse("projects:detail", kwargs={"pk": self.pk})

    def save(self, *args, **kwargs):
        if not self.identifier:
            year = self.start_date.year if self.start_date else timezone.localdate().year
            self.identifier = next_identifier(Project.objects.all(), f"PRJ-{year}-", 3)
        super().save(*args, **kwargs)


class ProjectMembership(models.Model):
    """Who may see or change a project, and with which role.

    viewer: reads everything, changes nothing.
    editor: also creates and changes experiments, entries, samples, files, equipment.
    owner:  also edits the project, manages its members, deletes for good.
    """

    class Role(models.TextChoices):
        VIEWER = "viewer", "Viewer"
        EDITOR = "editor", "Editor"
        OWNER = "owner", "Owner"

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="project_memberships")
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.EDITOR)
    added_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="+", editable=False)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "user"], name="one_membership_per_user")]
        ordering = ["project", "user__username"]

    def __str__(self):
        return f"{self.user} is {self.role} of {self.project.identifier}"


class ProjectInvitation(models.Model):
    """A seat kept for someone who has no account yet.

    An owner adds people by email. If nobody has that email yet, we store an
    invitation. When a person signs up and confirms that email address, every
    invitation for it turns into a ProjectMembership with the chosen role
    (see accept_invitations below). Emails are stored in lower case so that
    "Anna@Lab.org" and "anna@lab.org" match.
    """

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField()
    role = models.CharField(max_length=10, choices=ProjectMembership.Role.choices,
                            default=ProjectMembership.Role.EDITOR)
    invited_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+", editable=False)
    invited_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["project", "email"], name="one_invitation_per_email")]
        ordering = ["project", "email"]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.email} invited as {self.role} of {self.project.identifier}"


def accept_invitations(user):
    """Turn every invitation for user.email into a membership. Returns the projects joined.

    Call it only once the user has PROVED they own the address (email
    confirmation), otherwise anyone could type a colleague's email to get in.
    """
    if not user.email:
        return []
    joined = []
    for invitation in ProjectInvitation.objects.filter(email__iexact=user.email).select_related("project"):
        ProjectMembership.objects.get_or_create(
            project=invitation.project, user=user,
            defaults={"role": invitation.role, "added_by": invitation.invited_by})
        joined.append(invitation.project)
        invitation.delete()
    return joined
