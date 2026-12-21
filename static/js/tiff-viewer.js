/* TIFF viewer of the Analysis tab.
 *
 * The browser cannot read scientific TIFFs, so the server sends each view as
 * a PNG (analysis/tiffview.py). This script only asks for the right view
 * (z, time, channel, max projection, contrast) and handles zoom, pan, full
 * screen and a scale bar computed from the pixel size stored in the TIFF.
 *
 * Two layouts: "Single view" (one large top view) and "Orthogonal views"
 * (2 x 2 equal frames: XY | YZ / XZ | legend). The views are linked: a click
 * moves the cuts (x, y) or the slice (z) in all of them. A double-click (or
 * the button in the title bar) enlarges one view to the whole area.
 * The "Image details" panel on the right lists the metadata by group.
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
    const views = $(".tv-views");
    let mode = "single";            // "single" | "ortho"
    let cut = { x: 0, y: 0 };       // image pixel where the side views cut the stack
    let sideKey = "", sideTimer = null, valueTimer = null;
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
      cut = { x: Math.floor(info.width / 2), y: Math.floor(info.height / 2) };
      sideKey = "";
      renderDetails();
      const canOrtho = info.z > 1 && !info.rgb;
      const orthoBtn = root.querySelector('[data-mode="ortho"]');
      orthoBtn.disabled = !canOrtho;
      orthoBtn.title = canOrtho ? "Top view and the two side views (XZ, YZ) at once" : "Side views need a z-stack (several slices)";
      setMode(canOrtho ? (localStorage.getItem("eln.viewer.mode") || mode) : "single", false);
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
          renderDetails();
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
      $(".tv-xy-info").innerHTML = info.z > 1 ? (mip.checked ? "max projection" : `slice <b>${+z.value + 1}</b> / ${info.z}`) : "";
      $(".tv-legend-z").textContent = mip.checked ? "max projection: no single slice" : `slice ${+z.value + 1}`;
      updateLines();
      if (mode === "ortho") loadSides();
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
      updateLines();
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

    // Drag = pan; a click without moving = move the cuts (orthogonal views).
    stage.addEventListener("pointerdown", (e) => {
      drag = { x: e.clientX - view.x, y: e.clientY - view.y, sx: e.clientX, sy: e.clientY, moved: false };
      stage.setPointerCapture(e.pointerId); stage.classList.add("dragging");
    });
    stage.addEventListener("pointermove", (e) => {
      showCursor(e);
      if (!drag) return;
      if (!drag.moved && Math.hypot(e.clientX - drag.sx, e.clientY - drag.sy) < 4) return;
      drag.moved = true; userZoomed = true; view.x = e.clientX - drag.x; view.y = e.clientY - drag.y; apply();
    });
    stage.addEventListener("pointerup", (e) => {
      if (drag && !drag.moved && mode === "ortho" && info) {
        const p = imagePoint(e);
        if (p) { cut = { x: p.x, y: p.y }; updateLines(); loadSides(); }
      }
      drag = null; stage.classList.remove("dragging");
    });
    stage.addEventListener("pointerleave", () => clearTimeout(valueTimer));
    stage.addEventListener("dblclick", (e) => {
      if (mode === "ortho") { toggleMax("xy"); return; }
      const r = stage.getBoundingClientRect(); zoomAt(2, e.clientX - r.left, e.clientY - r.top);
    });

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

    // ---------- orthogonal views ----------
    // Image pixel under the mouse in the top view (null outside the image).
    function imagePoint(e) {
      const r = stage.getBoundingClientRect();
      const x = Math.floor((e.clientX - r.left - view.x) / view.scale), y = Math.floor((e.clientY - r.top - view.y) / view.scale);
      return x >= 0 && y >= 0 && x < info.width && y < info.height ? { x, y } : null;
    }

    function setMode(next, refit = true) {
      mode = next;
      root.querySelectorAll("[data-mode]").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
      views.classList.toggle("ortho", mode === "ortho");
      if (mode !== "ortho") unmax();
      if (info && refit) { if (!userZoomed) fit(); render(false); }
      updateLines();
      if (mode === "ortho") loadSides();
    }
    root.querySelectorAll("[data-mode]").forEach((b) => b.addEventListener("click", () => {
      if (b.disabled) return;
      localStorage.setItem("eln.viewer.mode", b.dataset.mode);
      setMode(b.dataset.mode);
    }));

    // Cut lines in XY, slice + cut lines in the side views, labels.
    function updateLines() {
      if (!info) return;
      const on = mode === "ortho";
      const v = $(".tv-cut-v"), h = $(".tv-cut-h");
      v.hidden = h.hidden = !on;
      if (on) {
        v.style.left = `${view.x + (cut.x + 0.5) * view.scale}px`;
        h.style.top = `${view.y + (cut.y + 0.5) * view.scale}px`;
      }
      // Cut position: pixel index (0 = left / top edge) and the same distance in µm from that edge.
      // Rounded to 0.01 µm here to save space (about a tenth of a pixel); the exact value is kept in the data.
      const um = (k) => (info.pixel_size_um ? ` px (${(k * info.pixel_size_um).toFixed(2)} µm)` : " px");
      $(".tv-x-label").textContent = cut.x + um(cut.x); $(".tv-y-label").textContent = cut.y + um(cut.y);
      const zf = (+z.value + 0.5) / info.z;
      root.querySelectorAll(".tv-side-z").forEach((el) => { el.hidden = mip.checked; });
      $(".tv-side-xz .tv-side-z").style.top = `calc(${zf * 100}% - 1px)`;
      $(".tv-side-yz .tv-side-z").style.left = `calc(${zf * 100}% - 1px)`;
      $(".tv-side-xz .tv-side-cut").style.left = `${((cut.x + 0.5) / info.width) * 100}%`;
      $(".tv-side-yz .tv-side-cut").style.top = `${((cut.y + 0.5) / info.height) * 100}%`;
      layoutSides();
      zScaleLabels();
      drawAxes();
    }

    // Side views: same Z exaggeration everywhere (window.ElnSideView.Z_STRETCH), centred in the
    // frame. Without pixel size or z-step the view simply fills its frame.
    function layoutSides() {
      const depth = window.ElnSideView.depthPx(info);
      ["xz", "yz"].forEach((axis) => {
        const box = $(`.tv-side-${axis}`), body = box.parentElement;
        const W = body.clientWidth - 12, H = body.clientHeight - 12;
        if (!depth || W <= 0 || H <= 0) { box.style.cssText = ""; return; }
        // XZ: X across, Z down. YZ: Z across, Y down. One scale for both directions.
        const [across, down] = axis === "xz" ? [info.width, depth] : [depth, info.height];
        const k = Math.min(W / across, H / down);
        const w = Math.max(across * k, 1), h = Math.max(down * k, 1);
        box.style.cssText = `inset:auto; width:${w}px; height:${h}px; left:${6 + (W - w) / 2}px; top:${6 + (H - h) / 2}px;`;
      });
    }

    // ---------- axis labels drawn on each view (X red, Y green, Z blue, as in Mark substrate) ----------
    const SVG = "http://www.w3.org/2000/svg";
    const AXIS = { X: "#ff5d5d", Y: "#46d369", Z: "#5b8cff" };
    function overlay(host) {
      let o = host.querySelector(":scope > svg.tv-ov");
      if (!o) { o = document.createElementNS(SVG, "svg"); o.setAttribute("class", "tv-ov"); host.appendChild(o); }
      const w = host.clientWidth, h = host.clientHeight;
      o.setAttribute("viewBox", `0 0 ${w} ${h}`); o.replaceChildren();
      const add = (tag, attrs, text) => {
        const el = document.createElementNS(SVG, tag);
        Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
        if (text !== undefined) el.textContent = text;
        o.appendChild(el); return el;
      };
      return { add, w, h };
    }
    // Arrow pair in a corner: first axis points right, second points down (image origin = top-left).
    function arrows(g, right, down, corner) {
      const L = 24, box = L + 26;
      const bx = corner.includes("l") ? 6 : g.w - box - 6, by = corner.includes("t") ? 6 : g.h - box - 6;
      const x0 = bx + 7, y0 = by + 9;
      g.add("rect", { x: bx, y: by, width: box, height: box, rx: 4, class: "tv-ov-bg" });
      g.add("line", { x1: x0, y1: y0, x2: x0 + L, y2: y0, stroke: AXIS[right], class: "tv-ov-arrow" });
      g.add("polygon", { points: `${x0 + L + 5},${y0} ${x0 + L - 1},${y0 - 3.5} ${x0 + L - 1},${y0 + 3.5}`, fill: AXIS[right] });
      g.add("text", { x: x0 + L + 2, y: y0 + 15, "text-anchor": "middle", fill: AXIS[right], class: "tv-ov-axis" }, right);
      g.add("line", { x1: x0, y1: y0, x2: x0, y2: y0 + L, stroke: AXIS[down], class: "tv-ov-arrow" });
      g.add("polygon", { points: `${x0},${y0 + L + 5} ${x0 - 3.5},${y0 + L - 1} ${x0 + 3.5},${y0 + L - 1}`, fill: AXIS[down] });
      g.add("text", { x: x0 + 9, y: y0 + L + 5, fill: AXIS[down], class: "tv-ov-axis" }, down);
    }
    // Ticks along one inner edge: "top" | "bottom" (horizontal) or "left" (vertical). ticks: [{at: 0..1, label}]
    function ruler(g, edge, ticks, color) {
      ticks.forEach(({ at, label }) => {
        if (edge !== "left") {
          const x = Math.min(Math.max(at * g.w, 1), g.w - 1), top = edge === "top", y = top ? 0 : g.h;
          g.add("line", { x1: x, y1: y, x2: x, y2: y + (top ? 7 : -7), stroke: color, class: "tv-ov-tick" });
          g.add("text", { x, y: top ? 18 : g.h - 10, "text-anchor": at < 0.05 ? "start" : at > 0.95 ? "end" : "middle", fill: color, class: "tv-ov-label" }, label);
        } else {
          const y = Math.min(Math.max(at * g.h, 1), g.h - 1);
          g.add("line", { x1: 0, y1: y, x2: 7, y2: y, stroke: color, class: "tv-ov-tick" });
          g.add("text", { x: 10, y: y + (at < 0.05 ? 9 : at > 0.95 ? -2 : 4), fill: color, class: "tv-ov-label" }, label);
        }
      });
    }
    function umTicks(pixels) {  // along X or Y, in µm (pixels when the size is unknown)
      const per = info.pixel_size_um || 1, unit = info.pixel_size_um ? "µm" : "px", span = pixels * per;
      const raw = span / 3, p10 = 10 ** Math.floor(Math.log10(raw));
      const step = [1, 2, 5, 10].map((m) => m * p10).find((m) => m >= raw) || raw;
      const out = [];
      for (let v = 0; v <= span + 1e-9; v += step) out.push({ at: v / span, label: String(+v.toFixed(2)) });
      out[out.length - 1].label += ` ${unit}`;
      return out;
    }
    function sliceTicks() {  // slice numbers along Z: first, middle, last
      const n = info.z, at = (k) => (k - 0.5) / n, list = [{ at: at(1), label: "slice 1" }];
      if (n > 4) list.push({ at: at(Math.ceil(n / 2)), label: String(Math.ceil(n / 2)) });
      list.push({ at: at(n), label: String(n) });
      return list;
    }
    function drawAxes() {
      if (!info) return;
      if (stage.clientWidth) arrows(overlay(stage), "X", "Y", "tl");  // top view: arrows only (it zooms and pans; see the scale bar)
      if (mode !== "ortho") return;
      const yz = $(".tv-side-yz"), xz = $(".tv-side-xz");
      if (yz.clientWidth) {
        const g = overlay(yz);
        if (g.w >= 60) ruler(g, "bottom", sliceTicks(), AXIS.Z);  // too thin at true scale: no slice labels
        ruler(g, "left", umTicks(info.height), AXIS.Y); arrows(g, "Z", "Y", "tr");
      }
      if (xz.clientWidth) {
        const g = overlay(xz);
        ruler(g, "top", umTicks(info.width).slice(1), AXIS.X);
        if (g.h >= 60) ruler(g, "left", sliceTicks(), AXIS.Z);
        arrows(g, "X", "Z", "br");
      }
    }

    // How much the side views are stretched in Z compared with the real proportions.
    function zScaleLabels() {
      const text = window.ElnSideView.label(info);
      root.querySelectorAll(".tv-zscale").forEach((el) => { el.textContent = text; });
      $(".tv-zscale-word").textContent = text;
    }

    function loadSides() {
      if (!info || mode !== "ortho" || !info.side) return;
      const key = [cut.x, cut.y, channel, t.value, lo.value, hi.value, select.value].join("|");
      if (key === sideKey) return;
      sideKey = key;
      clearTimeout(sideTimer);
      sideTimer = setTimeout(() => {
        const common = { c: channel, t: t.value, lo: lo.value, hi: hi.value, size: 1200 };
        $(".tv-side-xz img").src = `${info.side}?${new URLSearchParams({ ...common, axis: "xz", pos: cut.y })}`;
        $(".tv-side-yz img").src = `${info.side}?${new URLSearchParams({ ...common, axis: "yz", pos: cut.x })}`;
      }, 150);
    }

    // Click in a side view: XZ moves x and the slice, YZ moves y and the slice.
    root.querySelectorAll(".tv-side").forEach((box) => {
      const isXZ = box.classList.contains("tv-side-xz");
      box.addEventListener("click", (e) => {
        if (!info) return;
        const r = box.getBoundingClientRect();
        const fx = Math.min(Math.max((e.clientX - r.left) / r.width, 0), 0.9999);
        const fy = Math.min(Math.max((e.clientY - r.top) / r.height, 0), 0.9999);
        if (isXZ) { cut.x = Math.floor(fx * info.width); z.value = Math.floor(fy * info.z); }
        else { cut.y = Math.floor(fy * info.height); z.value = Math.floor(fx * info.z); }
        if (mip.checked) mip.checked = false;
        render(false); loadSides();
      });
      box.addEventListener("dblclick", () => toggleMax(isXZ ? "xz" : "yz"));
    });
    new ResizeObserver(() => { if (info) updateLines(); }).observe($(".tv-side-xz"));

    // ---------- enlarge one view (double-click or the button in its title bar) ----------
    let maxed = null;
    function toggleMax(name) {
      if (mode !== "ortho") return;
      if (maxed === name) { unmax(); return; }
      if (!maxed) views.style.setProperty("--tv-max-h", `${Math.max(views.querySelector(".tv-pane-body").clientHeight * 2 + 40, 420)}px`);
      maxed = name;
      views.classList.add("has-max");
      views.querySelectorAll(".tv-pane").forEach((p) => p.classList.toggle("is-max", p.dataset.pane === name));
      views.querySelectorAll("[data-jump]").forEach((b) => b.classList.toggle("active", b.dataset.jump === name));
      afterResize();
    }
    function unmax() {
      if (!maxed) return;
      maxed = null;
      views.classList.remove("has-max");
      views.querySelectorAll(".tv-pane").forEach((p) => p.classList.remove("is-max"));
      afterResize();
    }
    function afterResize() { requestAnimationFrame(() => { if (info) { if (!userZoomed) fit(); updateLines(); } }); }
    views.querySelectorAll(".tv-max-btn").forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation(); toggleMax(b.closest(".tv-pane").dataset.pane);
    }));
    views.querySelectorAll(".tv-pane-head").forEach((h) => h.addEventListener("dblclick", () => toggleMax(h.closest(".tv-pane").dataset.pane)));
    $(".tv-legend").addEventListener("dblclick", () => toggleMax("legend"));
    $(".tv-unmax").addEventListener("click", unmax);
    views.querySelectorAll("[data-jump]").forEach((b) => b.addEventListener("click", () => toggleMax(b.dataset.jump)));
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && maxed && !document.querySelector(".modal.show") && !document.fullscreenElement) unmax();
    });

    // ---------- image details panel ----------
    const esc = (v) => String(v).replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
    const num = (v, d = 2) => (+v).toLocaleString("en-US", { maximumFractionDigits: d }).replace(/,/g, " ");
    function bitDepth(dtype) {
      const m = /^(u?)int(\d+)$/.exec(dtype || "");
      if (m) {
        const bits = +m[2];
        const range = m[1] ? `0–${num(2 ** bits - 1, 0)}` : `±${num(2 ** (bits - 1), 0)}`;
        return `${bits}-bit <small>(${range})</small>`;
      }
      return /^float(\d+)$/.test(dtype) ? `${dtype.slice(5)}-bit decimal` : esc(dtype);
    }
    // Metadata is shown exactly as stored (no rounding). Values computed from it (field of view,
    // depth, positions in µm) keep 15 significant digits, which only removes float noise (0.1+0.2).
    const exact = (v) => String(Number((+v).toPrecision(15)));
    const row = (label, value) => `<div class="tv-detail-row"><span>${label}</span><span>${value}</span></div>`;
    const group = (title, rows) => `<div class="tv-detail-group"><h4>${title}</h4>${rows}</div>`;
    function renderDetails() {
      if (!info) return;
      const px = info.pixel_size_um;
      let html = group("Image",
        row("Size", `${info.width} × ${info.height} px`)
        + (px ? row("Pixel size", `${String(px)} µm`)
                + row("Field of view", `${exact(info.width * px)} × ${exact(info.height * px)} µm`)
                + row("Values from", info.pixel_size_source === "nd2" ? "original .nd2" : "TIFF tag")
              : row("Pixel size", "<small>not stored in the file</small>"))
        + row("Bit depth", bitDepth(info.dtype))
        + (info.rgb ? row("Colour", "RGB") : ""));
      if (info.z > 1) {
        const step = info.z_step_um ? +info.z_step_um : null;
        html += group("Z-stack",
          row("Slices", info.z)
          + row("Z-step", step ? `${String(step)} µm` : "<small>unknown</small>")
          + (step ? row("Stack depth", `${exact((info.z - 1) * step)} µm`) : "")
          + (step && px ? row("Voxel", `${String(px)} × ${String(px)} × ${String(step)} µm`) : ""));
      }
      if (info.t > 1) html += group("Time", row("Time points", info.t));
      if (!info.rgb) {
        html += group(`Channels (${info.c})`, info.channels.map((name, i) =>
          row(`${info.c > 1 ? `<span class="tv-dot" style="background:${COLORS[info.colors[i]]}"></span>` : ""}C${i + 1}`, esc(name))).join(""));
      }
      html += group("File", row("Name", `<small>${esc(info.name)}</small>`) + row("Size", fileSize(info.size)));
      $(".tv-details-body").innerHTML = html;
      const o = info.origin || {};
      $(".tv-origin").innerHTML = "<h4>Origin</h4>"
        + (o.kind === "conversion" ? row("Made from", `<small>${esc(o.source || "converted file")}</small>`) + row("Converted", esc(o.date)) + row("Run", `#${o.run}`)
           : o.kind === "substrate" ? row("Made from", `<small>${esc(o.source)}</small>`) + row("Step", esc(o.workflow)) + row("Date", esc(o.date)) + row("Run", `#${o.run}`)
           : row("Uploaded", esc(o.date)) + (o.by ? row("By", esc(o.by)) : ""))
        + '<button type="button" class="btn btn-link tv-origin-more"><i class="bi bi-info-circle"></i> Full provenance</button>';
      $(".tv-origin-more").addEventListener("click", () => setInfo(true));
      $(".tv-cursor-box").innerHTML = `<div class="text-muted small">Move the mouse over the top view.</div>`;
    }
    function fileSize(bytes) {
      if (!bytes && bytes !== 0) return "";
      const units = ["B", "KB", "MB", "GB"]; let k = 0, v = bytes;
      while (v >= 1024 && k < units.length - 1) { v /= 1024; k++; }
      return `${num(v, k ? 1 : 0)} ${units[k]}`;
    }

    // "Under the cursor": position at once, raw value after a short pause (asked to the server).
    function showCursor(e) {
      if (!info) return;
      const p = imagePoint(e);
      const box = $(".tv-cursor-box");
      clearTimeout(valueTimer);
      if (!p) return;
      const px = info.pixel_size_um, zi = +z.value;
      const zLabel = info.z > 1 ? (mip.checked ? " · max proj." : ` · z ${zi + 1}`) : "";
      let html = row("Position", `x ${p.x} · y ${p.y}${zLabel}`);
      if (px) {
        const zum = info.z > 1 && info.z_step_um && !mip.checked ? ` · ${(zi * info.z_step_um).toFixed(2)}` : "";
        html += row("In µm", `${(p.x * px).toFixed(2)} · ${(p.y * px).toFixed(2)}${zum}`);
      }
      box.innerHTML = html + '<div class="tv-cursor-values"></div>';
      valueTimer = setTimeout(async () => {
        const q = new URLSearchParams({ x: p.x, y: p.y, z: zi, t: t.value });
        if (mip.checked) q.set("mip", "1");
        try {
          const r = await fetch(`${info.value}?${q}`, { credentials: "same-origin" });
          if (!r.ok) return;
          const data = await r.json();
          const target = box.querySelector(".tv-cursor-values");
          if (!target) return;
          const names = info.rgb ? ["R", "G", "B"] : info.channels;
          target.innerHTML = data.values.map((v, i) => row(`Value${names.length > 1 || info.c > 1 ? ` (${esc(names[i] || `C${i + 1}`)})` : ""}`, Number.isInteger(v) ? num(v, 0) : String(v))).join("");
        } catch (err) { /* network hiccup: keep the position only */ }
      }, 150);
    }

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
