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
    // Tables. "table" opens a size picker; the other buttons only appear
    // when the cursor is inside a table.
    ["table", "table-row-above", "table-row-below", "table-col-left", "table-col-right",
     "table-row-delete", "table-col-delete", "table-delete"],
    ["clean"],                                        // remove formatting
  ];

  // Icon (Bootstrap Icons) and tooltip of each table button.
  const TABLE_BUTTONS = {
    "table": ["bi-table", "Insert a table"],
    "table-row-above": ["bi-arrow-bar-up", "Insert a row above"],
    "table-row-below": ["bi-arrow-bar-down", "Insert a row below"],
    "table-col-left": ["bi-arrow-bar-left", "Insert a column on the left"],
    "table-col-right": ["bi-arrow-bar-right", "Insert a column on the right"],
    "table-row-delete": ["bi-dash-square", "Delete this row"],
    "table-col-delete": ["bi-dash-square-dotted", "Delete this column"],
    "table-delete": ["bi-x-square", "Delete the table"],
  };
  const MAX_ROWS = 8, MAX_COLS = 8;

  function looksLikeHtml(text) {
    return /^\s*<(p|ol|ul|blockquote|br|table)[\s>/]/.test(text);
  }

  // A small grid that appears under the table button: hover to choose the
  // size (e.g. 3 x 4), click to insert.
  function buildSizePicker(button, onPick) {
    const picker = document.createElement("div");
    picker.className = "table-picker";
    picker.hidden = true;
    const grid = document.createElement("div");
    grid.className = "table-picker-grid";
    grid.style.gridTemplateColumns = `repeat(${MAX_COLS}, 1fr)`;
    const label = document.createElement("div");
    label.className = "table-picker-label";
    label.textContent = "Choose the size";
    for (let r = 1; r <= MAX_ROWS; r++) {
      for (let c = 1; c <= MAX_COLS; c++) {
        const cell = document.createElement("span");
        cell.dataset.r = r; cell.dataset.c = c;
        grid.append(cell);
      }
    }
    grid.addEventListener("mouseover", (e) => {
      const { r, c } = e.target.dataset;
      if (!r) return;
      grid.querySelectorAll("span").forEach((s) => {
        s.classList.toggle("on", +s.dataset.r <= +r && +s.dataset.c <= +c);
      });
      label.textContent = `${r} × ${c} (rows × columns)`;
    });
    grid.addEventListener("mousedown", (e) => e.preventDefault()); // keep the cursor in the editor
    grid.addEventListener("click", (e) => {
      const { r, c } = e.target.dataset;
      if (!r) return;
      picker.hidden = true;
      onPick(+r, +c);
    });
    picker.append(grid, label);
    button.parentElement.style.position = "relative";
    button.parentElement.append(picker);
    document.addEventListener("click", (e) => {
      if (!picker.contains(e.target) && !button.contains(e.target)) picker.hidden = true;
    });
    return picker;
  }

  document.querySelectorAll("textarea[data-richtext]").forEach((textarea) => {
    const holder = document.createElement("div");
    holder.className = "richtext-editor";
    textarea.after(holder);
    textarea.hidden = true;
    textarea.required = false; // the browser cannot validate a hidden field; Django does it

    let picker; // created after Quill builds the toolbar
    const tableModule = () => quill.getModule("table");
    const handlers = {
      "table": () => { picker.hidden = !picker.hidden; },
      "table-row-above": () => tableModule().insertRowAbove(),
      "table-row-below": () => tableModule().insertRowBelow(),
      "table-col-left": () => tableModule().insertColumnLeft(),
      "table-col-right": () => tableModule().insertColumnRight(),
      "table-row-delete": () => tableModule().deleteRow(),
      "table-col-delete": () => tableModule().deleteColumn(),
      "table-delete": () => tableModule().deleteTable(),
    };

    const quill = new Quill(holder, {
      theme: "snow",
      modules: { toolbar: { container: TOOLBAR, handlers }, table: true },
    });

    // Give the table buttons their icons and tooltips.
    const toolbar = quill.getModule("toolbar").container;
    for (const [name, [icon, title]] of Object.entries(TABLE_BUTTONS)) {
      const button = toolbar.querySelector(`.ql-${name}`);
      button.innerHTML = `<i class="bi ${icon}"></i>`;
      button.title = title;
      button.type = "button";
      if (name !== "table") button.classList.add("table-action");
    }
    picker = buildSizePicker(toolbar.querySelector(".ql-table"), (rows, cols) => {
      quill.focus();
      tableModule().insertTable(rows, cols);
    });

    // Show the row/column buttons only when the cursor is in a table.
    function updateTableButtons() {
      const range = quill.getSelection();
      const [table] = range ? tableModule().getTable(range) : [null];
      toolbar.classList.toggle("in-table", Boolean(table));
    }
    quill.on("editor-change", updateTableButtons);
    updateTableButtons();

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
