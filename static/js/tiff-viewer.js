/* TIFF viewer of the Analysis tab.
 *
 * The browser cannot read scientific TIFFs, so the server sends each view as
 * a PNG (analysis/tiffview.py). This script only asks for the right view
 * (z, time, channel, max projection, contrast) and handles zoom, pan, full
 * screen and a scale bar computed from the pixel size stored in the TIFF.
 */
(function () {
  "use strict";

  const NICE = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000];
  const COLORS = { green: "#2ecc71", magenta: "#e056fd", blue: "#3498ff", orange: "#ff9f1a", yellow: "#f1c40f", grey: "#bbb" };

  function setUp(root) {
    const $ = (sel) => root.querySelector(sel);
    const select = $(".tv-file");
    if (!select) return null;
    const stage = $(".tv-stage"), img = $(".tv-image"), spinner = $(".tv-spinner"), status = $(".tv-status");
    const z = $(".tv-z"), t = $(".tv-t"), mip = $(".tv-mip"), lo = $(".tv-lo"), hi = $(".tv-hi");
    let info = null, channel = "all", timer = null, requestId = 0;
    let view = { scale: 1, x: 0, y: 0 };  // screen px per image px, and offset
    let userZoomed = false;  // until the user zooms or pans, the image follows the frame size
    const MIN_SCALE = 0.02, MAX_SCALE = 16;
    const zoomRange = $(".tv-zoom-range");
    const zGo = $(".tv-z-go");  // box to type a slice number
    // The slider is logarithmic: each step multiplies the zoom by the same factor.
    const toSlider = (scale) => Math.round(1000 * Math.log(scale / MIN_SCALE) / Math.log(MAX_SCALE / MIN_SCALE));
    const fromSlider = (v) => MIN_SCALE * Math.pow(MAX_SCALE / MIN_SCALE, v / 1000);

    // ---------- loading ----------
    async function loadFile() {
      spinner.style.display = "block";
      status.textContent = "";
      const response = await fetch(select.value, { credentials: "same-origin" });
      info = await response.json();
      if (!response.ok) { status.textContent = info.error || "This file cannot be shown."; spinner.style.display = "none"; return; }
      $(".tv-download").href = info.download;
      // TIFF: auto contrast; PNG/JPEG: shown as they are (0-100 %).
      [lo.value, hi.value] = info.default_contrast || [0.1, 99.9];
      z.max = info.z - 1; z.value = Math.floor((info.z - 1) / 2);
      zGo.max = info.z;
      t.max = info.t - 1; t.value = 0;
      $(".tv-z-row").style.display = info.z > 1 ? "" : "none";
      $(".tv-t-row").style.display = info.t > 1 ? "" : "none";
      buildChannels();
      const meta = [`${info.width} × ${info.height} px`, `${info.z} slice${info.z > 1 ? "s" : ""}`, info.rgb ? "RGB colour" : `${info.c} channel${info.c > 1 ? "s" : ""}`, info.dtype];
      if (info.pixel_size_um) meta.push(`${info.pixel_size_um.toPrecision(4)} µm/pixel`);
      if (info.z_step_um && info.z > 1) meta.push(`z-step ${info.z_step_um} µm`);
      $(".tv-meta").textContent = meta.join(" · ");
      img.dataset.fitted = "";
      render(true);
    }

    function buildChannels() {
      const box = $(".tv-channels");
      box.innerHTML = "";
      $(".tv-c-row").style.display = info.c > 1 ? "" : "none";
      channel = info.c > 1 ? "all" : "0";
      const make = (value, label, color) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "btn btn-sm tv-ch" + (value === channel ? " active" : "");
        b.dataset.value = value;
        b.innerHTML = (color ? `<span class="tv-dot" style="background:${COLORS[color]}"></span>` : "") + label;
        b.addEventListener("click", () => {
          channel = value;
          box.querySelectorAll(".tv-ch").forEach((x) => x.classList.toggle("active", x === b));
          render(true);
        });
        box.appendChild(b);
      };
      if (info.c > 1) make("all", "Overlay", null);
      info.channels.forEach((name, i) => make(String(i), name, info.c > 1 ? info.colors[i] : null));
    }

    function url() {
      const fullRes = view.scale > 0.9 ? Math.max(info.width, info.height) : 1600;
      const p = new URLSearchParams({ z: z.value, t: t.value, c: channel, lo: lo.value, hi: hi.value, size: Math.min(fullRes, 4096) });
      if (mip.checked) p.set("mip", "1");
      return `${info.plane}?${p}`;
    }

    function render(now) {
      if (!info) return;
      $(".tv-z-value").textContent = mip.checked ? "max" : `${+z.value + 1}/${info.z}`;
      $(".tv-t-value").textContent = `${+t.value + 1}/${info.t}`;
      z.disabled = zGo.disabled = mip.checked;
      if (document.activeElement !== zGo) zGo.value = +z.value + 1;  // follow the slider, but not while typing
      clearTimeout(timer);
      timer = setTimeout(() => {
        const id = ++requestId, src = url();
        spinner.style.display = "block";
        const next = new Image();
        next.onload = () => {
          if (id !== requestId) return;  // a newer view was asked meanwhile
          img.src = src; spinner.style.display = "none";
          if (!img.dataset.fitted) { fit(); img.dataset.fitted = "1"; } else { apply(); }
        };
        next.onerror = () => { spinner.style.display = "none"; status.textContent = "This view could not be produced."; };
        next.src = src;
      }, now ? 0 : 120);
    }

    // ---------- zoom, pan, scale bar ----------
    function apply() {
      img.style.width = info.width * view.scale + "px";
      img.style.height = info.height * view.scale + "px";
      img.style.transform = `translate(${view.x}px, ${view.y}px)`;
      zoomRange.value = toSlider(view.scale);
      $(".tv-zoom-value").textContent = `${view.scale >= 1 ? Math.round(view.scale * 100) : (view.scale * 100).toPrecision(2)}%`;
      scaleBar();
      // Light up Reset once the display differs from the automatic one.
      $(".tv-fit").classList.toggle("tv-changed", userZoomed);
    }

    function fit() {
      userZoomed = false;
      const w = stage.clientWidth, h = stage.clientHeight;
      if (!w || !h) return;  // frame not visible yet: the resize observer fits later
      view.scale = Math.min(w / info.width, h / info.height);
      view.x = (w - info.width * view.scale) / 2;
      view.y = (h - info.height * view.scale) / 2;
      apply();
    }

    function zoomAt(factor, cx, cy) {
      if (!info) return;
      userZoomed = true;
      const before = view.scale;
      view.scale = Math.min(Math.max(view.scale * factor, MIN_SCALE), MAX_SCALE);
      const k = view.scale / before;
      view.x = cx - (cx - view.x) * k;
      view.y = cy - (cy - view.y) * k;
      apply();
      if ((before <= 0.9) !== (view.scale <= 0.9)) render(false);  // switch to full resolution
    }

    function scaleBar() {
      const bar = $(".tv-scalebar");
      if (!info.pixel_size_um) { bar.style.display = "none"; return; }
      const umPerScreenPx = info.pixel_size_um / view.scale;
      const target = 120 * umPerScreenPx;
      const length = NICE.reduce((best, n) => (Math.abs(n - target) < Math.abs(best - target) ? n : best), NICE[0]);
      bar.style.display = "";
      bar.querySelector(".tv-scalebar-line").style.width = length / umPerScreenPx + "px";
      bar.querySelector("span").textContent = `${length} µm`;
    }

    stage.addEventListener("wheel", (e) => {
      if (!info) return;
      e.preventDefault();
      const r = stage.getBoundingClientRect();
      zoomAt(e.deltaY < 0 ? 1.2 : 1 / 1.2, e.clientX - r.left, e.clientY - r.top);
    }, { passive: false });

    let drag = null;
    // Zoom slider and +/- buttons next to the scale bar (zoom around the frame centre).
    const centre = () => [stage.clientWidth / 2, stage.clientHeight / 2];
    zoomRange.addEventListener("input", () => zoomAt(fromSlider(+zoomRange.value) / view.scale, ...centre()));
    $(".tv-zoom-in").addEventListener("click", () => zoomAt(1.25, ...centre()));
    $(".tv-zoom-out").addEventListener("click", () => zoomAt(1 / 1.25, ...centre()));
    // Clicks on the zoom box must not start dragging the image.
    $(".tv-zoombox").addEventListener("pointerdown", (e) => e.stopPropagation());
    $(".tv-zoombox").addEventListener("dblclick", (e) => e.stopPropagation());
    // Keep the image fitted when the frame changes size (window, full screen, tab shown).
    new ResizeObserver(() => { if (info && !userZoomed) fit(); }).observe(stage);

    stage.addEventListener("pointerdown", (e) => { drag = { x: e.clientX - view.x, y: e.clientY - view.y }; stage.setPointerCapture(e.pointerId); stage.classList.add("dragging"); });
    stage.addEventListener("pointermove", (e) => { if (!drag) return; userZoomed = true; view.x = e.clientX - drag.x; view.y = e.clientY - drag.y; apply(); });
    stage.addEventListener("pointerup", () => { drag = null; stage.classList.remove("dragging"); });
    stage.addEventListener("dblclick", (e) => { const r = stage.getBoundingClientRect(); zoomAt(2, e.clientX - r.left, e.clientY - r.top); });

    $(".tv-fit").addEventListener("click", () => { fit(); render(false); });
    $(".tv-one").addEventListener("click", () => {
      const w = stage.clientWidth, h = stage.clientHeight;
      userZoomed = true;
      view.scale = 1; view.x = (w - info.width) / 2; view.y = (h - info.height) / 2; apply(); render(false);
    });
    $(".tv-full").addEventListener("click", () => {
      if (document.fullscreenElement) document.exitFullscreen(); else root.requestFullscreen();
    });
    document.addEventListener("fullscreenchange", () => setTimeout(() => { if (info) fit(); }, 100));
    $(".tv-auto").addEventListener("click", () => { [lo.value, hi.value] = (info && info.default_contrast) || [0.1, 99.9]; render(true); });
    [z, t, lo, hi].forEach((el) => el.addEventListener("input", () => render(false)));
    mip.addEventListener("change", () => render(true));
    // Jump to a typed slice (1 to N); out-of-range numbers are clamped.
    function goToSlice() {
      if (!info) return;
      const n = Math.round(+zGo.value);
      if (!zGo.value || Number.isNaN(n)) { zGo.value = +z.value + 1; return; }
      const k = Math.min(Math.max(n, 1), info.z);
      zGo.value = k; z.value = k - 1; render(true);
    }
    zGo.addEventListener("change", goToSlice);
    zGo.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); goToSlice(); zGo.select(); } });
    select.addEventListener("change", () => { loadFile(); fillInfo(); });

    // ---------- (i) provenance panel: where the shown file comes from ----------
    const infoBtn = $(".tv-info-btn"), infoBox = $(".tv-info"), infoBody = $(".tv-info-body");
    function fillInfo() {
      if (infoBox.hidden) return;
      const id = select.selectedOptions[0] && select.selectedOptions[0].dataset.id;
      const tpl = root.querySelector(`template[data-provenance="${id}"]`);
      infoBody.replaceChildren(tpl ? tpl.content.cloneNode(true) : document.createTextNode("No information."));
    }
    function setInfo(open) {
      infoBox.hidden = !open;
      infoBtn.classList.toggle("active", open);
      infoBtn.setAttribute("aria-pressed", String(open));
      fillInfo();
    }
    infoBtn.addEventListener("click", () => setInfo(infoBox.hidden));
    $(".tv-info-close").addEventListener("click", () => setInfo(false));
    // Clicks and wheel in the panel must not pan or zoom the image.
    ["pointerdown", "dblclick", "wheel"].forEach((ev) => infoBox.addEventListener(ev, (e) => e.stopPropagation()));
    if (root.dataset.showInfo) setInfo(true);

    function show(fileId) {
      const option = [...select.options].find((o) => o.dataset.id === String(fileId));
      if (option) { select.value = option.value; loadFile(); fillInfo(); }
    }
    // What is shown now (used by "Add to notebook").
    function state() {
      if (!info) return null;
      const option = select.selectedOptions[0];
      return { file: option.dataset.id, name: option.textContent, z: z.value, t: t.value, c: channel,
               mip: mip.checked && info.z > 1 ? "1" : "", lo: lo.value, hi: hi.value, src: img.src, info };
    }
    return { loadFile, show, state, loaded: () => info !== null };
  }

  document.addEventListener("DOMContentLoaded", () => {
    const root = document.querySelector("[data-tiff-viewer]");
    if (!root) return;
    const viewer = setUp(root);
    if (!viewer) return;
    let wanted = root.dataset.initial || null;
    const analysisPane = document.getElementById("analysis");
    // The frame needs its real size: load only once the Analysis tab AND the viewer tool are visible.
    const visible = () => analysisPane && analysisPane.classList.contains("active") && !root.closest("[hidden]");
    const start = () => {
      if (!visible()) return;
      if (wanted) { viewer.show(wanted); wanted = null; } else if (!viewer.loaded()) viewer.loadFile();
    };
    document.addEventListener("eln:tool-shown", (e) => { if (e.detail.tool === "viewer") setTimeout(start, 0); });
    const tabButton = document.querySelector('[data-bs-target="#analysis"]');
    if (tabButton) tabButton.addEventListener("shown.bs.tab", start);
    start();
    // "Show" buttons (also inside the (i) panel, added later): open the viewer on that file.
    document.addEventListener("click", (e) => {
      const b = e.target.closest("[data-view-file]");
      if (!b) return;
      if (visible()) { viewer.show(b.dataset.viewFile); return; }
      wanted = b.dataset.viewFile;
      if (window.ElnAnalysisTools) window.ElnAnalysisTools.open("viewer"); else start();
    });
    window.ElnTiffViewer = viewer;
    // "Add to notebook": copy the current view into the form of the modal.
    const nbModal = document.getElementById("tv-notebook-modal");
    if (nbModal) nbModal.addEventListener("show.bs.modal", (e) => {
      const s = viewer.state();
      if (!s) { e.preventDefault(); return; }
      const form = nbModal.querySelector("form");
      ["file", "z", "t", "c", "mip", "lo", "hi"].forEach((k) => { form.elements[k].value = s[k]; });
      nbModal.querySelector(".tv-nb-preview").src = s.src;
      const where = s.info.z > 1 ? (s.mip ? `max projection of ${s.info.z} slices` : `slice ${+s.z + 1} of ${s.info.z}`) : "";
      const chan = s.info.rgb || s.info.c === 1 ? "" : (s.c === "all" ? "all channels" : s.info.channels[+s.c]);
      nbModal.querySelector(".tv-nb-summary").textContent = [s.name, where, chan].filter(Boolean).join(" · ");
    });
    // Search box of the "Choose from Files" picker.
    const search = document.querySelector(".tv-pick-search");
    if (search) search.addEventListener("input", () => {
      const q = search.value.trim().toLowerCase();
      let shown = 0;
      document.querySelectorAll(".tv-pick-group").forEach((g) => {
        let n = 0;
        g.querySelectorAll(".tv-pick-tile").forEach((t) => { const ok = !q || t.dataset.search.includes(q); t.hidden = !ok; n += ok; });
        g.hidden = n === 0; shown += n;
      });
      document.querySelector(".tv-pick-none").hidden = shown > 0;
    });
  });
})();
