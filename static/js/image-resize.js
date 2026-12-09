// Resize, position and move images inside the entry editor.
//
// Click an image: a frame appears with a bar of tools and a corner handle.
//  - Size: 25 %, 50 %, 75 %, 100 %, Original, or drag the corner handle.
//  - Position: left, centre, right, or "wrap": the image sits on the left
//    or right and the text flows beside it.
//  - Move: drag the image itself (or the four-arrow button) and drop it
//    anywhere in the text. A blue line shows where it will land.
//
// How it is stored:
//  - size     -> the image's `width` attribute, as a percentage of the text
//                width (<img width="50%">), so it looks the same on every
//                screen and in the PDF;
//  - position -> one CSS class on the image: img-align-center,
//                img-align-right, img-wrap-left or img-wrap-right
//                (no class = left, the default);
//  - move     -> the image is removed from its old place and inserted at
//                the new one in a single change, so Ctrl+Z undoes it.
// Everything goes through Quill's API, so it is part of the document,
// of undo/redo, and of what is saved.
//
// Figure boards (figure-board.js) use the same frame: one click selects a
// board (move, resize, left/centre/right), a double-click edits its content.
// A board's size and alignment are stored in its JSON value (width, align).
window.ElnImageResize = (function () {
  "use strict";

  const PRESETS = [25, 50, 75, 100];
  const MIN_PERCENT = 5;
  const POSITIONS = [
    { value: "", icon: "bi-align-start", title: "Left" },
    { value: "img-align-center", icon: "bi-align-center", title: "Centre" },
    { value: "img-align-right", icon: "bi-align-end", title: "Right" },
    { value: "img-wrap-left", icon: "bi-layout-text-sidebar-reverse", title: "On the left, text flows on its right" },
    { value: "img-wrap-right", icon: "bi-layout-text-sidebar", title: "On the right, text flows on its left" },
  ];
  const POSITION_CLASSES = POSITIONS.map((p) => p.value).filter(Boolean);
  const BOARD_ALIGNS = [
    { value: "left", icon: "bi-align-start", title: "Left" },
    { value: "center", icon: "bi-align-center", title: "Centre" },
    { value: "right", icon: "bi-align-end", title: "Right" },
  ];
  const isBoard = (el) => !!(el && el.classList && el.classList.contains("figure-board"));
  // The thing a click/drag is about: a whole figure board, or a normal image of the text.
  function mediaOf(target) {
    const board = target.closest && target.closest(".figure-board");
    if (board) return board;
    return target.tagName === "IMG" ? target : null;
  }

  // Quill's Image format knows alt, width and height. We add "position",
  // stored as a class. Registered once, before any editor is created.
  const BaseImage = Quill.import("formats/image");
  class ElnImage extends BaseImage {
    static formats(node) {
      const formats = super.formats(node);
      const position = POSITION_CLASSES.find((c) => node.classList.contains(c));
      if (position) formats.position = position;
      return formats;
    }
    format(name, value) {
      if (name === "position") {
        this.domNode.classList.remove(...POSITION_CLASSES);
        if (POSITION_CLASSES.includes(value)) this.domNode.classList.add(value);
      } else {
        super.format(name, value);
      }
    }
  }
  Quill.register(ElnImage, true);
  const Delta = Quill.import("delta");

  function setUp(quill) {
    const container = quill.container; // positioned (relative) by Quill's CSS
    const overlay = document.createElement("div");
    overlay.className = "image-resize-frame";
    overlay.hidden = true;
    overlay.innerHTML =
      '<div class="image-resize-bar" role="toolbar" aria-label="Image size and position">' +
      PRESETS.map((p) => `<button type="button" class="btn btn-light" data-size="${p}">${p}%</button>`).join("") +
      '<button type="button" class="btn btn-light" data-size="" title="Natural size of the picture">Original</button>' +
      '<span class="image-resize-label"></span><span class="image-bar-sep"></span>' +
      POSITIONS.map((p) => `<button type="button" class="btn btn-light" data-position="${p.value}" title="${p.title}"><i class="bi ${p.icon}"></i></button>`).join("") +
      BOARD_ALIGNS.map((p) => `<button type="button" class="btn btn-light" data-board-align="${p.value}" title="${p.title}"><i class="bi ${p.icon}"></i></button>`).join("") +
      '<span class="image-bar-sep"></span>' +
      '<button type="button" class="btn btn-light" data-edit-board title="Edit the figure (or double-click it)"><i class="bi bi-pencil"></i> Edit</button>' +
      '<button type="button" class="btn btn-light image-move-grip" title="Drag to move the image (you can also drag the image itself)"><i class="bi bi-arrows-move"></i></button>' +
      "</div>" +
      '<span class="image-resize-handle" title="Drag to resize"></span>';
    container.appendChild(overlay); // outside quill.root, so it is never saved in the entry
    const dropLine = document.createElement("div");
    dropLine.className = "image-drop-line";
    dropLine.hidden = true;
    container.appendChild(dropLine);

    const label = overlay.querySelector(".image-resize-label");
    const bar = overlay.querySelector(".image-resize-bar");
    const handle = overlay.querySelector(".image-resize-handle");
    let image = null;

    // Width available for content: the editor width without its padding.
    function textWidth() {
      const style = getComputedStyle(quill.root);
      return quill.root.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    }

    function place(width, height) {
      const box = image.getBoundingClientRect();
      const outer = container.getBoundingClientRect();
      overlay.style.left = `${box.left - outer.left}px`;
      overlay.style.top = `${box.top - outer.top}px`;
      overlay.style.width = `${width ?? box.width}px`;
      overlay.style.height = `${height ?? box.height}px`;
      // The tool bar sits inside the picture, or under it when the picture is small,
      // so it never hides the text above.
      // Boards always get the bar underneath, so it never hides their labels.
      const below = isBoard(image) || (width ?? box.width) < 470 || (height ?? box.height) < 60;
      overlay.classList.toggle("bar-below", below);
      // A tall picture can start above the visible area: keep the bar (and the
      // handle) on screen by sliding them along the picture while the page scrolls.
      const visibleTop = Math.max(0, 64 - box.top); // 64 px = height of the sticky top bar
      const visibleBottom = Math.max(0, box.bottom - window.innerHeight + 8);
      bar.style.top = below ? "" : `${Math.min(visibleTop, box.height - 40) + 6}px`;
      handle.style.bottom = `${Math.min(visibleBottom, box.height - 14) - 7}px`;
    }

    function refreshButtons() {
      const board = isBoard(image);
      overlay.querySelectorAll("[data-position]").forEach((b) => { b.hidden = board; });
      overlay.querySelectorAll("[data-board-align]").forEach((b) => { b.hidden = !board; });
      overlay.querySelector('[data-size=""]').hidden = board; // a board has no "natural" size
      overlay.querySelector("[data-edit-board]").hidden = !board;
      if (board) {
        const value = ElnFigureBoard.valueOf(image);
        label.textContent = `${Math.round(value.width * 100)}%`;
        overlay.querySelectorAll("[data-board-align]").forEach((b) => b.classList.toggle("active", b.dataset.boardAlign === value.align));
        return;
      }
      label.textContent = image.getAttribute("width") || "Original";
      const position = POSITION_CLASSES.find((c) => image.classList.contains(c)) || "";
      overlay.querySelectorAll("[data-position]").forEach((b) => {
        b.classList.toggle("active", b.dataset.position === position);
      });
    }

    function show(img) {
      image = img;
      overlay.hidden = false;
      refreshButtons();
      place();
    }

    function hide() {
      image = null;
      overlay.hidden = true;
    }

    function indexOf(img) {
      const blot = Quill.find(img);
      return blot ? quill.getIndex(blot) : -1;
    }

    // After a change Quill may re-create the <img>: find it again and re-show the frame.
    function reselect(index) {
      requestAnimationFrame(() => {
        const found = [index + 1, index].map((i) => quill.getLeaf(i)[0])
          .map((leaf) => leaf && leaf.domNode)
          .find((node) => node && (node.tagName === "IMG" || isBoard(node)));
        if (found) show(found);
        else hide();
      });
    }

    function applyFormat(formats) {
      if (!image) return;
      const index = indexOf(image);
      if (index < 0) return;
      if (isBoard(image)) {
        // A board keeps its size/alignment inside its value: replace it by an updated copy.
        const value = ElnFigureBoard.valueOf(image);
        if ("width" in formats) value.width = formats.width ? parseFloat(formats.width) / 100 : 1;
        if ("align" in formats) value.align = formats.align;
        quill.updateContents(new Delta().retain(index).delete(1).insert({ figureboard: value }), Quill.sources.USER);
      } else {
        quill.formatText(index, 1, formats, Quill.sources.USER);
      }
      reselect(index);
    }

    quill.root.addEventListener("click", (event) => {
      const media = mediaOf(event.target);
      if (media && isBoard(media) && event.detail >= 2) { // double-click on a board: edit its content
        hide();
        quill.__eln.editFigureBoard(media);
      } else if (media) show(media);
      else hide();
    });
    // Images load after the text: re-measure when one finishes loading.
    quill.root.addEventListener("load", (event) => {
      if (event.target === image) place();
    }, true);
    // Any scroll (page, pop-up window, editor) moves the picture: follow it.
    window.addEventListener("scroll", () => image && !overlay.classList.contains("dragging") && place(), true);
    window.addEventListener("resize", () => image && place());
    quill.on("text-change", () => {
      if (image && !quill.root.contains(image)) hide();
      else if (image) place();
    });
    document.addEventListener("pointerdown", (event) => {
      if (image && !container.contains(event.target)) hide();
    });
    quill.root.addEventListener("keydown", () => hide());

    overlay.querySelectorAll("button").forEach((button) => {
      button.addEventListener("mousedown", (e) => e.preventDefault()); // keep the editor focused
    });
    overlay.querySelectorAll("[data-size]").forEach((button) => {
      button.addEventListener("click", () => applyFormat({ width: button.dataset.size ? `${button.dataset.size}%` : false, height: false }));
    });
    overlay.querySelectorAll("[data-position]").forEach((button) => {
      button.addEventListener("click", () => applyFormat({ position: button.dataset.position || false }));
    });
    overlay.querySelectorAll("[data-board-align]").forEach((button) => {
      button.addEventListener("click", () => applyFormat({ align: button.dataset.boardAlign }));
    });
    overlay.querySelector("[data-edit-board]").addEventListener("click", () => {
      if (image && isBoard(image)) { const board = image; hide(); quill.__eln.editFigureBoard(board); }
    });

    // ---- Resize: drag the corner handle. While dragging only the frame moves
    // (a preview); the image takes the new width when the button is released.
    handle.addEventListener("pointerdown", (event) => {
      if (!image) return;
      event.preventDefault();
      handle.setPointerCapture(event.pointerId);
      const startX = event.clientX;
      const box = image.getBoundingClientRect();
      const ratio = box.height / box.width;
      const available = textWidth();
      let percent = Math.round((box.width / available) * 100);

      function move(e) {
        const width = Math.min(available, Math.max(available * MIN_PERCENT / 100, box.width + e.clientX - startX));
        percent = Math.round((width / available) * 100);
        label.textContent = `${percent}%`;
        place(width, width * ratio);
        overlay.classList.add("dragging");
      }
      function up() {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", up);
        overlay.classList.remove("dragging");
        applyFormat({ width: `${percent}%`, height: false });
      }
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });

    // ---- Move: drag the image (or the four-arrow button) to a new place in the text.

    // Position in the document (Quill index) under the mouse pointer.
    function indexAtPoint(x, y) {
      let node, offset;
      if (document.caretPositionFromPoint) {
        const pos = document.caretPositionFromPoint(x, y);
        if (!pos) return null;
        node = pos.offsetNode; offset = pos.offset;
      } else if (document.caretRangeFromPoint) {
        const range = document.caretRangeFromPoint(x, y);
        if (!range) return null;
        node = range.startContainer; offset = range.startOffset;
      } else {
        return null;
      }
      if (!quill.root.contains(node)) return null;
      if (node.nodeType === Node.TEXT_NODE) {
        const blot = Quill.find(node, true);
        return blot ? quill.getIndex(blot) + offset : null;
      }
      const child = node.childNodes[offset];
      if (child) {
        const blot = Quill.find(child, true);
        if (blot && blot !== quill.scroll) return quill.getIndex(blot);
      }
      const blot = Quill.find(node, true);
      return blot && blot !== quill.scroll ? quill.getIndex(blot) + blot.length() - 1 : quill.getLength() - 1;
    }

    // Where the dragged item will land: a vertical bar in the text, or a
    // horizontal bar between paragraphs for a board.
    function showDropLine(index, between) {
      const bounds = index === null ? null : quill.getBounds(Math.min(index, quill.getLength() - 1), 0); // relative to quill.container
      if (!bounds) { dropLine.hidden = true; return; }
      dropLine.hidden = false;
      if (between) {
        const atEnd = index >= quill.getLength() - 1;
        Object.assign(dropLine.style, { left: `${quill.root.offsetLeft + 12}px`, width: `${quill.root.clientWidth - 24}px`,
          top: `${(atEnd ? bounds.bottom + 4 : bounds.top - 3)}px`, height: "3px" });
      } else {
        Object.assign(dropLine.style, { left: `${bounds.left - 1}px`, width: "3px", top: `${bounds.top}px`,
          height: `${Math.max(bounds.height, 18)}px` });
      }
    }

    // A board is a block (like a paragraph): it goes between paragraphs, never
    // inside one (that would split the paragraph and leave an empty line).
    function snapToParagraph(index) {
      if (index === null) return null;
      const [line] = quill.getLine(Math.min(index, quill.getLength() - 1));
      if (!line) return index;
      const start = quill.getIndex(line), length = line.length();
      return index - start <= (length - 1) / 2 ? start : start + length;
    }

    function moveImage(img, to) {
      const from = indexOf(img);
      if (from < 0 || to === null || to === from || to === from + 1) return from;
      const attributes = isBoard(img) ? {} : ElnImage.formats(img);
      const embed = isBoard(img) ? { figureboard: ElnFigureBoard.valueOf(img) } : { image: img.getAttribute("src") };
      const delta = to > from
        ? new Delta().retain(from).delete(1).retain(to - from - 1).insert(embed, attributes)
        : new Delta().retain(to).insert(embed, attributes).retain(from - to).delete(1);
      quill.updateContents(delta, Quill.sources.USER); // one change: Ctrl+Z puts it back
      return to > from ? to - 1 : to;
    }

    function startMove(img, startEvent, source) {
      let dragging = false;
      let target = null;
      const startX = startEvent.clientX, startY = startEvent.clientY;
      source.setPointerCapture(startEvent.pointerId);

      function move(e) {
        if (!dragging && Math.hypot(e.clientX - startX, e.clientY - startY) < 6) return; // a click, not a drag
        dragging = true;
        container.classList.add("image-moving");
        target = indexAtPoint(e.clientX, e.clientY);
        if (isBoard(img)) target = snapToParagraph(target);
        showDropLine(target, isBoard(img));
      }
      function up() {
        source.removeEventListener("pointermove", move);
        source.removeEventListener("pointerup", up);
        container.classList.remove("image-moving");
        dropLine.hidden = true;
        quill.focus({ preventScroll: true }); // so Ctrl+Z / Ctrl+Y reach the editor
        if (dragging) reselect(moveImage(img, target));
      }
      source.addEventListener("pointermove", move);
      source.addEventListener("pointerup", up);
    }

    quill.root.addEventListener("dragstart", (e) => {
      if (mediaOf(e.target)) e.preventDefault(); // we move images and boards ourselves
    });
    quill.root.addEventListener("pointerdown", (e) => {
      const media = mediaOf(e.target);
      if (!media || e.button !== 0) return;
      e.preventDefault(); // no blue text selection while dragging (the click still selects the image)
      startMove(media, e, media);
    });
    overlay.querySelector(".image-move-grip").addEventListener("pointerdown", (e) => {
      if (!image) return;
      e.preventDefault();
      startMove(image, e, e.currentTarget);
    });
  }

  return { setUp };
})();
