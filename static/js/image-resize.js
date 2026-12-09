// Resize images inside the entry editor.
//
// Click an image: a frame appears with a handle in the bottom-right corner and
// a small bar of preset sizes (25 %, 50 %, 75 %, 100 %, Original).
// Drag the handle to choose any size; the image takes it when you let go.
//
// The size is stored as a percentage of the text width in the image's
// `width` attribute, e.g. <img width="50%">. A percentage (not pixels) keeps
// the same proportion on a laptop, a large screen and in the PDF export.
// Quill's own Image format already knows the `width` attribute, so we change
// it with quill.formatText(): the change can be undone (Ctrl+Z) like any edit.
window.ElnImageResize = (function () {
  "use strict";

  const PRESETS = [25, 50, 75, 100];
  const MIN_PERCENT = 5;

  function setUp(quill) {
    const container = quill.container; // positioned (relative) by Quill's CSS
    const overlay = document.createElement("div");
    overlay.className = "image-resize-frame";
    overlay.hidden = true;
    overlay.innerHTML =
      '<div class="image-resize-bar" role="toolbar" aria-label="Image size">' +
      PRESETS.map((p) => `<button type="button" class="btn btn-light" data-size="${p}">${p}%</button>`).join("") +
      '<button type="button" class="btn btn-light" data-size="" title="Natural size of the picture">Original</button>' +
      '<span class="image-resize-label"></span></div>' +
      '<span class="image-resize-handle" title="Drag to resize"></span>';
    container.appendChild(overlay); // outside quill.root, so it is never saved in the entry
    const label = overlay.querySelector(".image-resize-label");
    const bar = overlay.querySelector(".image-resize-bar");
    const handle = overlay.querySelector(".image-resize-handle");
    let image = null;

    // Width available for content: the editor width without its padding.
    function textWidth() {
      const style = getComputedStyle(quill.root);
      return quill.root.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    }

    function currentLabel(img) {
      const w = img.getAttribute("width");
      return w ? w : "Original";
    }

    function place(width, height) {
      const box = image.getBoundingClientRect();
      const outer = container.getBoundingClientRect();
      overlay.style.left = `${box.left - outer.left}px`;
      overlay.style.top = `${box.top - outer.top}px`;
      overlay.style.width = `${width ?? box.width}px`;
      overlay.style.height = `${height ?? box.height}px`;
      // The size bar sits inside the picture, or under it when the picture is too small,
      // so it never hides the text above.
      const below = (width ?? box.width) < 300 || (height ?? box.height) < 60;
      overlay.classList.toggle("bar-below", below);
      // A tall picture can start above the visible area: keep the size bar (and the
      // handle) on screen by sliding them along the picture while the page scrolls.
      const visibleTop = Math.max(0, 64 - box.top); // 64 px = height of the sticky top bar
      const visibleBottom = Math.max(0, box.bottom - window.innerHeight + 8);
      bar.style.top = below ? "" : `${Math.min(visibleTop, box.height - 40) + 6}px`;
      handle.style.bottom = `${Math.min(visibleBottom, box.height - 14) - 7}px`;
    }

    function show(img) {
      image = img;
      overlay.hidden = false;
      label.textContent = currentLabel(img);
      place();
    }

    function hide() {
      image = null;
      overlay.hidden = true;
    }

    // Change the width through Quill, so it is part of the document and of undo.
    function applyWidth(value) {
      if (!image) return;
      const blot = Quill.find(image);
      if (!blot) return;
      const index = quill.getIndex(blot);
      quill.formatText(index, 1, { width: value || false, height: false }, Quill.sources.USER);
      // Quill may have re-created the <img>: find it again at the same place.
      const [leaf] = quill.getLeaf(index + 1);
      const img = leaf && leaf.domNode && leaf.domNode.tagName === "IMG" ? leaf.domNode : image;
      requestAnimationFrame(() => show(img));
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

    overlay.querySelectorAll("[data-size]").forEach((button) => {
      button.addEventListener("mousedown", (e) => e.preventDefault()); // keep the editor focused
      button.addEventListener("click", () => applyWidth(button.dataset.size ? `${button.dataset.size}%` : ""));
    });

    // Drag the corner handle. While dragging only the frame moves (a preview);
    // the image takes the new width when the mouse button is released.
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
        applyWidth(`${percent}%`);
      }
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", up);
    });
  }

  return { setUp };
})();
