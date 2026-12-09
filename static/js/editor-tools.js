// Extra word-processor tools for the entry editor (inspired by LibreOffice
// Writer's toolbar): undo/redo, cut/copy/paste, clone formatting, find &
// replace, spell check, formatting marks, more fonts, sizes in points, line
// spacing, images, special characters, Ctrl+S.
//
// This file must be loaded BEFORE richtext.js: it registers the extra formats
// (fonts, sizes, line spacing) with Quill, then richtext.js builds the editors
// and calls ElnEditorTools.setUp(quill, textarea) for each one.
window.ElnEditorTools = (function () {
  // ---- Formats. KEEP IN SYNC with FONTS / SIZES in experiments/richtext.py.
  const FONTS = ["serif", "monospace", "arial", "times-new-roman", "georgia", "verdana", "trebuchet-ms", "courier-new"];
  // false = the default size (12 pt). small/large/huge only for older entries (hidden in the list).
  const SIZES = ["8pt", "9pt", "10pt", "11pt", false, "14pt", "16pt", "18pt", "20pt", "24pt", "28pt", "36pt",
                 "small", "large", "huge"];
  const LINE_HEIGHTS = [false, "1.15", "1.5", "2", "2.5", "3"]; // false = single

  const Font = Quill.import("formats/font");
  Font.whitelist = FONTS;
  Quill.register(Font, true);
  const Size = Quill.import("formats/size");
  Size.whitelist = SIZES.filter(Boolean);
  Quill.register(Size, true);
  // Line spacing applies to whole paragraphs (BLOCK scope), stored as style="line-height: 1.5".
  const Parchment = Quill.import("parchment");
  const LineHeight = new Parchment.StyleAttributor("lineheight", "line-height", {
    scope: Parchment.Scope.BLOCK, whitelist: LINE_HEIGHTS.filter(Boolean),
  });
  Quill.register({ "formats/lineheight": LineHeight }, true);

  // ---- The toolbar, in groups (a group = buttons separated by a small space).
  const TOOLBAR = [
    ["undo", "redo"],
    ["cut", "copy", "paste", "clone-format"],
    ["find", "spellcheck", "marks"],
    [{ header: [1, 2, 3, false] }],
    [{ font: [false, ...FONTS] }],
    [{ size: SIZES }],
    ["bold", "italic", "underline", "strike", { script: "super" }, { script: "sub" }],
    [{ color: [] }, { background: [] }],
    ["clean"],
    [{ align: "" }, { align: "center" }, { align: "right" }, { align: "justify" }],
    [{ list: "bullet" }, { list: "ordered" }, { list: "check" }],
    [{ indent: "-1" }, { indent: "+1" }],
    [{ lineheight: LINE_HEIGHTS }],
    [{ direction: "rtl" }],
    ["blockquote", "link", "image", "figure-board", "special-char", "table-better"],
  ];

  // Icons for our own buttons (Bootstrap Icons, or a character).
  const ICONS = {
    "undo": '<i class="bi bi-arrow-counterclockwise"></i>',
    "redo": '<i class="bi bi-arrow-clockwise"></i>',
    "cut": '<i class="bi bi-scissors"></i>',
    "copy": '<i class="bi bi-files"></i>',
    "paste": '<i class="bi bi-clipboard"></i>',
    "clone-format": '<i class="bi bi-brush"></i>',
    "find": '<i class="bi bi-search"></i>',
    "spellcheck": '<i class="bi bi-spellcheck"></i>',
    "marks": '<span class="tool-char">¶</span>',
    "special-char": '<span class="tool-char">Ω</span>',
    "figure-board": '<i class="bi bi-easel"></i>',
  };
  // Tooltips, for every button and list.
  const TITLES = {
    "undo": "Undo (Ctrl+Z)", "redo": "Redo (Ctrl+Y)",
    "cut": "Cut (Ctrl+X)", "copy": "Copy (Ctrl+C)", "paste": "Paste (Ctrl+V)",
    "clone-format": "Clone formatting: select text, click here, then select the text to format",
    "find": "Find and replace (Ctrl+F)", "spellcheck": "Spell check on/off", "marks": "Show formatting marks",
    "header": "Paragraph style", "font": "Font", "size": "Font size", "lineheight": "Line spacing",
    "bold": "Bold (Ctrl+B)", "italic": "Italic (Ctrl+I)", "underline": "Underline (Ctrl+U)", "strike": "Strikethrough",
    "script-super": "Superscript (e.g. cm²)", "script-sub": "Subscript (e.g. H₂O)",
    "color": "Font colour", "background": "Highlighting colour", "clean": "Clear direct formatting",
    "align-": "Align left", "align-center": "Centre", "align-right": "Align right", "align-justify": "Justify",
    "list-bullet": "Bulleted list", "list-ordered": "Numbered list", "list-check": "Checklist",
    "indent--1": "Decrease indent", "indent-+1": "Increase indent", "direction-rtl": "Right-to-left text",
    "blockquote": "Quotation", "link": "Insert link", "image": "Insert image",
    "figure-board": "Insert a figure board (place images, labels and arrows freely)",
    "special-char": "Special character (µ, °, ±, α, ²...)", "table-better": "Insert table",
  };

  // Symbols often needed in a lab notebook.
  const SPECIAL_CHARS = [
    "µ", "°", "℃", "±", "×", "÷", "≈", "≠", "≤", "≥", "∞", "√", "∑", "∫", "∆", "‰",
    "α", "β", "γ", "δ", "ε", "θ", "λ", "π", "ρ", "σ", "τ", "φ", "χ", "ψ", "ω", "Ω",
    "²", "³", "⁻", "¹", "⁺", "₀", "₁", "₂", "₃", "½", "¼", "Å", "→", "←", "↑", "↓",
    "⇌", "•", "†", "‡", "§", "©", "®", "™", "€", "£", "…", "–", "—", "«", "»", "✓",
  ];

  function handlersFor(getQuill) {
    const q = () => getQuill();
    return {
      undo: () => q().history.undo(),
      redo: () => q().history.redo(),
      cut: () => { q().focus(); document.execCommand("cut"); },
      copy: () => { q().focus(); document.execCommand("copy"); },
      paste: () => pasteFromButton(q()),
      "clone-format": () => q().__eln.startClone(),
      find: () => q().__eln.toggleFind(),
      spellcheck: () => q().__eln.toggleSpellcheck(),
      marks: () => q().__eln.toggleMarks(),
      "special-char": () => q().__eln.toggleSpecialChars(),
      image: () => q().__eln.chooseImage(),
      "figure-board": () => q().__eln.openFigureBoard(),
    };
  }

  // ---- Paste button. Browsers only let a page READ the clipboard on secure
  // pages (https or localhost) and after asking the user. Ctrl+V always works.
  async function pasteFromButton(quill) {
    const range = quill.getSelection(true);
    if (window.isSecureContext && navigator.clipboard && navigator.clipboard.read) {
      try {
        const items = await navigator.clipboard.read();
        let html = null, text = null;
        for (const item of items) {
          if (item.types.includes("text/html")) html = await (await item.getType("text/html")).text();
          if (item.types.includes("text/plain")) text = await (await item.getType("text/plain")).text();
        }
        const delta = quill.clipboard.convert({ html: html || undefined, text: text || "" });
        const Delta = Quill.import("delta");
        quill.updateContents(new Delta().retain(range.index).delete(range.length).concat(delta), "user");
        quill.setSelection(range.index + delta.length(), 0, "silent");
        return;
      } catch (error) { /* permission refused: show the hint below */ }
    }
    quill.__eln.notice("Press Ctrl+V (Cmd+V on Mac) to paste. The browser does not let the button read the clipboard here.");
  }

  // Text of the document where every embed (image...) counts as one character,
  // so positions match Quill's indexes (getText() skips embeds).
  function fullText(quill) {
    return quill.getContents().ops.map((op) => (typeof op.insert === "string" ? op.insert : "￼")).join("");
  }

  function setUp(quill, textarea) {
    const toolbar = quill.getModule("toolbar").container;
    const api = {};
    quill.__eln = api;

    // Icons and tooltips.
    toolbar.querySelectorAll("button, .ql-picker").forEach((el) => {
      const name = [...el.classList].find((c) => c.startsWith("ql-") && c !== "ql-picker" && c !== "ql-active")?.slice(3);
      if (!name) return;
      if (ICONS[name] && el.tagName === "BUTTON") el.innerHTML = ICONS[name];
      const key = el.value !== undefined && el.tagName === "BUTTON" && el.value ? `${name}-${el.value}` : (el.tagName === "BUTTON" && name === "align" ? "align-" : name);
      if (TITLES[key] || TITLES[name]) el.title = TITLES[key] || TITLES[name];
    });

    // A small message line under the toolbar.
    const note = document.createElement("div");
    note.className = "editor-notice";
    note.hidden = true;
    toolbar.after(note);
    let noteTimer;
    api.notice = (text) => {
      note.textContent = text;
      note.hidden = false;
      clearTimeout(noteTimer);
      noteTimer = setTimeout(() => { note.hidden = true; }, 5000);
    };
    const button = (name) => toolbar.querySelector(`.ql-${name}`);

    // ---- Spell check (the browser's own dictionary) and formatting marks.
    quill.root.spellcheck = true;
    button("spellcheck").classList.add("ql-active");
    api.toggleSpellcheck = () => {
      quill.root.spellcheck = !quill.root.spellcheck;
      button("spellcheck").classList.toggle("ql-active", quill.root.spellcheck);
      // Browsers redraw the red underlines only when the text is focused again.
      quill.root.blur(); quill.focus();
    };
    api.toggleMarks = () => {
      const on = quill.root.classList.toggle("show-marks");
      button("marks").classList.toggle("ql-active", on);
    };

    // ---- Clone formatting (paintbrush): copy the inline formats of the
    // current text, then apply them to the next text you select. Esc cancels.
    const INLINE = ["bold", "italic", "underline", "strike", "script", "color", "background", "font", "size"];
    let cloned = null;
    api.startClone = () => {
      const range = quill.getSelection(true);
      const formats = quill.getFormat(range);
      cloned = Object.fromEntries(INLINE.map((k) => [k, formats[k] ?? false]));
      button("clone-format").classList.add("ql-active");
      api.notice("Now select the text that should get this formatting (Esc to cancel).");
    };
    quill.on("selection-change", (range, old, source) => {
      if (!cloned || !range || range.length === 0) return;
      quill.formatText(range.index, range.length, cloned, "user");
      cloned = null;
      button("clone-format").classList.remove("ql-active");
    });

    // ---- Find and replace panel.
    const panel = document.createElement("div");
    panel.className = "find-panel";
    panel.hidden = true;
    panel.innerHTML = `
      <input type="search" class="form-control form-control-sm" data-f="find" placeholder="Find">
      <input type="text" class="form-control form-control-sm" data-f="replace" placeholder="Replace with">
      <label class="form-check-label small text-nowrap"><input type="checkbox" class="form-check-input" data-f="case"> Match case</label>
      <span class="small text-muted text-nowrap" data-f="count"></span>
      <div class="btn-group btn-group-sm">
        <button type="button" class="btn btn-outline-secondary" data-f="prev" title="Previous"><i class="bi bi-chevron-up"></i></button>
        <button type="button" class="btn btn-outline-secondary" data-f="next" title="Next (Enter)"><i class="bi bi-chevron-down"></i></button>
      </div>
      <button type="button" class="btn btn-sm btn-outline-secondary" data-f="one">Replace</button>
      <button type="button" class="btn btn-sm btn-outline-secondary" data-f="all">Replace all</button>
      <button type="button" class="btn-close" data-f="close" title="Close (Esc)"></button>`;
    note.after(panel);
    const f = (k) => panel.querySelector(`[data-f="${k}"]`);
    let matches = [], current = -1;

    function search() {
      const needle = f("find").value;
      matches = [];
      if (needle) {
        const matchCase = f("case").checked;
        const hay = matchCase ? fullText(quill) : fullText(quill).toLowerCase();
        const n = matchCase ? needle : needle.toLowerCase();
        for (let i = hay.indexOf(n); i !== -1; i = hay.indexOf(n, i + n.length)) matches.push(i);
      }
      f("count").textContent = needle ? `${matches.length} found` : "";
      return matches;
    }
    function go(step) {
      search();
      if (!matches.length) return;
      const pos = quill.getSelection()?.index ?? 0;
      if (step > 0) current = matches.findIndex((m) => m > pos - (current >= 0 ? 0 : 1));
      else current = matches.map((m) => m < pos).lastIndexOf(true);
      if (current < 0) current = step > 0 ? 0 : matches.length - 1;
      quill.setSelection(matches[current], f("find").value.length, "user");
      quill.scrollSelectionIntoView();
      f("count").textContent = `${current + 1} of ${matches.length}`;
    }
    function replaceAt(index) {
      const length = f("find").value.length;
      const formats = quill.getFormat(index, length); // keep bold, colour... of the replaced text
      quill.deleteText(index, length, "user");
      quill.insertText(index, f("replace").value, formats, "user");
    }
    api.toggleFind = (show) => {
      panel.hidden = show === undefined ? !panel.hidden : !show;
      button("find").classList.toggle("ql-active", !panel.hidden);
      if (!panel.hidden) {
        const sel = quill.getSelection();
        if (sel && sel.length) f("find").value = quill.getText(sel.index, sel.length);
        f("find").focus(); f("find").select(); search();
      }
    };
    f("find").addEventListener("input", () => { current = -1; search(); });
    f("case").addEventListener("change", search);
    f("next").addEventListener("click", () => go(1));
    f("prev").addEventListener("click", () => go(-1));
    f("one").addEventListener("click", () => {
      const sel = quill.getSelection();
      const text = sel && quill.getText(sel.index, sel.length);
      const needle = f("find").value;
      const same = text && (f("case").checked ? text === needle : text.toLowerCase() === needle.toLowerCase());
      if (same) replaceAt(sel.index);
      go(1);
    });
    f("all").addEventListener("click", () => {
      const found = search().slice().reverse(); // from the end, so earlier positions stay valid
      found.forEach(replaceAt);
      f("count").textContent = `${found.length} replaced`;
    });
    f("close").addEventListener("click", () => api.toggleFind(false));
    panel.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); go(e.shiftKey ? -1 : 1); }   // Enter must not submit the form
      if (e.key === "Escape") { e.preventDefault(); api.toggleFind(false); quill.focus(); }
    });

    // ---- Special characters.
    const chars = document.createElement("div");
    chars.className = "special-chars";
    chars.hidden = true;
    chars.innerHTML = SPECIAL_CHARS.map((c) => `<button type="button" title="${c}">${c}</button>`).join("");
    const charButton = button("special-char");
    toolbar.style.position = "relative";
    toolbar.append(chars); // shown just under the toolbar
    chars.addEventListener("mousedown", (e) => e.preventDefault()); // keep the cursor where it is
    chars.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      const range = quill.getSelection(true);
      quill.deleteText(range.index, range.length, "user");
      quill.insertText(range.index, b.textContent, "user");
      quill.setSelection(range.index + b.textContent.length, 0, "silent");
      chars.hidden = true;
    });
    api.toggleSpecialChars = () => { chars.hidden = !chars.hidden; };
    document.addEventListener("click", (e) => {
      if (!chars.contains(e.target) && !charButton.contains(e.target)) chars.hidden = true;
    });

    // ---- Images: uploaded to the experiment's files, then shown in the entry.
    async function uploadImage(file) {
      const url = textarea.dataset.imageUploadUrl;
      const csrf = textarea.form.querySelector("[name=csrfmiddlewaretoken]")?.value;
      if (!url || !csrf) { api.notice("Images cannot be added here."); return null; }
      const data = new FormData();
      data.append("image", file);
      api.notice(`Uploading ${file.name}…`);
      try {
        const response = await fetch(url, { method: "POST", body: data, headers: { "X-CSRFToken": csrf } });
        const json = await response.json();
        if (!response.ok) { api.notice(json.error || "Upload failed."); return null; }
        api.notice(`${json.name} added. It is also listed in the experiment's Files tab.`);
        return json;
      } catch (error) {
        api.notice("Upload failed (network error).");
        return null;
      }
    }
    api.uploadImage = uploadImage; // also used by the figure board (figure-board.js)
    api.insertImages = async (files, index) => {
      for (const file of files) {
        if (!file.type.startsWith("image/")) continue;
        const result = await uploadImage(file);
        if (!result) continue;
        quill.insertEmbed(index, "image", result.url, "user");
        quill.formatText(index, 1, { alt: result.name }, "silent");
        index += 1;
      }
      quill.setSelection(index, 0, "silent");
    };
    api.chooseImage = () => {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/png,image/jpeg,image/gif,image/webp";
      input.multiple = true;
      input.addEventListener("change", () => {
        const range = quill.getSelection(true);
        api.insertImages([...input.files], range.index);
      });
      input.click();
    };

    // ---- Keyboard shortcuts.
    quill.root.addEventListener("keydown", (e) => {
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "f") { e.preventDefault(); api.toggleFind(true); }
      if (mod && e.key.toLowerCase() === "h") { e.preventDefault(); api.toggleFind(true); f("replace").focus(); }
      if (e.key === "Escape" && cloned) { cloned = null; button("clone-format").classList.remove("ql-active"); }
    });
    textarea.form.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        textarea.form.requestSubmit(); // Ctrl+S saves the entry
      }
    });
  }

  // Images pasted or dropped into the editor also go through the upload
  // (Quill's default would put the whole picture inside the text).
  const uploader = {
    mimetypes: ["image/png", "image/jpeg", "image/gif", "image/webp"],
    handler(range, files) { this.quill.__eln.insertImages(files, range.index); },
  };

  return { TOOLBAR, handlersFor, setUp, uploader };
})();
