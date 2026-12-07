"""Sign-up with email confirmation.

Why confirm the email? Project owners add people BY EMAIL, and invitations
are matched on the email address. Without proof that you own the address,
anybody could sign up as "colleague@lab.org" and walk into their projects.

Flow: sign-up form -> inactive account + email with a one-time link ->
the link activates the account, logs the person in and turns pending
invitations into project memberships.
"""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views import View

from projects.models import accept_invitations

from .forms import SignUpForm


def activation_link(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return request.build_absolute_uri(reverse("activate", args=[uid, token]))


class SignUpView(View):
    template_name = "registration/signup.html"

    def dispatch(self, request, *args, **kwargs):
        if not settings.ELN_ALLOW_SIGNUP:
            raise Http404("Sign-up is disabled on this server.")
        if request.user.is_authenticated:
            return redirect("projects:list")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        return render(request, self.template_name, {"form": SignUpForm()})

    def post(self, request):
        form = SignUpForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)
        email = form.cleaned_data["email"]
        with transaction.atomic():
            # An earlier sign-up with this address that was never confirmed is replaced,
            # so a stranger cannot "reserve" someone else's email address.
            get_user_model().objects.filter(email__iexact=email, is_active=False, last_login__isnull=True).delete()
            user = form.save(commit=False)
            user.is_active = False
            user.save()
        link = activation_link(request, user)
        send_mail("Confirm your ELN account",
                  f"Hello {user.first_name},\n\nOpen this link to confirm your email address and activate "
                  f"your account ({user.username}):\n{link}\n\nIf you did not sign up, ignore this email.",
                  None, [email])
        # In development emails are only printed in the terminal; showing the link
        # on the page saves a trip there. Never on a real server (DEBUG=0).
        dev_link = link if settings.DEBUG and "console" in settings.MAILERS["default"]["BACKEND"] else None
        return render(request, "registration/signup_done.html", {"email": email, "dev_link": dev_link})


class ActivateView(View):
    def get(self, request, uidb64, token):
        User = get_user_model()
        try:
            user = User.objects.get(pk=urlsafe_base64_decode(uidb64).decode())
        except (User.DoesNotExist, ValueError, TypeError, OverflowError):
            user = None
        if user is None or user.is_active or not default_token_generator.check_token(user, token):
            return render(request, "registration/activation_invalid.html", status=400)
        user.is_active = True
        user.save(update_fields=["is_active"])
        joined = accept_invitations(user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        if joined:
            names = ", ".join(p.identifier for p in joined)
            messages.success(request, f"Welcome! Your account is active and you joined: {names}.")
        else:
            messages.success(request, "Welcome! Your account is active. You will see a project as soon as "
                                      "its owner adds you with your email address.")
        return redirect("projects:list")
