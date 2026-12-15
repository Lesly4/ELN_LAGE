"""One place for the upload size limit (setting ELN_MAX_UPLOAD_MB).

ELN_MAX_UPLOAD_MB=0 means no limit. Large uploads never go through RAM:
Django streams anything above FILE_UPLOAD_MAX_MEMORY_SIZE to a temporary
file, and the checksum is computed chunk by chunk.
"""

from django.conf import settings


def limit_bytes():
    """The maximum size of one file in bytes, or None for no limit."""
    mb = settings.ELN_MAX_UPLOAD_MB
    return mb * 1024 * 1024 if mb > 0 else None


def limit_label():
    """'10 GB', '500 MB' or 'no size limit', for help texts and messages."""
    mb = settings.ELN_MAX_UPLOAD_MB
    if mb <= 0:
        return "no size limit"
    if mb >= 1024 and mb % 1024 == 0:
        return f"{mb // 1024} GB"
    return f"{mb} MB"


def too_big(files):
    """Names of the files that exceed the limit."""
    limit = limit_bytes()
    return [f.name for f in files if limit and f.size > limit]


def help_text(prefix="You can select several files."):
    label = limit_label()
    return f"{prefix} {'Max ' + label + ' each' if label != 'no size limit' else 'No size limit'}."


class UploadProgressMiddleware:
    """Lets static/js/upload-progress.js show a progress bar for big uploads.

    That script sends the form with XMLHttpRequest (the only browser API that
    reports upload progress) and the header X-Upload-Progress. A browser would
    follow a redirect silently, so for those requests the redirect is turned
    into a small JSON answer {"redirect": url}; the script then opens that
    page itself, and the success message is shown there as usual.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.headers.get("X-Upload-Progress") == "1" and response.status_code in (301, 302, 303):
            from django.http import JsonResponse

            return JsonResponse({"redirect": response["Location"]})
        return response
