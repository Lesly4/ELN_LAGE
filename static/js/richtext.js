// Turns every <textarea data-richtext> into a Quill formatting editor.
// The textarea stays in the form (hidden): before the form is sent, we copy
// the editor's HTML into it, so Django receives it like any other field.
(function () {
  const TOOLBAR = [
    [{ font: [] }],                                   // Sans Serif / Serif / Monospace
    [{ size: ["small", false, "large", "huge"] }],    // text size
    ["bold", "italic", "underline"],
    [{ color: [] }],                                  // text colour
    [{ align: [] }],
    [{ list: "ordered" }, { list: "bullet" }],
    [{ indent: "-1" }, { indent: "+1" }],
    ["blockquote", "strike"],
    ["clean"],                                        // remove formatting
  ];

  function looksLikeHtml(text) {
    return /^\s*<(p|ol|ul|blockquote|br)[\s>/]/.test(text);
  }

  document.querySelectorAll("textarea[data-richtext]").forEach((textarea) => {
    const holder = document.createElement("div");
    holder.className = "richtext-editor";
    textarea.after(holder);
    textarea.hidden = true;
    textarea.required = false; // the browser cannot validate a hidden field; Django does it

    const quill = new Quill(holder, { theme: "snow", modules: { toolbar: TOOLBAR } });

    // Load the existing content (when editing an entry).
    if (textarea.value) {
      if (looksLikeHtml(textarea.value)) {
        quill.clipboard.dangerouslyPasteHTML(textarea.value); // already cleaned by the server
      } else {
        quill.setText(textarea.value); // older plain-text entries
      }
    }

    textarea.form.addEventListener("submit", () => {
      textarea.value = quill.getText().trim() ? quill.root.innerHTML : "";
    });
  });
})();
