// Turns every <textarea data-richtext> into a Quill formatting editor.
// The textarea stays in the form (hidden): before the form is sent, we copy
// the editor's HTML into it, so Django receives it like any other field.
//
// Tables use the quill-table-better plugin (MIT licence, vendored in
// static/vendor/quill-table-better): merged cells, header row, several lines
// per cell, cell colours. Click in a table to see its menu.
(function () {
  Quill.register({ "modules/table-better": QuillTableBetter }, true);

  // The toolbar layout and the extra tools are defined in editor-tools.js.
  const TOOLBAR = ElnEditorTools.TOOLBAR;

  // Table menu: "Copy table" and our own "Cut table" (copy, then delete).
  // The plugin's copyTable() only uses navigator.clipboard, which browsers
  // block on plain-http pages, so it is replaced by one that uses
  // ElnClipboard (clipboard.js) and therefore also works after deployment.
  function setUpTableCopyCut(quill) {
    const menus = quill.getModule("table-better").tableMenus;

    menus.copyTable = async function () {
      const table = this.table;
      const blot = table && Quill.find(table);
      if (!blot) return false;
      const html = "<p><br></p>" + blot.getCopyTable(); // plugin helper: clean table HTML
      const ok = await ElnClipboard.copyRich(html, ElnClipboard.tableText(table));
      // Put the cursor just after the table and close the menu (as the plugin does).
      this.quill.setSelection(this.quill.getIndex(blot) + blot.length(), Quill.sources.SILENT);
      this.tableBetter.hideTools();
      return ok;
    };

    // Copy or cut one table (used by the table menu and the floating buttons).
    async function copyTable(table) {
      menus.table = table;
      return menus.copyTable();
    }
    async function cutTable(table) {
      const ok = await copyTable(table);
      if (!ok) {
        alert("The table could not be copied, so it was not removed.");
        return;
      }
      menus.table = table; // copyTable() closed the menu; tell deleteTable() which table
      menus.deleteTable();
    }

    // 1. "Cut table" in the plugin's table menu, next to its "Copy table".
    const item = document.createElement("div");
    item.className = "ql-table-dropdown eln-table-cut";
    item.dataset.category = "cut";
    item.title = "Cut table";
    item.innerHTML = '<span class="ql-table-tooltip-hover"><i class="bi bi-scissors"></i></span>';
    item.addEventListener("click", () => menus.table && cutTable(menus.table));
    const copyItem = menus.root.querySelector('[data-category="copy"]');
    menus.root.insertBefore(item, copyItem ? copyItem.nextSibling : null);

    // 2. Visible "Copy table" / "Cut table" buttons above the table under the
    //    mouse (or the cursor), like in the notebook. They live OUTSIDE the
    //    editable area so they never become part of the entry's content.
    const bar = document.createElement("div");
    bar.className = "editor-table-actions";
    bar.hidden = true;
    bar.innerHTML =
      '<button type="button" class="btn btn-sm btn-light" data-act="copy"><i class="bi bi-clipboard"></i> Copy table</button>' +
      '<button type="button" class="btn btn-sm btn-light" data-act="cut"><i class="bi bi-scissors"></i> Cut table</button>';
    quill.container.append(bar);
    let current = null, hideTimer = null;

    function showFor(table) {
      clearTimeout(hideTimer);
      current = table;
      const box = quill.container.getBoundingClientRect();
      const t = table.getBoundingClientRect();
      bar.style.top = `${t.top - box.top - 30}px`;
      bar.style.right = `${Math.max(box.right - t.right, 4)}px`;
      bar.hidden = false;
    }
    function tableAtCursor() {
      const range = quill.getSelection();
      if (!range) return null;
      const [line] = quill.getLine(range.index);
      return (line && line.domNode.closest && line.domNode.closest("table")) || null;
    }
    function hideSoon() {
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => {
        const table = tableAtCursor(); // keep the buttons while the cursor is in a table
        if (table) { showFor(table); return; }
        bar.hidden = true; current = null;
      }, 400);
    }
    quill.root.addEventListener("mouseover", (e) => {
      const table = e.target.closest("table");
      if (table) showFor(table); else if (!bar.matches(":hover")) hideSoon();
    });
    quill.root.addEventListener("mouseleave", hideSoon);
    bar.addEventListener("mouseenter", () => clearTimeout(hideTimer));
    bar.addEventListener("mouseleave", hideSoon);
    quill.on("selection-change", (range) => {
      if (!range) return;
      const table = tableAtCursor();
      if (table) showFor(table); else if (!quill.root.matches(":hover")) hideSoon();
    });
    bar.addEventListener("mousedown", (e) => e.preventDefault()); // keep the cursor in the editor
    bar.addEventListener("click", async (e) => {
      const button = e.target.closest("button");
      if (!button || !current) return;
      const table = current;
      if (button.dataset.act === "cut") {
        await cutTable(table);
        bar.hidden = true;
      } else {
        const ok = await copyTable(table);
        button.innerHTML = ok ? '<i class="bi bi-check2"></i> Copied' : '<i class="bi bi-x"></i> Copy failed';
        setTimeout(() => { button.innerHTML = '<i class="bi bi-clipboard"></i> Copy table'; }, 1800);
      }
    });
  }

  function looksLikeHtml(text) {
    return /^\s*<(p|ol|ul|blockquote|br|table|div|h1|h2|h3)[\s>/]/.test(text);
  }

  document.querySelectorAll("textarea[data-richtext]").forEach((textarea) => {
    const holder = document.createElement("div");
    holder.className = "richtext-editor";
    textarea.after(holder);
    textarea.hidden = true;
    textarea.required = false; // the browser cannot validate a hidden field; Django does it

    let quill;
    quill = new Quill(holder, {
      theme: "snow",
      modules: {
        table: false, // Quill's basic table module is replaced by table-better
        toolbar: { container: TOOLBAR, handlers: ElnEditorTools.handlersFor(() => quill) },
        uploader: ElnEditorTools.uploader,
        history: { userOnly: true },
        "table-better": {
          language: "en_US",
          // Menu shown when the cursor is in a table.
          menus: ["column", "row", "merge", "table", "cell", "wrap", "copy", "delete"],
          toolbarTable: true,
        },
        keyboard: { bindings: QuillTableBetter.keyboardBindings },
      },
    });
    const insertButton = quill.getModule("toolbar").container.querySelector(".ql-table-better");
    if (insertButton) insertButton.title = "Insert a table";
    setUpTableCopyCut(quill);
    ElnEditorTools.setUp(quill, textarea);
    ElnImageResize.setUp(quill);
    ElnFigureBoard.setUp(quill, textarea);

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
      if (!quill.getText().trim() && !quill.root.querySelector("table, img, .figure-board")) {
        textarea.value = "";
        return;
      }
      textarea.value = quill.root.innerHTML;
    });
  });
})();
