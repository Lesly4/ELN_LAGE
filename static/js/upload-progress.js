/* Progress bar for file uploads (forms with data-upload-progress).
 *
 * A normal form submit shows nothing while a 2 GB file travels to the
 * server. Here the form is sent with XMLHttpRequest, whose upload.onprogress
 * event tells how many bytes have been sent. The server answers a redirect
 * with {"redirect": url} (see experiments/uploads.py), or the page again
 * with error messages, which then replaces the current page.
 */
(function () {
  "use strict";

  // A <button> without type is a submit button too.
  const SUBMIT = 'button:not([type]), button[type="submit"], input[type="submit"]';

  function human(bytes) {
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
    return `${bytes.toFixed(i ? 1 : 0)} ${units[i]}`;
  }

  function totalSize(form) {
    let total = 0;
    form.querySelectorAll('input[type="file"]').forEach((input) => {
      for (const f of input.files) total += f.size;
    });
    return total;
  }

  function progressBox(form) {
    let box = form.querySelector(".upload-progress");
    if (!box) {
      box = document.createElement("div");
      box.className = "upload-progress";
      box.innerHTML = '<div class="progress" role="progressbar" aria-label="Upload progress">' +
        '<div class="progress-bar progress-bar-striped progress-bar-animated" style="width: 0%"></div></div>' +
        '<div class="small text-muted mt-1 upload-progress-text"></div>';
      const anchor = form.querySelector("[data-upload-progress-here]") || form.querySelector(SUBMIT);
      (anchor.closest(".modal-footer, .d-flex") || anchor).before(box);
    }
    return box;
  }

  function setUp(form) {
    form.addEventListener("submit", (event) => {
      const total = totalSize(form);
      if (!total || !window.FormData || !window.XMLHttpRequest) return; // normal submit
      event.preventDefault();
      const box = progressBox(form);
      const bar = box.querySelector(".progress-bar");
      const text = box.querySelector(".upload-progress-text");
      form.querySelectorAll(SUBMIT).forEach((b) => { b.disabled = true; });
      const started = Date.now();

      const xhr = new XMLHttpRequest();
      xhr.open("POST", form.action || window.location.href);
      xhr.setRequestHeader("X-Upload-Progress", "1");
      xhr.upload.onprogress = (e) => {
        if (!e.lengthComputable) return;
        const pct = Math.round((e.loaded / e.total) * 100);
        const seconds = (Date.now() - started) / 1000;
        const speed = seconds > 0.5 ? ` · ${human(e.loaded / seconds)}/s` : "";
        bar.style.width = pct + "%";
        text.textContent = `Uploading ${human(e.loaded)} of ${human(e.total)} (${pct}%)${speed}`;
      };
      xhr.upload.onload = () => {
        bar.style.width = "100%";
        text.textContent = form.dataset.uploadProgress || "Upload complete. Saving and computing the checksum...";
      };
      xhr.onload = () => {
        const type = xhr.getResponseHeader("Content-Type") || "";
        if (type.includes("application/json")) {
          try {
            const target = new URL(JSON.parse(xhr.responseText).redirect, window.location.href);
            if (target.pathname + target.search === window.location.pathname + window.location.search) {
              // Same page with only a different #tab: assign() would not reload it.
              window.history.replaceState(null, "", target.href);
              window.location.reload();
            } else {
              window.location.assign(target.href);
            }
            return;
          } catch (err) { /* not JSON after all: show it below */ }
        }
        // The page with form errors (or an error page): show it.
        document.open(); document.write(xhr.responseText); document.close();
      };
      xhr.onerror = () => {
        text.textContent = "The upload failed (connection lost or file refused by the server). Please try again.";
        bar.classList.add("bg-danger");
        form.querySelectorAll(SUBMIT).forEach((b) => { b.disabled = false; });
      };
      xhr.send(new FormData(form));
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("form[data-upload-progress]").forEach(setUp);
  });
})();
