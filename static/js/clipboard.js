// copyRich(html, text): put formatted HTML (and a plain-text version) on the
// clipboard, on any page.
//
// 1. Modern way, navigator.clipboard.write(): browsers only allow it on
//    "secure" pages (https, or localhost / 127.0.0.1).
// 2. Fallback for plain http: put the HTML in a hidden editable box, and let
//    the browser's own "copy" event fill the clipboard with our two versions.
//    This works everywhere, as long as it runs right after a click.
window.ElnClipboard = (function () {
  async function modernCopy(html, text) {
    if (!window.isSecureContext || !navigator.clipboard || !window.ClipboardItem) return false;
    try {
      await navigator.clipboard.write([new ClipboardItem({
        "text/html": new Blob([html], { type: "text/html" }),
        "text/plain": new Blob([text], { type: "text/plain" }),
      })]);
      return true;
    } catch (error) {
      return false; // e.g. permission refused: try the fallback
    }
  }

  function fallbackCopy(html, text) {
    const box = document.createElement("div");
    box.contentEditable = "true";
    box.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0;";
    box.innerHTML = html;
    document.body.append(box);
    const onCopy = (event) => {
      event.clipboardData.setData("text/html", html);
      event.clipboardData.setData("text/plain", text);
      event.preventDefault();
    };
    // Capture phase, so no other copy handler on the page can interfere.
    document.addEventListener("copy", onCopy, true);
    const selection = window.getSelection();
    const saved = selection.rangeCount ? selection.getRangeAt(0) : null;
    const range = document.createRange();
    range.selectNodeContents(box);
    selection.removeAllRanges();
    selection.addRange(range);
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } finally {
      document.removeEventListener("copy", onCopy, true);
      selection.removeAllRanges();
      if (saved) selection.addRange(saved);
      box.remove();
    }
    return ok;
  }

  async function copyRich(html, text) {
    // The fallback must run synchronously inside the click, so try it first on
    // insecure pages, where the modern API is not available anyway.
    if (!window.isSecureContext) return fallbackCopy(html, text);
    return (await modernCopy(html, text)) || fallbackCopy(html, text);
  }

  // Plain text of a table: tabs between cells, one line per row (for Excel).
  function tableText(table) {
    return Array.from(table.rows)
      .map((row) => Array.from(row.cells).map((c) => c.innerText.trim().replace(/\s*\n\s*/g, " ")).join("\t"))
      .join("\n");
  }

  return { copyRich, tableText };
})();
