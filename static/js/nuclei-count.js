/* "Count nuclei" tool of the Analysis tab (TNT workflow, step 5).
 *
 * Fiji protocol: pick a few slices of the Hoechst stack, Z project them (Max, Sum ...),
 * open the membrane image next to it, click each nucleus with the Multi-point tool,
 * save the count (CSV), a PNG and the points (.roi).
 *
 * Here: the server computes the projection (exact values, then a display contrast) and
 * writes the files; this script only shows the two panes, keeps the points (in pixels of
 * the full-size image, in click order) and sends them when "Save count" is pressed.
 * Points never depend on the projection, so switching Max/Sum/... keeps them.
 */
(function () {
  "use strict";

  const PICK_RADIUS = 9;  // screen px: a click this close to a point removes it

  function setUp(root) {
    const canEdit = root.dataset.canEdit === "1";
    const csrf = root.querySelector("input[name=csrfmiddlewaretoken]").value;
    const panes = [...root.querySelectorAll(".nc-pane")].map((pane) => ({
      pane, body: pane.querySelector(".nc-body"), stage: pane.querySelector(".nc-stage"),
      img: pane.querySelector(".nc-img"), svg: pane.querySelector(".nc-svg"), kind: pane.dataset.pane,
    }));
    const $ = (sel) => root.querySelector(sel);
    const lo = $(".nc-lo"), hi = $(".nc-hi");
    let state = null;          // answer of the server for the current image
    let slices = new Set();    // chosen slices, from 1
    let method = "max";
    let points = [];           // [{x, y, excluded}]
    let undo = [];
    let mode = "count";
    let view = { k: 1, x: 0, y: 0, user: false };  // shared zoom and position of both panes
    let savedKey = "";         // what was last saved, to say "not saved yet"

    // ------------------------------------------------------------------ loading
    function load(fileId) {
      fetch(root.dataset.state.replace("/0/", `/${fileId}/`), { credentials: "same-origin" })
        .then((r) => r.json())
        .then((data) => {
          if (data.error) { status(data.error); return; }
          state = data;
          const s = data.saved;
          slices = new Set(s ? s.slices : data.suggested);
          method = s ? s.projection : "max";
          points = s ? s.points.map((p) => ({ ...p })) : [];
          undo = [];
          if (s && s.display && s.display.lo !== undefined) { lo.value = s.display.lo; hi.value = s.display.hi; }
          savedKey = s ? key() : JSON.stringify([]);
          view.user = false;
          root.dataset.file = data.file;
          renderInfo();
          renderStrip();
          renderMethod();
          renderSaved();
          refreshImages();
          redraw();
          status("");
        })
        .catch(() => status("This image could not be opened."));
    }

    function key() { return JSON.stringify(points); }
    function sortedSlices() { return [...slices].sort((a, b) => a - b); }

    function projectionUrl(base, channel, m, tint) {
      const q = new URLSearchParams({ z: sortedSlices().join(","), m, c: channel, lo: lo.value, hi: hi.value, size: 1600 });
      if (tint) q.set("tint", tint);
      return `${base}?${q}`;
    }

    function refreshImages() {
      const [nuc, mem] = panes;
      nuc.img.src = projectionUrl(state.projection, state.channel, method);
      const m = state.membrane;
      mem.pane.querySelector(".nc-none").hidden = !!m;
      mem.stage.hidden = !m;
      if (m) mem.img.src = projectionUrl(m.projection, m.channel, "max", "red");
      panes.forEach((p) => {
        p.img.style.width = `${state.width}px`;
        p.img.style.height = `${state.height}px`;
        p.svg.setAttribute("viewBox", `0 0 ${state.width} ${state.height}`);
        p.svg.style.width = `${state.width}px`;
        p.svg.style.height = `${state.height}px`;
      });
      root.querySelector(".nc-proj-label").textContent =
        `${methodName(method)} of slices ${sortedSlices().join(", ")}`;
      if (!view.user) fit();
    }

    // ------------------------------------------------------------------ texts
    function methodName(m) {
      return { max: "Max intensity", sum: "Sum", average: "Average", median: "Median", sd: "Std dev", min: "Min" }[m] || m;
    }

    function renderInfo() {
      $(".nc-name").textContent = state.name;
      const facts = [`${state.width} × ${state.height} px`, `${state.z} slice${state.z > 1 ? "s" : ""}`, state.dtype];
      if (state.pixel_size_um) facts.push(`pixel ${String(state.pixel_size_um)} µm`);
      $(".nc-facts").textContent = facts.join(" · ");
      root.querySelectorAll(".nc-nuc-channel").forEach((el) => { el.textContent = state.channels[state.channel] || ""; });
      const m = state.membrane;
      $(".nc-mem-channel").textContent = m ? m.channel_name : "none";
      $(".nc-mem-name").textContent = m ? (m.same_file ? `channel ${state.channels[m.channel]} of the same file` : m.name) : "";
      $(".nc-partner").textContent = m
        ? (m.same_file ? `Membrane: channel ${state.channels[m.channel]} of this file.` : `Membrane image found automatically: ${m.name}`)
        : "No membrane image found next to this file.";
      $(".nc-strip-info").textContent = `${slices.size} of ${state.z} chosen`;
      $(".nc-slices-text").textContent = sortedSlices().join(", ") || "none";
    }

    function renderStrip() {
      const strip = $(".nc-strip");
      strip.textContent = "";
      for (let z = 1; z <= state.z; z += 1) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "nc-th" + (slices.has(z) ? " sel" : "");
        b.dataset.z = z;
        b.title = `Slice ${z}: click to add it to the merge or take it out`;
        const q = new URLSearchParams({ z: z - 1, c: state.channel, size: 160 });
        b.innerHTML = `<img src="${state.plane}?${q}" alt="" loading="lazy"><span><i>${slices.has(z) ? "✓" : ""}</i>${z}</span>`;
        strip.appendChild(b);
      }
    }

    function renderMethod() {
      root.querySelectorAll(".nc-seg button").forEach((b) => b.classList.toggle("active", b.dataset.m === method));
    }

    function renderSaved() {
      const box = $(".nc-saved");
      const s = state.saved;
      if (!s) { box.innerHTML = '<span class="sub-hint">Not saved yet.</span>'; return; }
      const label = { count_table: "CSV", count_image: "PNG", count_roi: "Fiji .roi", projection: "Projection TIFF" };
      const items = s.files.map((f) => `<li><a href="${f.download}" title="Download ${escapeHtml(f.name)}"><i class="bi bi-download"></i> ${
        label[f.kind] || escapeHtml(f.name)}</a>${f.view ? ` <a href="${f.view}" title="Open in the viewer"><i class="bi bi-eye"></i></a>` : ""}</li>`).join("");
      box.innerHTML = `<div><i class="bi bi-check2-circle"></i> Saved: <b>${s.counted} nuclei</b>${s.excluded ? `, ${s.excluded} excluded` : ""}` +
        `<br><span class="sub-hint">${s.at} · ${escapeHtml(s.by)}</span></div><ul>${items}</ul>`;
    }

    function escapeHtml(t) { const d = document.createElement("div"); d.textContent = t; return d.innerHTML; }

    function status(text, ok) {
      const el = $(".nc-status");
      el.textContent = text;
      el.classList.toggle("sub-status-ok", !!ok);
    }

    // ------------------------------------------------------------------ points
    function redraw() {
      const counted = points.filter((p) => !p.excluded).length;
      const excluded = points.length - counted;
      $(".nc-count-n").textContent = counted;
      $(".nc-excluded-text").textContent = excluded ? `${excluded} excluded (cell cut by the edge)` : "none excluded";
      const r = 4.5 / view.k, font = 12 / view.k, stroke = 3 / view.k, d = 7 / view.k;
      let k = 0, html = "";
      points.forEach((p) => {
        if (p.excluded) {
          html += `<g class="nc-ex" style="stroke-width:${2.6 / view.k}px"><line x1="${p.x - d}" y1="${p.y - d}" x2="${p.x + d}" y2="${p.y + d}"/>` +
            `<line x1="${p.x - d}" y1="${p.y + d}" x2="${p.x + d}" y2="${p.y - d}"/></g>`;
        } else {
          k += 1;
          html += `<g class="nc-pt"><circle cx="${p.x}" cy="${p.y}" r="${r}" style="stroke-width:${1.5 / view.k}px"/>` +
            `<text x="${p.x + r * 1.5}" y="${p.y - r * 1.2}" style="font-size:${font}px;stroke-width:${stroke}px">${k}</text></g>`;
        }
      });
      panes.forEach((p) => { p.svg.innerHTML = html; });
      const save = $(".nc-save span");
      if (save) save.textContent = `Save count (${counted} nuclei)`;
      const changed = state && key() !== savedKey;
      if (changed && state.saved) status("Changed since the last save: press Save count to keep it.");
      else if (changed && points.length) status("Not saved yet.");
      else if (!changed && $(".nc-status").textContent.startsWith("Changed")) status("");
    }

    function change(fn) {
      undo.push(points.map((p) => ({ ...p })));
      if (undo.length > 200) undo.shift();
      fn();
      redraw();
    }

    function nearest(x, y) {
      let best = -1, dist = PICK_RADIUS / view.k;
      points.forEach((p, i) => {
        const dd = Math.hypot(p.x - x, p.y - y);
        if (dd <= dist) { dist = dd; best = i; }
      });
      return best;
    }

    function clickAt(pane, clientX, clientY) {
      if (!canEdit || !state) return;
      const rect = pane.body.getBoundingClientRect();
      const x = (clientX - rect.left - view.x) / view.k;
      const y = (clientY - rect.top - view.y) / view.k;
      if (x < 0 || y < 0 || x >= state.width || y >= state.height) return;
      const hit = nearest(x, y);
      change(() => {
        if (hit >= 0) points.splice(hit, 1);
        else points.push({ x: Math.round(x * 100) / 100, y: Math.round(y * 100) / 100, excluded: mode === "exclude" });
      });
    }

    // ------------------------------------------------------------------ zoom and pan (both panes together)
    function apply() {
      panes.forEach((p) => { p.stage.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`; });
      redraw();
    }

    function fit() {
      const body = panes[0].body;
      const w = body.clientWidth, h = body.clientHeight;
      if (!w || !state) return;
      const k = Math.min(w / state.width, h / state.height);
      view = { k, x: (w - state.width * k) / 2, y: (h - state.height * k) / 2, user: false };
      apply();
    }

    panes.forEach((p) => {
      p.body.addEventListener("wheel", (e) => {
        if (!state) return;
        e.preventDefault();
        const rect = p.body.getBoundingClientRect();
        const mx = e.clientX - rect.left, my = e.clientY - rect.top;
        const factor = Math.exp(-e.deltaY * 0.0015);
        const k = Math.min(Math.max(view.k * factor, 0.02), 40);
        view.x = mx - (mx - view.x) * (k / view.k);
        view.y = my - (my - view.y) * (k / view.k);
        view.k = k;
        view.user = true;
        apply();
      }, { passive: false });

      let down = null;
      p.body.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        down = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
        p.body.setPointerCapture(e.pointerId);
      });
      p.body.addEventListener("pointermove", (e) => {
        if (!down) return;
        const dx = e.clientX - down.x, dy = e.clientY - down.y;
        if (!down.moved && Math.hypot(dx, dy) < 4) return;
        down.moved = true;
        p.body.classList.add("nc-dragging");
        view.x = down.vx + dx; view.y = down.vy + dy; view.user = true;
        apply();
      });
      p.body.addEventListener("pointerup", (e) => {
        if (!down) return;
        const wasClick = !down.moved;
        down = null;
        p.body.classList.remove("nc-dragging");
        if (wasClick) clickAt(p, e.clientX, e.clientY);
      });
      p.body.addEventListener("pointercancel", () => { down = null; p.body.classList.remove("nc-dragging"); });
    });
    new ResizeObserver(() => { if (state && !view.user) fit(); }).observe(panes[0].body);

    // ------------------------------------------------------------------ controls
    $(".nc-strip").addEventListener("click", (e) => {
      const b = e.target.closest(".nc-th");
      if (!b) return;
      const z = Number(b.dataset.z);
      if (slices.has(z)) {
        if (slices.size === 1) { status("Keep at least one slice."); return; }
        slices.delete(z);
      } else slices.add(z);
      b.classList.toggle("sel", slices.has(z));
      b.querySelector("i").textContent = slices.has(z) ? "✓" : "";
      renderInfo();
      refreshImages();
    });
    $(".nc-suggest").addEventListener("click", () => { slices = new Set(state.suggested); renderInfo(); renderStrip(); refreshImages(); });
    root.querySelectorAll(".nc-seg button").forEach((b) => b.addEventListener("click", () => {
      method = b.dataset.m; renderMethod(); refreshImages();
    }));
    let contrastTimer = null;
    [lo, hi].forEach((el) => el.addEventListener("input", () => {
      clearTimeout(contrastTimer);
      contrastTimer = setTimeout(refreshImages, 150);
    }));
    $(".nc-fit").addEventListener("click", fit);
    root.querySelectorAll(".nc-modes [data-mode]").forEach((b) => b.addEventListener("click", () => {
      mode = b.dataset.mode;
      root.querySelectorAll(".nc-modes [data-mode]").forEach((o) => o.classList.toggle("active", o === b));
    }));
    function doUndo() { if (undo.length) { points = undo.pop(); redraw(); } }
    const undoBtn = $(".nc-undo");
    if (undoBtn) undoBtn.addEventListener("click", doUndo);
    document.addEventListener("keydown", (e) => {
      if (root.closest("[data-tool-panel]").hidden || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "z") return;
      if (e.target.closest("input, textarea, [contenteditable]")) return;
      e.preventDefault();
      doUndo();
    });
    document.addEventListener("click", (e) => {
      const tile = e.target.closest("[data-nc-file]");
      if (!tile) return;
      if (state && key() !== savedKey && !window.confirm("The points of this image are not saved. Open another image anyway?")) return;
      load(tile.dataset.ncFile);
    });
    window.addEventListener("beforeunload", (e) => {
      if (state && canEdit && key() !== savedKey) { e.preventDefault(); e.returnValue = ""; }
    });

    const saveBtn = $(".nc-save");
    if (saveBtn) saveBtn.addEventListener("click", () => {
      if (!state) return;
      const body = new FormData();
      body.append("csrfmiddlewaretoken", csrf);
      body.append("file", state.file);
      body.append("channel", state.channel);
      if (state.membrane) {
        body.append("membrane", state.membrane.file);
        body.append("membrane_channel", state.membrane.channel);
      }
      body.append("slices", sortedSlices().join(","));
      body.append("projection", method);
      body.append("lo", lo.value);
      body.append("hi", hi.value);
      body.append("points", JSON.stringify(points));
      if ($("#nc-entry").checked) body.append("add_entry", "on");
      if ($("#nc-tiff").checked) body.append("save_projection", "on");
      saveBtn.disabled = true;
      status("Saving...");
      fetch(root.dataset.save, { method: "POST", body, credentials: "same-origin", headers: { Accept: "application/json" } })
        .then((r) => r.json())
        .then((data) => {
          if (!data.ok) { status(data.message || "Nothing was saved."); return; }
          state = data.state;
          savedKey = key();
          renderSaved();
          redraw();
          status(data.message, true);
          const badge = document.querySelector(`[data-nc-badge="${state.file}"]`);
          if (badge) { badge.hidden = false; badge.innerHTML = `<i class="bi bi-check-lg"></i> ${state.saved.counted} nuclei`; }
        })
        .catch(() => status("Nothing was saved (network error)."))
        .finally(() => { saveBtn.disabled = false; });
    });

    // Load the first image only when the tool is visible (the panes need their real size).
    let started = false;
    const visible = () => document.getElementById("analysis")?.classList.contains("active") && !root.closest("[hidden]");
    function start() {
      if (started || !root.dataset.first || !visible()) return;
      started = true;
      load(root.dataset.first);
    }
    document.addEventListener("eln:tool-shown", (e) => { if (e.detail.tool === "count") setTimeout(start, 0); });
    document.querySelector('[data-bs-target="#analysis"]')?.addEventListener("shown.bs.tab", start);
    start();
  }

  document.addEventListener("DOMContentLoaded", () => {
    // "Upload": pick a TIFF stack; it is uploaded at once and opened in this tool.
    const form = document.querySelector(".nc-upload-form");
    if (form) {
      const input = form.querySelector(".nc-upload-input");
      document.querySelectorAll(".nc-upload-btn").forEach((b) => b.addEventListener("click", () => input.click()));
      input.addEventListener("change", () => { if (input.files.length) form.requestSubmit(); });
    }
    const root = document.querySelector("[data-nuclei-count]");
    if (root) setUp(root);
  });
})();
