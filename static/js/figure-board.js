// Figure boards: a free-placement area inside an entry, like a small slide.
//
// In the editor, the toolbar button "Insert figure board" (easel icon) opens
// the board editor. There you can add images (upload, or pick one of the
// experiment's images), text labels and arrows, then drag, resize and stack
// them anywhere. Click a board in the entry to edit it again.
//
// Positions are stored as fractions of the board's width/height in a JSON
// object, kept in the board's data-board attribute. The server checks that
// JSON and draws the board again (experiments/figureboard.py), with exactly
// the same HTML as draw() below. Keep both in sync.
//
// Must be loaded BEFORE richtext.js (it registers the "figureboard" format).
window.ElnFigureBoard = (function () {
  "use strict";

  const RATIOS = { "16:9": [16, 9], "4:3": [4, 3], "1:1": [1, 1], "3:4": [3, 4] };
  const COLORS = ["#000000", "#ffffff", "#d62828", "#1f6feb", "#2a9d55", "#f4a100"];
  const IMAGE_SRC = /^\/\d+\/files\/\d+\/\?inline=1$/;
  const Delta = Quill.import("delta");

  // ---------------------------------------------------------------- data
  const clamp = (v, lo, hi, d) => (Number.isFinite(+v) ? Math.min(hi, Math.max(lo, +v)) : d);
  const r4 = (v) => Math.round(v * 10000) / 10000;

  function clean(board) {
    board = board && typeof board === "object" ? board : {};
    const ratio = RATIOS[board.ratio] ? board.ratio : "16:9";
    const items = [];
    for (const it of board.items || []) {
      if (!it) continue;
      if (it.t === "img" && IMAGE_SRC.test(it.src || "")) {
        items.push({ t: "img", src: it.src, x: r4(clamp(it.x, -0.5, 1, 0)), y: r4(clamp(it.y, -0.5, 1, 0)),
                     w: r4(clamp(it.w, 0.02, 1.5, 0.3)), h: r4(clamp(it.h, 0.02, 1.5, 0.3)) });
      } else if (it.t === "text" && String(it.text || "").trim()) {
        items.push({ t: "text", text: String(it.text).slice(0, 500), x: r4(clamp(it.x, -0.5, 1, 0)),
                     y: r4(clamp(it.y, -0.5, 1, 0)), w: r4(clamp(it.w, 0.03, 1.5, 0.3)),
                     size: r4(clamp(it.size, 1, 12, 3)), color: COLORS.includes(it.color) ? it.color : COLORS[0],
                     bg: !!it.bg });
      } else if (it.t === "arrow") {
        items.push({ t: "arrow", x1: r4(clamp(it.x1, 0, 1, 0.4)), y1: r4(clamp(it.y1, 0, 1, 0.5)),
                     x2: r4(clamp(it.x2, 0, 1, 0.6)), y2: r4(clamp(it.y2, 0, 1, 0.5)),
                     width: r4(clamp(it.width, 0.1, 2, 0.4)), color: COLORS.includes(it.color) ? it.color : COLORS[2] });
      }
    }
    // Size and place of the whole board in the entry (set with the frame of image-resize.js).
    const width = r4(clamp(board.width, 0.1, 1, 1));
    const align = ["left", "center", "right"].includes(board.align) ? board.align : "left";
    return { v: 1, ratio, width, align, items: items.slice(0, 60) };
  }

  // ---------------------------------------------------------------- drawing
  const pct = (v) => `${Math.round(v * 10000) / 100}%`;

  function arrowHead(x1, y1, x2, y2, stroke) {
    const length = Math.hypot(x2 - x1, y2 - y1) || 1;
    const ux = (x2 - x1) / length, uy = (y2 - y1) / length;
    const size = Math.max(14, stroke * 3.5), half = size * 0.55;
    const bx = x2 - ux * size, by = y2 - uy * size;
    return { x: bx + ux, y: by + uy, points: [[x2, y2], [bx - uy * half, by + ux * half], [bx + uy * half, by - ux * half]] };
  }

  function arrowSvg(it, ratio, editing) {
    const [w, h] = RATIOS[ratio];
    const height = (1000 * h) / w;
    const x1 = it.x1 * 1000, y1 = it.y1 * height, x2 = it.x2 * 1000, y2 = it.y2 * height;
    const stroke = it.width * 10;
    const head = arrowHead(x1, y1, x2, y2, stroke);
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "fb-item fb-arrow");
    svg.setAttribute("viewBox", `0 0 1000 ${+height.toFixed(4)}`);
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    if (editing) { // a wide invisible line, easier to grab
      const hit = document.createElementNS(ns, "line");
      Object.entries({ x1, y1, x2, y2, stroke: "transparent", "stroke-width": Math.max(24, stroke * 3), class: "fb-hit" })
        .forEach(([k, v]) => hit.setAttribute(k, v));
      svg.appendChild(hit);
    }
    const line = document.createElementNS(ns, "line");
    Object.entries({ x1: x1.toFixed(1), y1: y1.toFixed(1), x2: head.x.toFixed(1), y2: head.y.toFixed(1),
                     stroke: it.color, "stroke-width": stroke, "stroke-linecap": "round" })
      .forEach(([k, v]) => line.setAttribute(k, v));
    const polygon = document.createElementNS(ns, "polygon");
    polygon.setAttribute("points", head.points.map(([px, py]) => `${px.toFixed(1)},${py.toFixed(1)}`).join(" "));
    polygon.setAttribute("fill", it.color);
    svg.append(line, polygon);
    return svg;
  }

  // Draw a board into an element (the entry block, or the editor's canvas).
  function draw(node, board, editing = false) {
    const [w, h] = RATIOS[board.ratio];
    node.classList.add("figure-board");
    node.setAttribute("contenteditable", "false");
    node.setAttribute("data-board", JSON.stringify(board));
    node.style.aspectRatio = `${w} / ${h}`;
    if (!editing) { // same rule as _board_box() in figureboard.py
      node.style.width = board.width < 1 ? pct(board.width) : "";
      node.style.marginLeft = board.align === "left" ? "" : "auto";
      node.style.marginRight = board.align === "center" ? "auto" : "";
    }
    node.replaceChildren();
    board.items.forEach((it, index) => {
      let el;
      if (it.t === "img") {
        el = document.createElement("img");
        el.className = "fb-item fb-img";
        el.src = it.src;
        el.alt = "";
        el.draggable = false;
        Object.assign(el.style, { left: pct(it.x), top: pct(it.y), width: pct(it.w), height: pct(it.h) });
      } else if (it.t === "text") {
        el = document.createElement("div");
        el.className = `fb-item fb-text${it.bg ? " fb-text-bg" : ""}`;
        it.text.split("\n").forEach((line, i) => {
          if (i) el.appendChild(document.createElement("br"));
          el.appendChild(document.createTextNode(line));
        });
        Object.assign(el.style, { left: pct(it.x), top: pct(it.y), width: pct(it.w), fontSize: `${it.size}cqw`, color: it.color });
      } else {
        el = arrowSvg(it, board.ratio, editing);
      }
      if (editing) el.dataset.index = index;
      node.appendChild(el);
    });
  }

  // ---------------------------------------------------------------- Quill format
  const BlockEmbed = Quill.import("blots/block/embed");
  class FigureBoardBlot extends BlockEmbed {
    static create(value) {
      const node = super.create(value);
      draw(node, clean(value));
      return node;
    }
    static value(node) {
      try { return clean(JSON.parse(node.getAttribute("data-board"))); } catch (e) { return clean({}); }
    }
  }
  FigureBoardBlot.blotName = "figureboard";
  FigureBoardBlot.tagName = "DIV";
  FigureBoardBlot.className = "figure-board";
  Quill.register(FigureBoardBlot, true);

  // ---------------------------------------------------------------- the board editor
  const EDITOR_HTML = `
    <div class="fb-dialog" role="dialog" aria-modal="true" aria-label="Figure board">
      <div class="fb-toolbar">
        <strong class="me-2"><i class="bi bi-easel"></i> Figure board</strong>
        <div class="btn-group btn-group-sm">
          <button type="button" class="btn btn-outline-secondary" data-act="image"><i class="bi bi-image"></i> Image</button>
          <button type="button" class="btn btn-outline-secondary" data-act="text"><i class="bi bi-fonts"></i> Text</button>
          <button type="button" class="btn btn-outline-secondary" data-act="arrow"><i class="bi bi-arrow-up-right"></i> Arrow</button>
        </div>
        <select class="form-select form-select-sm w-auto" data-act="ratio" title="Shape of the board">
          ${Object.keys(RATIOS).map((r) => `<option value="${r}">${r}</option>`).join("")}
        </select>
        <div class="fb-props"></div>
        <div class="ms-auto d-flex gap-1">
          <button type="button" class="btn btn-sm btn-outline-secondary" data-act="undo" title="Undo (Ctrl+Z)"><i class="bi bi-arrow-counterclockwise"></i></button>
          <button type="button" class="btn btn-sm btn-outline-danger" data-act="remove-board" title="Remove the whole board from the entry"><i class="bi bi-trash"></i></button>
          <button type="button" class="btn btn-sm btn-outline-secondary" data-act="cancel">Cancel</button>
          <button type="button" class="btn btn-sm btn-primary" data-act="done"><i class="bi bi-check-lg"></i> Done</button>
        </div>
      </div>
      <div class="fb-picker" hidden>
        <div class="small text-muted mb-2">Click an image of this experiment, or
          <button type="button" class="btn btn-sm btn-outline-primary" data-act="upload"><i class="bi bi-upload"></i> upload a new one</button></div>
        <div class="fb-picker-list"></div>
      </div>
      <div class="fb-stage"><div class="fb-canvas"></div></div>
      <div class="fb-help small text-muted">Drag to move · corner handle to resize (Shift: free shape for images) ·
        double-click a text to edit it · Delete key removes the selection</div>
    </div>`;

  function openEditor(quill, textarea, existing) {
    if (document.querySelector(".fb-overlay")) return; // already open
    const api = quill.__eln;
    const host = quill.container.closest(".modal") || document.body; // stay inside a Bootstrap modal (focus trap)
    const overlay = document.createElement("div");
    overlay.className = "fb-overlay";
    overlay.innerHTML = EDITOR_HTML;
    host.appendChild(overlay);
    const $ = (sel) => overlay.querySelector(sel);
    const canvas = $(".fb-canvas");
    const props = $(".fb-props");
    const picker = $(".fb-picker");

    let board = clean(existing ? FigureBoardBlot.value(existing) : { ratio: "16:9", items: [] });
    let selected = null; // index of the selected item
    let editingText = false;
    const history = [];
    const snapshot = () => { history.push(JSON.stringify(board)); if (history.length > 100) history.shift(); };
    $('[data-act="ratio"]').value = board.ratio;
    $('[data-act="remove-board"]').hidden = !existing;

    const boardRect = () => canvas.getBoundingClientRect();

    function render() {
      draw(canvas, board, true);
      canvas.classList.add("fb-editing");
      const [rw, rh] = RATIOS[board.ratio];
      canvas.style.setProperty("--fb-r", rw / rh); // keeps the whole board visible on screen
      if (selected !== null && board.items[selected]) addSelection(board.items[selected]);
      else selected = null;
      renderProps();
    }

    function addSelection(it) {
      const box = document.createElement("div");
      box.className = "fb-selection";
      if (it.t === "arrow") {
        ["1", "2"].forEach((n) => {
          const handle = document.createElement("span");
          handle.className = "fb-handle fb-handle-point";
          handle.dataset.handle = `p${n}`;
          Object.assign(handle.style, { left: pct(it[`x${n}`]), top: pct(it[`y${n}`]) });
          canvas.appendChild(handle);
        });
        return;
      }
      const el = canvas.querySelector(`[data-index="${selected}"]`);
      const rect = boardRect();
      const height = it.t === "img" ? it.h : (el ? el.offsetHeight / rect.height : 0.1);
      Object.assign(box.style, { left: pct(it.x), top: pct(it.y), width: pct(it.w), height: pct(height) });
      const handle = document.createElement("span");
      handle.className = `fb-handle ${it.t === "img" ? "fb-handle-se" : "fb-handle-e"}`;
      handle.dataset.handle = it.t === "img" ? "se" : "e";
      box.appendChild(handle);
      canvas.appendChild(box);
    }

    function colorButtons(current, act) {
      return COLORS.map((c) => `<button type="button" class="fb-swatch${c === current ? " active" : ""}" data-act="${act}" data-color="${c}" style="background:${c}" title="${c}"></button>`).join("");
    }

    function renderProps() {
      const it = selected === null ? null : board.items[selected];
      if (!it) { props.innerHTML = ""; return; }
      let html = "";
      if (it.t === "text") {
        html += `<button type="button" class="btn btn-sm btn-light" data-act="smaller" title="Smaller text">A−</button>
                 <button type="button" class="btn btn-sm btn-light" data-act="bigger" title="Bigger text">A+</button>
                 ${colorButtons(it.color, "color")}
                 <button type="button" class="btn btn-sm btn-light${it.bg ? " active" : ""}" data-act="bg" title="White background behind the text"><i class="bi bi-square-fill"></i></button>`;
      } else if (it.t === "arrow") {
        html += `<button type="button" class="btn btn-sm btn-light" data-act="thinner" title="Thinner">−</button>
                 <button type="button" class="btn btn-sm btn-light" data-act="thicker" title="Thicker">+</button>
                 ${colorButtons(it.color, "color")}`;
      }
      html += `<span class="fb-sep"></span>
        <button type="button" class="btn btn-sm btn-light" data-act="forward" title="Bring forward"><i class="bi bi-front"></i></button>
        <button type="button" class="btn btn-sm btn-light" data-act="backward" title="Send backward"><i class="bi bi-back"></i></button>
        <button type="button" class="btn btn-sm btn-light" data-act="duplicate" title="Duplicate"><i class="bi bi-copy"></i></button>
        <button type="button" class="btn btn-sm btn-light text-danger" data-act="delete" title="Delete (Delete key)"><i class="bi bi-trash"></i></button>`;
      props.innerHTML = html;
    }

    function addItem(item) {
      snapshot();
      board.items.push(item);
      selected = board.items.length - 1;
      render();
    }

    function addImage(src) {
      const probe = new Image();
      probe.onload = () => {
        const [rw, rh] = RATIOS[board.ratio];
        const w = 0.4;
        const h = Math.min(0.9, w * (probe.naturalHeight / probe.naturalWidth) * (rw / rh));
        const wFit = h < 0.9 ? w : 0.9 * (probe.naturalWidth / probe.naturalHeight) * (rh / rw);
        addItem({ t: "img", src, x: r4((1 - wFit) / 2), y: r4((1 - h) / 2), w: r4(wFit), h: r4(h) });
      };
      probe.src = src;
      picker.hidden = true;
    }

    async function showPicker() {
      picker.hidden = !picker.hidden;
      if (picker.hidden) return;
      const list = $(".fb-picker-list");
      list.textContent = "Loading…";
      try {
        const response = await fetch(textarea.dataset.imageListUrl, { headers: { Accept: "application/json" } });
        const images = (await response.json()).images || [];
        list.replaceChildren();
        if (!images.length) list.textContent = "No images in this experiment yet.";
        images.forEach((image) => {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "fb-thumb";
          b.title = image.name;
          b.innerHTML = `<img src="${image.url}" alt=""><span></span>`;
          b.querySelector("span").textContent = image.name;
          b.addEventListener("click", () => addImage(image.url));
          list.appendChild(b);
        });
      } catch (e) {
        list.textContent = "The list of images could not be loaded.";
      }
    }

    function uploadNew() {
      const input = document.createElement("input");
      input.type = "file";
      input.accept = "image/png,image/jpeg,image/gif,image/webp";
      input.addEventListener("change", async () => {
        if (!input.files[0]) return;
        const result = await api.uploadImage(input.files[0]);
        if (result) addImage(result.url);
      });
      input.click();
    }

    function startTextEdit(index) {
      const el = canvas.querySelector(`[data-index="${index}"]`);
      if (!el) return;
      editingText = true;
      el.contentEditable = "true";
      el.classList.add("fb-text-editing");
      el.focus();
      document.getSelection().selectAllChildren(el);
      el.addEventListener("blur", () => {
        editingText = false;
        const text = el.innerText.replace(/\n$/, "");
        snapshot();
        if (text.trim()) board.items[index].text = text.slice(0, 500);
        else { board.items.splice(index, 1); selected = null; }
        render();
      }, { once: true });
    }

    function close() {
      overlay.remove();
      quill.focus({ preventScroll: true }); // Ctrl+Z in the entry can undo the board change
      document.removeEventListener("keydown", onKey, true);
    }

    function finish() {
      if (editingText) document.activeElement.blur();
      const value = clean(board);
      if (existing) {
        const blot = Quill.find(existing);
        const index = blot ? quill.getIndex(blot) : -1;
        if (index >= 0) {
          const delta = new Delta().retain(index).delete(1);
          quill.updateContents(value.items.length ? delta.insert({ figureboard: value }) : delta, Quill.sources.USER);
        }
      } else if (value.items.length) {
        const range = quill.getSelection(true) || { index: quill.getLength() - 1 };
        quill.insertEmbed(range.index, "figureboard", value, Quill.sources.USER);
        quill.setSelection(range.index + 1, 0, Quill.sources.SILENT);
      }
      close();
    }

    // ---- toolbar and properties
    overlay.addEventListener("click", (e) => {
      const button = e.target.closest("[data-act]");
      if (!button || button.tagName === "SELECT") return;
      const it = selected === null ? null : board.items[selected];
      const act = button.dataset.act;
      const change = (fn) => { snapshot(); fn(); render(); };
      if (act === "image") showPicker();
      else if (act === "upload") uploadNew();
      else if (act === "text") {
        addItem({ t: "text", text: "Label", x: 0.4, y: 0.45, w: 0.2, size: 3, color: COLORS[0], bg: true }); // white background: readable on dark images
        startTextEdit(selected);
      } else if (act === "arrow") addItem({ t: "arrow", x1: 0.4, y1: 0.5, x2: 0.6, y2: 0.5, width: 0.4, color: COLORS[2] });
      else if (act === "undo") { if (history.length) { board = JSON.parse(history.pop()); selected = null; $('[data-act="ratio"]').value = board.ratio; render(); } }
      else if (act === "cancel") close();
      else if (act === "done") finish();
      else if (act === "remove-board") { board.items = []; finish(); }
      else if (!it) return;
      else if (act === "delete") change(() => { board.items.splice(selected, 1); selected = null; });
      else if (act === "duplicate") change(() => {
        const copy = JSON.parse(JSON.stringify(it));
        if (copy.t === "arrow") { copy.x1 += 0.03; copy.x2 += 0.03; copy.y1 += 0.03; copy.y2 += 0.03; }
        else { copy.x += 0.03; copy.y += 0.03; }
        board = clean({ ...board, items: [...board.items, copy] });
        selected = board.items.length - 1;
      });
      else if (act === "forward" && selected < board.items.length - 1) change(() => {
        [board.items[selected], board.items[selected + 1]] = [board.items[selected + 1], board.items[selected]];
        selected += 1;
      });
      else if (act === "backward" && selected > 0) change(() => {
        [board.items[selected], board.items[selected - 1]] = [board.items[selected - 1], board.items[selected]];
        selected -= 1;
      });
      else if (act === "color") change(() => { it.color = button.dataset.color; });
      else if (act === "bg") change(() => { it.bg = !it.bg; });
      else if (act === "bigger") change(() => { it.size = Math.min(12, it.size + 0.5); });
      else if (act === "smaller") change(() => { it.size = Math.max(1, it.size - 0.5); });
      else if (act === "thicker") change(() => { it.width = Math.min(2, r4(it.width + 0.2)); });
      else if (act === "thinner") change(() => { it.width = Math.max(0.1, r4(it.width - 0.2)); });
    });
    $('[data-act="ratio"]').addEventListener("change", (e) => { snapshot(); board.ratio = e.target.value; render(); });

    // ---- dragging inside the canvas
    canvas.addEventListener("dblclick", (e) => {
      const el = e.target.closest(".fb-text[data-index]");
      if (el) startTextEdit(+el.dataset.index);
    });
    canvas.addEventListener("pointerdown", (e) => {
      if (editingText) return;
      const rect = boardRect();
      const handleEl = e.target.closest("[data-handle]");
      const itemEl = e.target.closest("[data-index]");
      if (!handleEl && !itemEl) { selected = null; render(); return; }
      if (itemEl && !handleEl) { selected = +itemEl.dataset.index; render(); }
      const it = board.items[selected];
      if (!it) return;
      e.preventDefault();
      const start = JSON.parse(JSON.stringify(it));
      const sx = e.clientX, sy = e.clientY;
      const handle = handleEl ? handleEl.dataset.handle : null;
      let moved = false;
      canvas.setPointerCapture(e.pointerId);
      const move = (ev) => {
        const dx = (ev.clientX - sx) / rect.width, dy = (ev.clientY - sy) / rect.height;
        if (!moved && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 3) return;
        if (!moved) { snapshot(); moved = true; }
        if (handle === "p1" || handle === "p2") {
          const n = handle[1];
          it[`x${n}`] = r4(clamp(start[`x${n}`] + dx, 0, 1, 0));
          it[`y${n}`] = r4(clamp(start[`y${n}`] + dy, 0, 1, 0));
        } else if (handle === "se") { // images keep their shape unless Shift is held
          it.w = r4(clamp(start.w + dx, 0.02, 1.5, start.w));
          it.h = ev.shiftKey ? r4(clamp(start.h + dy, 0.02, 1.5, start.h)) : r4(start.h * (it.w / start.w));
        } else if (handle === "e") {
          it.w = r4(clamp(start.w + dx, 0.03, 1.5, start.w));
        } else if (it.t === "arrow") {
          const ddx = Math.max(-Math.min(start.x1, start.x2), Math.min(dx, 1 - Math.max(start.x1, start.x2)));
          const ddy = Math.max(-Math.min(start.y1, start.y2), Math.min(dy, 1 - Math.max(start.y1, start.y2)));
          Object.assign(it, { x1: r4(start.x1 + ddx), x2: r4(start.x2 + ddx), y1: r4(start.y1 + ddy), y2: r4(start.y2 + ddy) });
        } else {
          it.x = r4(clamp(start.x + dx, -0.5, 1, 0));
          it.y = r4(clamp(start.y + dy, -0.5, 1, 0));
        }
        render();
      };
      const up = () => {
        canvas.removeEventListener("pointermove", move);
        canvas.removeEventListener("pointerup", up);
      };
      canvas.addEventListener("pointermove", move);
      canvas.addEventListener("pointerup", up);
    });

    function onKey(e) {
      if (editingText) { if (e.key === "Escape") document.activeElement.blur(); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); e.stopPropagation(); $('[data-act="undo"]').click(); return; }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
      if ((e.key === "Delete" || e.key === "Backspace") && selected !== null && e.target.tagName !== "SELECT") {
        e.preventDefault(); e.stopPropagation();
        snapshot(); board.items.splice(selected, 1); selected = null; render();
      }
    }
    document.addEventListener("keydown", onKey, true);
    render();
    if (!existing) showPicker(); // a new board usually starts with an image
  }

  // ---------------------------------------------------------------- set-up per editor
  function setUp(quill, textarea) {
    // One click selects the board (move/resize frame of image-resize.js); a
    // double-click, or the frame's "Edit" button, opens this editor.
    quill.__eln.openFigureBoard = () => openEditor(quill, textarea, null);
    quill.__eln.editFigureBoard = (board) => openEditor(quill, textarea, board);
  }

  const valueOf = (node) => FigureBoardBlot.value(node);
  return { setUp, clean, draw, valueOf, RATIOS, COLORS };
})();
