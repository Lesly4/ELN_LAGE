/* "Substrate: mark and remove" tool (TNT workflow, steps 2 and 3).
 *
 * Like the slices view of NIS-Elements: the top view (XY) of one slice, with
 * two side views of the whole stack: YZ on the right, XZ below. A click on the
 * top view chooses where the side views cut; a click on a side view chooses the
 * slice. The experimentalist then marks the first slice of the substrate.
 * Images are produced by the server (analysis/tiffview.py) from the original
 * TIFF; this script only asks for them and draws the lines.
 *
 * One image at a time. The panel on the right follows the order of the work:
 * image (Choose / Upload), display, ① mark, ② remove (new TIFFs), result.
 * The server answers each action with the "state" of the image (substrate_state()).
 */
(function () {
  "use strict";

  function setUp(root) {
    const $ = (s) => root.querySelector(s);
    const top = $(".sub-top-img"), xz = $(".sub-xz-img"), yz = $(".sub-yz-img");
    const zRange = $(".sub-z"), lo = $(".sub-lo"), hi = $(".sub-hi");
    const status = $(".sub-status");
    const csrf = root.querySelector("input[name=csrfmiddlewaretoken]").value;
    const canEdit = root.dataset.canEdit === "1";
    let info = null, current = null, channel = 0, x = 0, y = 0, mark = null, timer = null, means = null;
    const chart = $(".sub-chart");

    function pickChannel(names) {
      // The substrate is judged on the membrane stain: WGA / TRITC if present, else the last channel.
      const i = names.findIndex((n) => /wga|tritc|membrane/i.test(n));
      return i >= 0 ? i : names.length - 1;
    }

    const url = (name, id) => root.dataset[name].replace("/0/", `/${id}/`);
    let state = null;

    async function open(id) {
      if (!id) return;
      current = { dataset: { id: String(id), side: url("side", id), zprofile: url("zprofile", id) } };
      status.textContent = "Loading…";
      const [r, s] = await Promise.all([
        fetch(url("info", id), { credentials: "same-origin" }),
        fetch(url("state", id), { credentials: "same-origin" }),
      ]);
      info = await r.json();
      state = s.ok ? await s.json() : null;
      $(".sub-name").textContent = info.name || state?.name || "";
      if (!r.ok) { status.textContent = info.error || "This file cannot be shown."; info = null; return; }
      const bits = /(\d+)/.exec(info.dtype || "");
      $(".sub-facts").textContent = [`${info.width} × ${info.height} px`, `${info.z} slice${info.z > 1 ? "s" : ""}`,
        info.channels.join(", "), bits ? `${bits[1]}-bit` : info.dtype].join(" · ");
      if (info.z < 2) { status.textContent = "This image has only one slice: no substrate to mark."; info = null; render(); return; }
      zRange.max = info.z - 1;
      x = Math.floor(info.width / 2); y = Math.floor(info.height / 2);
      channel = pickChannel(info.channels);
      mark = state?.mark ? state.mark.start : null;
      zRange.value = mark ? mark - 1 : info.z - 1;  // start near the glass (end of the stack)
      status.textContent = "";
      buildChannels();
      layout();
      loadChart();
      render();
      renderNear("init");
      draw(true);
    }

    // The right-hand panel from `state` (what the server knows about this image).
    function render() {
      const m = state?.mark;
      const others = state?.others || [];
      $(".sub-others").textContent = others.length ? `The mark also applies to: ${others.join(", ")}` : "";
      $(".sub-saved").innerHTML = "";
      if (m) {
        const where = m.own ? "" : ` (on ${m.on})`;
        $(".sub-saved").innerHTML = `<i class="bi bi-flag-fill"></i> Saved: <b>${m.ratio}</b>${escapeHtml(where)}`
          + `<span class="sub-by">${escapeHtml(m.at)} · ${escapeHtml(m.by)}</span>`
          + (canEdit ? ` <button type="button" class="btn btn-link btn-sm p-0 sub-unmark">remove mark</button>` : "");
      } else {
        $(".sub-saved").textContent = "Not marked yet.";
      }
      renderPlan();
      const files = (list, zip) => list.map((f) => `<div class="sub-made"><a href="${f.url}" title="Open in the image viewer"><i class="bi bi-eye"></i> ${escapeHtml(f.name)}</a>`
          + `<a class="sub-dl" href="${f.download}" download title="Download this file (${fileSize(f.size)})"><i class="bi bi-download"></i></a></div>`).join("")
        + (zip ? `<a class="btn btn-sm btn-outline-light w-100 mt-1 mb-2" href="${zip}" download><i class="bi bi-file-earmark-zip"></i> Download all (${list.length} files, .zip)</a>` : "");
      const result = $(".sub-result");
      let html = "";
      if (state?.done) {
        html += `<div class="sub-result-col"><div class="sub-result-head"><span class="sub-n sub-n-2">2</span> Without the glass · slices ${escapeHtml(m.kept)}</div>` + files(state.made, state.download_all) + "</div>";
      } else if (state?.older) {
        html += `<div class="sub-result-col"><span class="sub-chip sub-chip-todo">② to do again</span> <span class="sub-hint">The mark changed after the last run.</span></div>`;
      }
      const near = state?.near || {};
      if (near.done) {
        const last = /_z1-(\d+)/.exec(near.made[0].name);
        html += `<div class="sub-result-col"><div class="sub-result-head"><span class="sub-n sub-n-3">3</span> ${near.n_slices} slice${near.n_slices === 1 ? "" : "s"}${near.thickness_um ? ` (${fmt(near.thickness_um)} µm)` : ""} near the glass removed${last ? ` · slices 1–${last[1]}` : ""}</div>` + files(near.made, near.download_all) + "</div>";
      }
      result.innerHTML = html || `<span class="sub-hint">Nothing yet: save a mark (①), then create the new TIFFs (② and ③).</span>`;
      // badge of this image in the "Choose" picker
      const tile = document.querySelector(`.sub-pick-tile[data-sub-file="${current?.dataset.id}"]`);
      if (tile) {
        tile.querySelector(".sub-badge")?.remove();
        if (m) {
          const badge = document.createElement("span");
          badge.className = `sub-badge sub-badge-${state.done ? "done" : "marked"}`;
          badge.textContent = state.done ? `✓ done ${m.ratio}` : `marked ${m.ratio}`;
          tile.querySelector("img").after(badge);
        }
      }
    }
    // ② and ③ follow the slice chosen in ① (the slider), not only the saved mark (Lesly, 2026-12-21):
    // change the slice and the numbers change. If that slice is not saved yet, ② saves it first.
    const chosenStart = () => (info ? +zRange.value + 1 : state?.mark?.start || null);
    const savedStart = () => state?.mark?.start || null;
    function renderPlan() {
      const s = chosenStart(), saved = savedStart(), total = info?.z || state?.mark?.total;
      const plan = $(".sub-plan"), btn = $(".sub-remove-btn");
      const ok = !!(s && s > 1);
      if (!s) plan.innerHTML = `<span class="sub-hint">Choose the first slice of the glass (①).</span>`;
      else if (!ok) plan.innerHTML = `<span class="text-danger">The substrate starts at slice 1: nothing would be left.</span>`;
      else plan.innerHTML = `<div class="sub-kv"><span>Keep</span><b>${s === 2 ? "slice 1" : `slices 1–${s - 1}`}</b>`
        + `<span>Remove</span><b>${s === total ? `slice ${s}` : `slices ${s}–${total}`}</b></div>`
        + (s !== saved ? `<div class="sub-hint mt-1">Slice ${s} is not saved yet: the button saves the mark ${s}/${total} first.</div>` : "");
      if (btn) {
        btn.disabled = !ok;
        btn.querySelector("span").textContent = "Remove the substrate slices";
        btn.title = state?.done && s === saved
          ? "Already done for this mark: clicking saves another set of new files (the existing ones are kept)."
          : "Remove the substrate slices shown above and save the rest as new TIFF files.";
      }
      renderNear();
    }
    const fmt = (v) => String(+v.toFixed(4));  // µm values without float noise (0.49999999999 x 4 -> "2")
    const fileSize = (b) => (b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.round(b / 1e3)} kB`);
    // Part ③: remove the slices closest to the glass. The experimentalist types EITHER the number
    // of slices OR a thickness in µm; the other field follows. Lesly's rule (2026-12-21): the µm value
    // is the thickness removed, n x z-step (4 slices of 0.5 µm = 2 µm). The first kept slice is then
    // (n + 1) x z-step above the first substrate slice, shown as information.
    const nearN = $(".sub-near-n"), nearUm = $(".sub-near-um"), nearBtn = $(".sub-near-btn");
    function slicesFor(distance) {  // same rule as near_substrate_plan() on the server
      return Math.ceil(distance / zStep() - 1e-6);
    }
    const zStep = () => state?.near?.z_step_um || info?.z_step_um || null;
    function renderNear(source) {
      const near = state?.near || {}, box = $(".sub-near-plan");
      const s = chosenStart(), z = zStep();
      // ③ works on the files made by ② for the SAME first glass slice
      const ready = !!(near.ready && s && s === near.start);
      const max = s ? s - 2 : 0;  // at least one slice must stay
      if (nearN) nearN.max = Math.max(max, 0);
      if (z && nearN && nearUm) {
        if (source === "um" && parseFloat(nearUm.value) > 0) nearN.value = Math.max(0, slicesFor(parseFloat(nearUm.value)));
        else if (source === "n" && nearN.value !== "") nearUm.value = fmt(+nearN.value * z);
        else if (source === "init") {  // a new image: last run's choice, else the default thickness
          nearN.value = near.done && near.n_slices != null ? near.n_slices : slicesFor(near.default_um || 5);
          nearUm.value = fmt(+nearN.value * z);
        }
      }
      const n = nearN ? parseInt(nearN.value, 10) : NaN;
      const valid = !!s && Number.isInteger(n) && n >= 0 && n <= max;
      const ok = ready && valid;
      if (!s || s < 2) box.innerHTML = `<span class="sub-hint">Choose the first slice of the glass (①).</span>`;
      else if (!valid) box.innerHTML = `<span class="text-danger">Choose between 0 and ${max} slices (at least one slice must stay).</span>`;
      else {
        const last = s - 1 - n;
        box.innerHTML = `<div class="sub-kv">${z ? `<span>Z-step</span><b>${z} µm</b>` : ""}`
          + `<span>Remove</span><b>${n ? (n === 1 ? `slice ${s - 1}` : `slices ${last + 1}–${s - 1}`) + ` (${n})` : "none"}</b>`
          + `<span>Keep</span><b>${last === 1 ? "slice 1" : `slices 1–${last}`}</b>`
          + (z ? `<span>First kept slice</span><b>${fmt((n + 1) * z)} µm above the glass</b>` : "")
          + `</div>`
          + (ready ? "" : `<div class="sub-hint mt-1">Do ② with slice ${s} first.</div>`);
      }
      if (nearBtn) {
        nearBtn.disabled = !ok;
        nearBtn.querySelector("span").textContent = "Remove the slices near the glass";
        nearBtn.title = near.done
          ? "Already done: clicking saves another set of new files, e.g. with a different number of slices (the existing ones are kept)."
          : "Remove the slices shown above and save the rest as new TIFF files.";
      }
    }
    if (nearN) nearN.addEventListener("input", () => renderNear("n"));
    if (nearUm) nearUm.addEventListener("input", () => renderNear("um"));
    if (nearBtn) nearBtn.addEventListener("click", async () => {
      nearBtn.disabled = true;
      status.textContent = "Creating the new TIFF files…";
      const body = new URLSearchParams({ csrfmiddlewaretoken: csrf, file: current.dataset.id, slices: nearN.value });
      if ($("#sub-entry").checked) body.append("add_entry", "on");
      try {
        const r = await fetch(root.dataset.near, { method: "POST", body, credentials: "same-origin",
          headers: { "X-CSRFToken": csrf, Accept: "application/json" } });
        const answer = await r.json();
        if (answer.state) state = answer.state;
        status.textContent = answer.message || "";
        status.classList.toggle("text-danger", !answer.ok);
        status.classList.toggle("sub-status-ok", !!answer.ok);
      } catch (err) { status.textContent = "Unexpected answer from the server."; }
      render();
    });
    const escapeHtml = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

    function buildChannels() {
      const box = $(".sub-channels");
      box.replaceChildren();
      info.channels.forEach((name, i) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "btn btn-sm tv-ch" + (i === channel ? " active" : ""); b.textContent = name;
        b.addEventListener("click", () => { channel = i; buildChannels(); draw(true); loadChart(); });
        box.appendChild(b);
      });
      $(".sub-channel-row").style.display = info.c > 1 ? "" : "none";
    }

    function params(extra) {
      return new URLSearchParams({ c: channel, lo: lo.value, hi: hi.value, ...extra });
    }

    function draw(sides) {
      if (!info) return;
      const z = +zRange.value;
      $(".sub-z-value").textContent = `${z + 1}/${info.z}`;
      $(".sub-z-label").textContent = `${z + 1}/${info.z}`;
      // Cut position: pixel index (0 = left / top edge) and the same distance in µm from that edge.
      // Rounded to 0.01 µm here to save space (about a tenth of a pixel); the exact value is kept in the data.
      const um = (k) => (info.pixel_size_um ? ` px (${(k * info.pixel_size_um).toFixed(2)} µm)` : " px");
      $(".sub-x-label").textContent = x + um(x); $(".sub-y-label").textContent = y + um(y);
      const markZ = $(".sub-mark-z");
      if (markZ) markZ.textContent = z + 1;
      const ratio = $(".sub-mark-ratio");
      if (ratio) ratio.textContent = `${z + 1}/${info.z}`;
      renderPlan();
      clearTimeout(timer);
      timer = setTimeout(() => {
        top.src = `${info.plane}?${params({ z, size: 1024 })}`;
        if (sides) {
          xz.src = `${current.dataset.side}?${params({ axis: "xz", pos: y, size: 1024 })}`;
          yz.src = `${current.dataset.side}?${params({ axis: "yz", pos: x, size: 1024 })}`;
        }
      }, 80);
      lines();
    }

    // Crosshair on the top view, current slice and removed part on the side views.
    function lines() {
      if (!info) return;
      const z = +zRange.value;
      $(".sub-cross-h").style.top = `${((y + 0.5) / info.height) * 100}%`;
      $(".sub-cross-v").style.left = `${((x + 0.5) / info.width) * 100}%`;
      const xzBox = $(".sub-xz"), yzBox = $(".sub-yz");
      xzBox.querySelector(".sub-zline").style.top = `${((z + 0.5) / info.z) * 100}%`;
      yzBox.querySelector(".sub-zline").style.left = `${((z + 0.5) / info.z) * 100}%`;
      const removedXZ = xzBox.querySelector(".sub-removed"), removedYZ = yzBox.querySelector(".sub-removed");
      // the shaded part (to be removed) starts at the slice chosen in ①, like the numbers of ②
      removedXZ.hidden = removedYZ.hidden = false;
      removedXZ.style.top = `${(z / info.z) * 100}%`;
      removedYZ.style.left = `${(z / info.z) * 100}%`;
      drawChart();
      annotate();
    }

    // ---------- axis annotations drawn ON the images (no extra space) ----------
    // Colours: X red, Y green, Z blue. Cut lines take the colour of the pane they make.
    const AXIS = { X: "#ff5d5d", Y: "#46d369", Z: "#5b8cff" };
    function niceStep(span, n) {
      const raw = span / n, p = 10 ** Math.floor(Math.log10(raw));
      return [1, 2, 5, 10].map((m) => m * p).find((m) => m >= raw) || raw;
    }
    function overlay(canvas) {
      let o = canvas.querySelector("svg.sub-ov");
      if (!o) { o = document.createElementNS(SVG, "svg"); o.setAttribute("class", "sub-ov"); canvas.appendChild(o); }
      const img = canvas.querySelector("img");
      const w = img.clientWidth, h = img.clientHeight;
      o.setAttribute("viewBox", `0 0 ${w} ${h}`); o.replaceChildren();
      const add = (tag, attrs, text) => {
        const el = document.createElementNS(SVG, tag);
        Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
        if (text !== undefined) el.textContent = text;
        o.appendChild(el); return el;
      };
      return { add, w, h };
    }
    // Small arrow pair in a free corner ("tr" top-right, "br" bottom-right):
    // first axis points to the right, second points downwards (image origin = top-left).
    function arrows(g, right, down, corner) {
      const L = 24, box = L + 24;
      const bx = g.w - box - 4, by = corner === "br" ? g.h - box - 4 : 4;
      const x0 = bx + 6, y0 = by + 8;
      g.add("rect", { x: bx, y: by, width: box, height: box, rx: 4, class: "sub-ov-bg" });
      g.add("line", { x1: x0, y1: y0, x2: x0 + L, y2: y0, stroke: AXIS[right], class: "sub-ov-arrow" });
      g.add("polygon", { points: `${x0 + L + 5},${y0} ${x0 + L - 1},${y0 - 3.5} ${x0 + L - 1},${y0 + 3.5}`, fill: AXIS[right] });
      g.add("text", { x: x0 + L + 2, y: y0 + 14, "text-anchor": "middle", fill: AXIS[right], class: "sub-ov-axis" }, right);
      g.add("line", { x1: x0, y1: y0, x2: x0, y2: y0 + L, stroke: AXIS[down], class: "sub-ov-arrow" });
      g.add("polygon", { points: `${x0},${y0 + L + 5} ${x0 - 3.5},${y0 + L - 1} ${x0 + 3.5},${y0 + L - 1}`, fill: AXIS[down] });
      g.add("text", { x: x0 + 9, y: y0 + L + 4, fill: AXIS[down], class: "sub-ov-axis" }, down);
    }
    // Ruler along one inner edge. edge: "top" | "bottom" (horizontal) or "left" (vertical).
    // ticks: [{at: 0..1, label}].
    function ruler(g, edge, ticks, color) {
      const horizontal = edge !== "left";
      const y = edge === "top" ? 0 : g.h;
      ticks.forEach(({ at, label }) => {
        if (horizontal) {
          const x = Math.min(Math.max(at * g.w, 1), g.w - 1), dir = edge === "top" ? 1 : -1;
          g.add("line", { x1: x, y1: y, x2: x, y2: y + dir * 7, stroke: color, class: "sub-ov-tick" });
          g.add("text", { x, y: y + dir * (edge === "top" ? 17 : 10), "text-anchor": at < 0.05 ? "start" : at > 0.95 ? "end" : "middle", fill: color, class: "sub-ov-label" }, label);
        } else {
          const yy = Math.min(Math.max(at * g.h, 1), g.h - 1);
          g.add("line", { x1: 0, y1: yy, x2: 7, y2: yy, stroke: color, class: "sub-ov-tick" });
          g.add("text", { x: 10, y: yy + (at < 0.05 ? 9 : at > 0.95 ? -2 : 4), fill: color, class: "sub-ov-label" }, label);
        }
      });
    }
    function umTicks(pixels) {  // µm along X or Y (pixels when the size is unknown)
      const unit = info.pixel_size_um ? "µm" : "px", per = info.pixel_size_um || 1, span = pixels * per;
      const step = niceStep(span, 3), out = [];
      for (let v = 0; v <= span + 1e-9; v += step) out.push({ at: v / span, label: String(+v.toFixed(2)) });
      out[out.length - 1].label += " " + unit;
      return out;
    }
    function sliceTicks() {  // slice numbers along Z: first, middle, last
      const n = info.z, at = (k) => (k - 0.5) / n;
      const list = [{ at: at(1), label: "1" }];
      if (n > 4) list.push({ at: at(Math.ceil(n / 2)), label: String(Math.ceil(n / 2)) });
      list.push({ at: at(n), label: `${n} (glass)` });
      return list;
    }
    function annotate() {
      if (!info || !top.clientWidth) return;
      const gXY = overlay($(".sub-top"));
      arrows(gXY, "X", "Y", "tr");
      ruler(gXY, "bottom", umTicks(info.width), AXIS.X);
      ruler(gXY, "left", umTicks(info.height), AXIS.Y);
      const gYZ = overlay($(".sub-yz"));
      arrows(gYZ, "Z", "Y", "tr");
      ruler(gYZ, "bottom", sliceTicks(), AXIS.Z);
      ruler(gYZ, "left", umTicks(info.height), AXIS.Y);
      const gXZ = overlay($(".sub-xz"));
      ruler(gXZ, "top", umTicks(info.width).slice(1), AXIS.X);  // no "0": slice "1" sits in that corner
      ruler(gXZ, "left", sliceTicks(), AXIS.Z);
      arrows(gXZ, "X", "Z", "br");
    }

    // ---------- 4th pane: mean intensity of each slice ----------
    async function loadChart() {
      means = null; drawChart();
      $(".sub-chart-channel").textContent = info.channels[channel] || "";
      const r = await fetch(`${current.dataset.zprofile}?c=${channel}`, { credentials: "same-origin" });
      if (r.ok) { means = (await r.json()).mean; drawChart(); }
    }
    const SVG = "http://www.w3.org/2000/svg";
    const W = 400, H = 260, L = 46, R = 10, T = 12, B = 30;  // drawing area inside the viewBox
    function svg(tag, attrs, text) {
      const el = document.createElementNS(SVG, tag);
      Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
      if (text !== undefined) el.textContent = text;
      chart.appendChild(el);
      return el;
    }
    const sx = (z) => L + (info.z > 1 ? (z / (info.z - 1)) * (W - L - R) : 0);
    function drawChart() {
      chart.replaceChildren();
      if (!info) return;
      if (!means) { svg("text", { x: W / 2, y: H / 2, class: "sub-chart-note", "text-anchor": "middle" }, "Computing…"); return; }
      const lo = Math.min(...means), hi = Math.max(...means), span = hi - lo || 1;
      const sy = (v) => H - B - ((v - lo) / span) * (H - T - B);
      const cut = +zRange.value + 1;  // shaded from the slice chosen in ①
      svg("rect", { x: sx(cut - 1) - (W - L - R) / (2 * (info.z - 1)), y: T, width: W - R - sx(cut - 1) + (W - L - R) / (2 * (info.z - 1)), height: H - T - B, class: "sub-chart-removed" });
      svg("line", { x1: L, y1: H - B, x2: W - R, y2: H - B, class: "sub-chart-axis" });
      svg("line", { x1: L, y1: T, x2: L, y2: H - B, class: "sub-chart-axis" });
      [1, Math.ceil(info.z / 2), info.z].forEach((n) => svg("text", { x: sx(n - 1), y: H - B + 16, "text-anchor": "middle", class: "sub-chart-label" }, n));
      svg("text", { x: (L + W - R) / 2, y: H - 2, "text-anchor": "middle", class: "sub-chart-label" }, "slice");
      [lo, hi].forEach((v) => svg("text", { x: L - 5, y: sy(v) + 4, "text-anchor": "end", class: "sub-chart-label" }, Math.round(v)));
      svg("polyline", { points: means.map((v, z) => `${sx(z)},${sy(v)}`).join(" "), class: "sub-chart-line" });
      means.forEach((v, z) => svg("circle", { cx: sx(z), cy: sy(v), r: 2.5, class: "sub-chart-dot" }));
      const z = +zRange.value;
      svg("line", { x1: sx(z), y1: T, x2: sx(z), y2: H - B, class: "sub-chart-z" });
    }
    chart.addEventListener("click", (e) => {
      if (!info) return;
      const r = chart.getBoundingClientRect();
      const vx = ((e.clientX - r.left) / r.width) * W;
      zRange.value = Math.min(Math.max(Math.round(((vx - L) / (W - L - R)) * (info.z - 1)), 0), info.z - 1);
      draw(false);
    });

    // The pane clicked last is highlighted, as in imaging software.
    root.querySelectorAll(".sub-pane").forEach((pane) => pane.addEventListener("pointerdown", () => {
      root.querySelectorAll(".sub-pane").forEach((p) => p.classList.toggle("active", p === pane));
    }));

    // Sizes: the top view fills its pane. Side views use the SAME Z exaggeration as the
    // image viewer (window.ElnSideView.Z_STRETCH), at the top view's scale when it fits,
    // otherwise smaller as a whole (the Z factor never changes).
    const MIN_PX = 10;  // only for files without pixel size / z-step: px per slice
    const body = (img) => img.closest(".sub-pane-body");
    function layout() {
      if (!info) return;
      const box = body(top), bw = box.clientWidth - 16, bh = box.clientHeight - 16;
      if (bw <= 0 || bh <= 0) return;
      const k = Math.min(bw / info.width, bh / info.height);
      const w = Math.round(info.width * k), h = Math.round(info.height * k);
      top.style.width = w + "px"; top.style.height = h + "px";
      const depth = window.ElnSideView.depthPx(info);
      const xzH = body(xz).clientHeight - 16, yzW = body(yz).clientWidth - 16;
      if (depth) {
        const kx = Math.min(k, xzH / depth), ky = Math.min(k, yzW / depth);
        xz.style.width = Math.round(info.width * kx) + "px"; xz.style.height = Math.round(depth * kx) + "px";
        yz.style.height = Math.round(info.height * ky) + "px"; yz.style.width = Math.round(depth * ky) + "px";
      } else {
        xz.style.width = w + "px"; xz.style.height = Math.min(info.z * MIN_PX, xzH) + "px";
        yz.style.height = h + "px"; yz.style.width = Math.min(info.z * MIN_PX, yzW) + "px";
      }
      root.querySelectorAll(".sub-zscale").forEach((el) => { el.textContent = window.ElnSideView.label(info); });
    }
    new ResizeObserver(() => { layout(); annotate(); }).observe(root.querySelector(".sub-quad"));

    function fraction(e, el) {
      const r = el.getBoundingClientRect();
      return [Math.min(Math.max((e.clientX - r.left) / r.width, 0), 0.9999), Math.min(Math.max((e.clientY - r.top) / r.height, 0), 0.9999)];
    }
    top.addEventListener("click", (e) => {
      if (!info) return;
      const [fx, fy] = fraction(e, top);
      x = Math.floor(fx * info.width); y = Math.floor(fy * info.height);
      draw(true);
    });
    xz.addEventListener("click", (e) => { if (!info) return; zRange.value = Math.floor(fraction(e, xz)[1] * info.z); draw(false); });
    yz.addEventListener("click", (e) => { if (!info) return; zRange.value = Math.floor(fraction(e, yz)[0] * info.z); draw(false); });
    zRange.addEventListener("input", () => draw(false));
    [lo, hi].forEach((el) => el.addEventListener("change", () => draw(true)));
    $(".sub-z-prev").addEventListener("click", () => { zRange.value = Math.max(0, +zRange.value - 1); draw(false); });
    $(".sub-z-next").addEventListener("click", () => { zRange.value = Math.min(info ? info.z - 1 : 0, +zRange.value + 1); draw(false); });

    document.querySelectorAll("[data-sub-file]").forEach((b) => b.addEventListener("click", () => open(b.dataset.subFile)));

    async function post(url, data) {
      const body = new URLSearchParams({ csrfmiddlewaretoken: csrf, ...data });
      const r = await fetch(url, { method: "POST", body, credentials: "same-origin", headers: { "X-CSRFToken": csrf } });
      const json = await r.json().catch(() => ({ error: "Unexpected answer from the server." }));
      if (!r.ok) throw new Error(json.error || "Not saved.");
      return json;
    }

    const markBtn = $(".sub-mark-btn");
    async function saveMark() {
      if (!info) return false;
      const start = +zRange.value + 1;
      try {
        const m = await post(root.dataset.save, { file: current.dataset.id, start, c: channel, lo: lo.value, hi: hi.value, x, y });
        state = m.state; mark = start;
        status.textContent = `Saved: slices ${m.removed} will be removed, ${m.kept || "none"} kept.`;
        render(); lines();
        return true;
      } catch (err) { status.textContent = err.message; return false; }
    }
    if (markBtn && canEdit) markBtn.addEventListener("click", saveMark);

    $(".sub-saved").addEventListener("click", async (e) => {
      if (!e.target.closest(".sub-unmark") || !state?.mark) return;
      try {
        const answer = await post(state.mark.delete, { file: current.dataset.id });
        state = answer.state; mark = state.mark ? state.mark.start : null;
        status.textContent = "Mark removed (files already made are kept).";
        render(); lines();
      } catch (err) { status.textContent = err.message; }
    });

    const removeBtn = $(".sub-remove-btn");
    if (removeBtn) removeBtn.addEventListener("click", async () => {
      // the slice chosen in ① wins: save it first if it is not the saved mark
      if (chosenStart() !== savedStart() && !(await saveMark())) return;
      if (!state?.mark) return;
      removeBtn.disabled = true;
      status.textContent = "Creating the new TIFF files…";
      const body = new URLSearchParams({ csrfmiddlewaretoken: csrf, marks: state.mark.id, file: current.dataset.id });
      if ($("#sub-siblings").checked) body.append("include_siblings", "on");
      if ($("#sub-entry").checked) body.append("add_entry", "on");
      try {
        const r = await fetch(root.dataset.remove, { method: "POST", body, credentials: "same-origin",
          headers: { "X-CSRFToken": csrf, Accept: "application/json" } });
        const answer = await r.json();
        if (answer.state) state = answer.state;
        status.textContent = answer.message || "";
        status.classList.toggle("text-danger", !answer.ok);
        status.classList.toggle("sub-status-ok", !!answer.ok);
        render();
      } catch (err) { status.textContent = "Unexpected answer from the server."; render(); }
    });

    return { start: () => { if (!info && !current) open(root.dataset.first); } };
  }

  document.addEventListener("DOMContentLoaded", () => {
    // "Upload": pick a TIFF stack; it is uploaded at once and opened in this tool.
    const form = document.querySelector(".sub-upload-form");
    if (form) {
      const input = form.querySelector(".sub-upload-input");
      document.querySelectorAll(".sub-upload-btn").forEach((b) => b.addEventListener("click", () => input.click()));
      input.addEventListener("change", () => { if (input.files.length) form.requestSubmit(); });
    }
    const root = document.querySelector("[data-substrate]");
    if (!root) return;
    const tool = setUp(root);
    // Load only when the tool is visible (the views need their real size).
    const visible = () => document.getElementById("analysis")?.classList.contains("active") && !root.closest("[hidden]");
    const start = () => { if (visible()) tool.start(); };
    document.addEventListener("eln:tool-shown", (e) => { if (e.detail.tool === "substrate") setTimeout(start, 0); });
    document.querySelector('[data-bs-target="#analysis"]')?.addEventListener("shown.bs.tab", start);
    start();
  });
})();
