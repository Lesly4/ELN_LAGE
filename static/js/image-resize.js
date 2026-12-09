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
      '<span class="image-bar-sep"></span>' +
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
      const below = (width ?? box.width) < 470 || (height ?? box.height) < 60;
      overlay.classList.toggle("bar-below", below);
      // A tall picture can start above the visible area: keep the bar (and the
      // handle) on screen by sliding them along the picture while the page scrolls.
      const visibleTop = Math.max(0, 64 - box.top); // 64 px = height of the sticky top bar
      const visibleBottom = Math.max(0, box.bottom - window.innerHeight + 8);
      bar.style.top = below ? "" : `${Math.min(visibleTop, box.height - 40) + 6}px`;
      handle.style.bottom = `${Math.min(visibleBottom, box.height - 14) - 7}px`;
    }

    function refreshButtons() {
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
        const [leaf] = quill.getLeaf(index + 1);
        const img = leaf && leaf.domNode && leaf.domNode.tagName === "IMG" ? leaf.domNode : null;
        if (img) show(img);
        else hide();
      });
    }

    function applyFormat(formats) {
      if (!image) return;
      const index = indexOf(image);
      if (index < 0) return;
      quill.formatText(index, 1, formats, Quill.sources.USER);
      reselect(index);
    }

    quill.root.addEventListener("click", (event) => {
      if (event.target.tagName === "IMG") show(event.target);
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

    function showDropLine(index) {
      const bounds = index === null ? null : quill.getBounds(index, 0); // relative to quill.container
      if (!bounds) { dropLine.hidden = true; return; }
      dropLine.hidden = false;
      dropLine.style.left = `${bounds.left - 1}px`;
      dropLine.style.top = `${bounds.top}px`;
      dropLine.style.height = `${Math.max(bounds.height, 18)}px`;
    }

    function moveImage(img, to) {
      const from = indexOf(img);
      if (from < 0 || to === null || to === from || to === from + 1) return from;
      const attributes = ElnImage.formats(img);
      const embed = { image: img.getAttribute("src") };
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
        showDropLine(target);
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
      if (e.target.tagName === "IMG") e.preventDefault(); // we move images ourselves
    });
    quill.root.addEventListener("pointerdown", (e) => {
      if (e.target.tagName !== "IMG" || e.button !== 0) return;
      e.preventDefault(); // no blue text selection while dragging (the click still selects the image)
      startMove(e.target, e, e.target);
    });
    overlay.querySelector(".image-move-grip").addEventListener("pointerdown", (e) => {
      if (!image) return;
      e.preventDefault();
      startMove(image, e, e.currentTarget);
    });
  }

  return { setUp };
})();
