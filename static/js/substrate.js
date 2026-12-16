/* "Mark substrate" tool (TNT workflow, step 2).
 *
 * Like the slices view of NIS-Elements: the top view (XY) of one slice, with
 * two side views of the whole stack: YZ on the right, XZ below. A click on the
 * top view chooses where the side views cut; a click on a side view chooses the
 * slice. The experimentalist then marks the first slice of the substrate.
 * Images are produced by the server (analysis/tiffview.py) from the original
 * TIFF; this script only asks for them and draws the lines.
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
    let info = null, current = null, channel = 0, x = 0, y = 0, mark = null, timer = null;

    function pickChannel(names) {
      // The substrate is judged on the membrane stain: WGA / TRITC if present, else the last channel.
      const i = names.findIndex((n) => /wga|tritc|membrane/i.test(n));
      return i >= 0 ? i : names.length - 1;
    }

    async function open(button) {
      root.querySelectorAll(".sub-file").forEach((b) => b.classList.toggle("active", b === button));
      current = button;
      status.textContent = "Loading…";
      const r = await fetch(button.dataset.info, { credentials: "same-origin" });
      info = await r.json();
      if (!r.ok) { status.textContent = info.error || "This file cannot be shown."; return; }
      if (info.z < 2) { status.textContent = "This image has only one slice: no substrate to mark."; info = null; return; }
      zRange.max = info.z - 1;
      x = Math.floor(info.width / 2); y = Math.floor(info.height / 2);
      channel = pickChannel(info.channels);
      const row = document.querySelector(`.sub-table tr[data-file="${button.dataset.id}"]`);
      mark = row ? parseInt(row.children[1].textContent, 10) : null;
      zRange.value = mark ? mark - 1 : info.z - 1;  // start near the glass (end of the stack)
      buildChannels();
      status.textContent = mark ? `Marked: substrate starts at slice ${mark} of ${info.z}.` : "Not marked yet.";
      draw(true);
    }

    function buildChannels() {
      const box = $(".sub-channels");
      box.replaceChildren();
      info.channels.forEach((name, i) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "btn btn-sm tv-ch" + (i === channel ? " active" : ""); b.textContent = name;
        b.addEventListener("click", () => { channel = i; buildChannels(); draw(true); });
        box.appendChild(b);
      });
      $(".tv-row:has(.sub-channels)")?.style.setProperty("display", info.c > 1 ? "" : "none");
    }

    function params(extra) {
      return new URLSearchParams({ c: channel, lo: lo.value, hi: hi.value, ...extra });
    }

    function draw(sides) {
      if (!info) return;
      const z = +zRange.value;
      $(".sub-z-value").textContent = `${z + 1}/${info.z}`;
      $(".sub-z-label").textContent = `${z + 1}/${info.z}`;
      const markZ = $(".sub-mark-z");
      if (markZ) markZ.textContent = `${z + 1}/${info.z}`;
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
      removedXZ.hidden = removedYZ.hidden = !mark;
      if (mark) {
        removedXZ.style.top = `${((mark - 1) / info.z) * 100}%`;
        removedYZ.style.left = `${((mark - 1) / info.z) * 100}%`;
      }
    }

    // Sizes: YZ as tall as the top view and XZ as wide, so they line up. The
    // depth is drawn in true proportion, but at least MIN_PX per slice: a real
    // stack is thin (e.g. 14 µm deep for 200 µm wide) and slices must stay clickable.
    const MIN_PX = 10;
    function layout() {
      if (!info || !top.clientHeight) return;
      const w = top.clientWidth, h = top.clientHeight;
      const ratio = (info.z_step_um && info.pixel_size_um) ? (info.z * info.z_step_um) / (info.width * info.pixel_size_um) : info.z / info.width;
      const depthX = Math.max(Math.round(w * ratio), info.z * MIN_PX);
      const depthY = Math.max(Math.round(h * ratio * info.width / info.height), info.z * MIN_PX);
      xz.style.width = w + "px"; xz.style.height = depthX + "px";
      yz.style.height = h + "px"; yz.style.width = depthY + "px";
    }
    top.addEventListener("load", layout);
    new ResizeObserver(layout).observe(top);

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

    root.querySelectorAll(".sub-file").forEach((b) => b.addEventListener("click", () => open(b)));

    async function post(url, data) {
      const body = new URLSearchParams({ csrfmiddlewaretoken: csrf, ...data });
      const r = await fetch(url, { method: "POST", body, credentials: "same-origin", headers: { "X-CSRFToken": csrf } });
      const json = await r.json().catch(() => ({ error: "Unexpected answer from the server." }));
      if (!r.ok) throw new Error(json.error || "Not saved.");
      return json;
    }

    function tableRow(m) {
      const tbody = document.querySelector(".sub-table tbody");
      tbody.querySelector(".sub-empty")?.remove();
      let row = tbody.querySelector(`tr[data-file="${m.file}"]`);
      if (!row) { row = document.createElement("tr"); row.dataset.file = m.file; tbody.appendChild(row); }
      const cells = [m.name, m.ratio, m.removed, m.kept || "—", m.channel, m.notes || "", `${m.at} · ${m.by}`];
      row.replaceChildren(...cells.map((text, i) => {
        const td = document.createElement("td"); td.textContent = text;
        if (i === 1) td.className = "fw-semibold";
        if (i >= 5) td.className = "small" + (i === 6 ? " text-muted" : "");
        return td;
      }), document.createElement("td"));
    }

    const markBtn = $(".sub-mark-btn");
    if (markBtn && canEdit) markBtn.addEventListener("click", async () => {
      if (!info) return;
      const start = +zRange.value + 1, notes = $(".sub-notes").value;
      try {
        const m = await post(root.dataset.save, { file: current.dataset.id, start, c: channel, lo: lo.value, hi: hi.value, x, y, notes });
        m.notes = notes;
        mark = start;
        current.querySelector(".sub-file-mark").textContent = m.ratio;
        current.classList.add("done");
        tableRow(m);
        status.textContent = `Saved: substrate starts at slice ${m.ratio} → slices ${m.removed} removed, ${m.kept || "none"} kept.`;
        lines();
      } catch (err) { status.textContent = err.message; }
    });

    const nextBtn = $(".sub-next-file");
    if (nextBtn) nextBtn.addEventListener("click", () => {
      const files = [...root.querySelectorAll(".sub-file")];
      const start = files.indexOf(current);
      const next = files.slice(start + 1).concat(files.slice(0, start + 1)).find((b) => b.querySelector(".sub-file-mark").textContent.trim() === "to do");
      if (next) { $(".sub-notes").value = ""; open(next); } else status.textContent = "Every stack is marked.";
    });

    document.querySelectorAll(".sub-delete").forEach((b) => b.addEventListener("click", async () => {
      try {
        await post(b.dataset.url, {});
        const row = b.closest("tr"), id = row.dataset.file;
        row.remove();
        const file = root.querySelector(`.sub-file[data-id="${id}"]`);
        if (file) { file.querySelector(".sub-file-mark").textContent = "to do"; file.classList.remove("done"); }
        if (current && current.dataset.id === id) { mark = null; lines(); status.textContent = "Mark removed."; }
      } catch (err) { status.textContent = err.message; }
    }));

    return { start: () => { if (!info && !current) open(root.querySelector(".sub-file")); } };
  }

  document.addEventListener("DOMContentLoaded", () => {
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
