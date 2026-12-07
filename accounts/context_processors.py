from django.conf import settings


def signup(request):
    """Lets the login page show the "Create an account" link only when sign-up is on."""
    return {"signup_enabled": settings.ELN_ALLOW_SIGNUP}
