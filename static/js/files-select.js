/* Files tab: tick several files and delete them at once (Lesly, 2026-12-21).
 * "Select all" in the header, Shift+click to tick a range, a bar shows how many are
 * ticked. "Delete selected" opens ONE confirmation page that lists the files. */
(function () {
  "use strict";
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-files-select]").forEach((form) => {
      const boxes = () => Array.from(form.querySelectorAll(".files-check-one"));
      const all = form.querySelector(".files-check-all");
      const bar = form.querySelector(".files-select-bar");
      const count = form.querySelector(".files-select-count");
      let last = null;

      function update() {
        const list = boxes(), n = list.filter((b) => b.checked).length;
        bar.hidden = n === 0;
        count.textContent = `${n} file${n === 1 ? "" : "s"} selected`;
        all.checked = n > 0 && n === list.length;
        all.indeterminate = n > 0 && n < list.length;
        list.forEach((b) => b.closest("tr").classList.toggle("table-active", b.checked));
      }

      all.addEventListener("change", () => { boxes().forEach((b) => { b.checked = all.checked; }); update(); });
      form.addEventListener("click", (e) => {
        const box = e.target.closest(".files-check-one");
        if (!box) return;
        const list = boxes();
        if (e.shiftKey && last !== null) {  // tick (or untick) everything between the two clicks
          const [a, b] = [list.indexOf(last), list.indexOf(box)].sort((x, y) => x - y);
          list.slice(a, b + 1).forEach((x) => { x.checked = box.checked; });
        }
        last = box;
        update();
      });
      form.querySelector(".files-select-clear").addEventListener("click", () => {
        boxes().forEach((b) => { b.checked = false; }); last = null; update();
      });
      update();
    });
  });
})();
