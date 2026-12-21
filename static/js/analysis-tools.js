/* Analysis tab: a grid of tool cards; clicking one shows only that tool.
 *
 * All tools are already in the page (hidden), so switching is instant.
 * The open tool is kept in the address (?tool=viewer#analysis), so a reload
 * or a shared link opens the same tool. Other scripts can react to
 * the "eln:tool-shown" event (the image viewer starts loading only then).
 */
// One Z exaggeration for every side view of the Analysis tab (image viewer AND Mark substrate),
// so the same stack always looks the same. A confocal stack is much thinner than it is wide,
// so at true scale its side views would be a thin strip. Change it here only.
window.ElnSideView = {
  Z_STRETCH: 10,
  // Depth of the stack in image pixels, exaggerated (null without pixel size / z-step).
  depthPx(info) {
    if (!info || !info.z_step_um || !info.pixel_size_um) return null;
    return (info.z * info.z_step_um / info.pixel_size_um) * this.Z_STRETCH;
  },
  label(info) {
    return this.depthPx(info) ? `Z ×${this.Z_STRETCH}` : "Z stretched (no z calibration)";
  },
};

(function () {
  "use strict";

  function setUp(root) {
    const home = root.querySelector("[data-tool-home]");
    const panels = root.querySelectorAll("[data-tool-panel]");

    function remember(tool) {
      const url = new URL(window.location.href);
      if (tool) url.searchParams.set("tool", tool); else url.searchParams.delete("tool");
      // Parameters that belong to one tool only (pre-ticked file, file to show, opened run).
      const owner = { convert: "convert", view: "viewer", info: "viewer" };
      Object.entries(owner).forEach(([param, t]) => { if (tool !== t) url.searchParams.delete(param); });
      url.searchParams.delete("run");  // old links
      url.hash = "analysis";
      window.history.replaceState(null, "", url);
    }

    function open(tool, keepUrl) {
      const panel = root.querySelector(`[data-tool-panel="${tool}"]`);
      if (!panel) return showHome();
      home.hidden = true;
      panels.forEach((p) => { p.hidden = p !== panel; });
      if (!keepUrl) remember(tool);
      root.dispatchEvent(new CustomEvent("eln:tool-shown", { detail: { tool }, bubbles: true }));
    }

    function showHome() {
      panels.forEach((p) => { p.hidden = true; });
      home.hidden = false;
      remember("");
    }

    root.querySelectorAll("[data-open-tool]").forEach((card) =>
      card.addEventListener("click", () => open(card.dataset.openTool)));
    root.querySelectorAll("[data-tool-back]").forEach((b) => b.addEventListener("click", showHome));
    // Buttons elsewhere in the tab (e.g. "show this TIFF") can open a tool too.
    root.addEventListener("click", (e) => {
      const link = e.target.closest("[data-goto-tool]");
      if (link) open(link.dataset.gotoTool);
    });

    // "Select all" box at the top of a table of checkboxes (step 3 table).
    root.querySelectorAll("[data-check-all]").forEach((all) => all.addEventListener("change", () => {
      all.closest("table").querySelectorAll("tbody input[type=checkbox]").forEach((box) => { box.checked = all.checked; });
    }));

    window.ElnAnalysisTools = { open, home: showHome };
    if (root.dataset.initialTool) open(root.dataset.initialTool, true);
  }

  document.addEventListener("DOMContentLoaded", () => {
    const root = document.querySelector("[data-analysis-tools]");
    if (root) setUp(root);
  });
})();
