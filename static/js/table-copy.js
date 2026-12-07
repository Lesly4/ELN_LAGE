// "Copy table" buttons on tables shown in the notebook (outside the editor).
// The table is put on the clipboard twice (see clipboard.js):
//   - as HTML, so pasting into another entry recreates the same table
//     (merged cells and header row included);
//   - as tab-separated text, so it can also be pasted into Excel or LibreOffice.
(function () {
  function feedback(button, ok) {
    button.innerHTML = ok ? '<i class="bi bi-check2"></i> Copied' : '<i class="bi bi-x"></i> Copy failed';
    setTimeout(() => { button.innerHTML = '<i class="bi bi-clipboard"></i> Copy table'; }, 1800);
  }

  document.querySelectorAll(".rich-content table").forEach((table) => {
    const wrap = document.createElement("div");
    wrap.className = "table-copy-wrap";
    table.before(wrap);
    wrap.append(table);
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-sm btn-light table-copy-btn";
    button.title = "Copy this table, then paste it into another entry (Ctrl+V)";
    button.innerHTML = '<i class="bi bi-clipboard"></i> Copy table';
    button.addEventListener("click", async () => {
      const ok = await ElnClipboard.copyRich(table.outerHTML, ElnClipboard.tableText(table));
      feedback(button, ok);
    });
    wrap.append(button);
  });
})();
