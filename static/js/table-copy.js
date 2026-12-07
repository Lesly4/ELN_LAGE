// "Copy table" buttons on tables shown in the notebook (outside the editor).
// The table is put on the clipboard twice:
//   - as HTML, so pasting into another entry recreates the same table
//     (merged cells and header row included);
//   - as tab-separated text, so it can also be pasted into Excel or LibreOffice.
(function () {
  function tableAsText(table) {
    return Array.from(table.rows)
      .map((row) => Array.from(row.cells).map((cell) => cell.innerText.trim().replace(/\s*\n\s*/g, " ")).join("\t"))
      .join("\n");
  }

  async function copyTable(table, button) {
    const html = table.outerHTML;
    const text = tableAsText(table);
    try {
      await navigator.clipboard.write([new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([text], { type: "text/plain" }),
      })]);
    } catch (error) {
      // Older browsers: select the table and use the classic copy command.
      const range = document.createRange();
      range.selectNode(table);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      document.execCommand("copy");
      selection.removeAllRanges();
    }
    button.innerHTML = '<i class="bi bi-check2"></i> Copied';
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
    button.addEventListener("click", () => copyTable(table, button));
    wrap.append(button);
  });
})();
