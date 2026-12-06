// Turns every <textarea data-richtext> into a Quill formatting editor.
// The textarea stays in the form (hidden): before the form is sent, we copy
// the editor's HTML into it, so Django receives it like any other field.
//
// Tables use the quill-table-better plugin (MIT licence, vendored in
// static/vendor/quill-table-better): merged cells, header row, several lines
// per cell, cell colours. Click in a table to see its menu.
(function () {
  Quill.register({ "modules/table-better": QuillTableBetter }, true);

  const TOOLBAR = [
    [{ font: [] }],                                   // Sans Serif / Serif / Monospace
    [{ size: ["small", false, "large", "huge"] }],    // text size
    ["bold", "italic", "underline"],
    [{ color: [] }],                                  // text colour
    [{ align: [] }],
    [{ list: "ordered" }, { list: "bullet" }],
    [{ indent: "-1" }, { indent: "+1" }],
    ["blockquote", "strike"],
    ["table-better"],                                 // insert a table (size picker)
    ["clean"],                                        // remove formatting
  ];

  function looksLikeHtml(text) {
    return /^\s*<(p|ol|ul|blockquote|br|table|div)[\s>/]/.test(text);
  }

  document.querySelectorAll("textarea[data-richtext]").forEach((textarea) => {
    const holder = document.createElement("div");
    holder.className = "richtext-editor";
    textarea.after(holder);
    textarea.hidden = true;
    textarea.required = false; // the browser cannot validate a hidden field; Django does it

    const quill = new Quill(holder, {
      theme: "snow",
      modules: {
        table: false, // Quill's basic table module is replaced by table-better
        toolbar: TOOLBAR,
        "table-better": {
          language: "en_US",
          // Menu shown when the cursor is in a table.
          menus: ["column", "row", "merge", "table", "cell", "wrap", "delete"],
          toolbarTable: true,
        },
        keyboard: { bindings: QuillTableBetter.keyboardBindings },
      },
    });
    const insertButton = quill.getModule("toolbar").container.querySelector(".ql-table-better");
    if (insertButton) insertButton.title = "Insert a table";

    // Load the existing content (when editing an entry). The plugin asks for
    // updateContents() instead of setContents()/pasteHTML so tables load correctly.
    if (textarea.value) {
      if (looksLikeHtml(textarea.value)) {
        const delta = quill.clipboard.convert({ html: textarea.value }); // already cleaned by the server
        quill.updateContents(delta, Quill.sources.USER);
        quill.history.clear(); // loading is not an edit the user should undo
        quill.setSelection(null);
      } else {
        quill.setText(textarea.value); // older plain-text entries
      }
    }

    textarea.form.addEventListener("submit", () => {
      if (!quill.getText().trim() && !quill.root.querySelector("table")) {
        textarea.value = "";
        return;
      }
      textarea.value = quill.root.innerHTML;
    });
  });
})();
