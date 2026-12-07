// Project tree in the left sidebar: open/close a project folder, remember which
// folders were opened (in this browser), and filter by text.
(function () {
  const tree = document.getElementById("project-tree");
  if (!tree) return;
  const KEY = "eln.sidebar.openProjects";
  const stored = new Set(JSON.parse(localStorage.getItem(KEY) || "[]"));

  function setOpen(project, open, remember = true) {
    const button = project.querySelector(".tree-toggle");
    const children = project.querySelector(".tree-children");
    button.setAttribute("aria-expanded", String(open));
    children.hidden = !open;
    project.querySelector(".tree-project-link i").className = open ? "bi bi-folder2-open" : "bi bi-folder2";
    if (remember) {
      if (open) stored.add(project.dataset.project); else stored.delete(project.dataset.project);
      localStorage.setItem(KEY, JSON.stringify([...stored]));
    }
  }

  // Folders opened earlier stay open (the current project is opened by the server).
  tree.querySelectorAll(".tree-project").forEach((project) => {
    if (stored.has(project.dataset.project)) setOpen(project, true, false);
  });
  tree.addEventListener("click", (e) => {
    const button = e.target.closest(".tree-toggle");
    if (!button) return;
    const project = button.closest(".tree-project");
    setOpen(project, button.getAttribute("aria-expanded") !== "true");
  });

  // Keep the current experiment visible in a long sidebar.
  const active = tree.querySelector(".tree-exp.active");
  if (active) {
    active.closest("li").hidden = false;
    active.scrollIntoView({ block: "nearest" });
  }

  // Filter: shows projects and experiments whose ID or title contains the text.
  const input = document.getElementById("tree-filter");
  const noMatch = tree.querySelector(".tree-nomatch");
  const snapshot = new Map(); // open/closed state before filtering, restored afterwards
  input.addEventListener("input", () => {
    const text = input.value.trim().toLowerCase();
    let anything = false;
    tree.querySelectorAll(".tree-project").forEach((project) => {
      const children = project.querySelector(".tree-children");
      if (!snapshot.has(project)) snapshot.set(project, !children.hidden);
      if (!text) {
        project.hidden = false;
        children.querySelectorAll("li").forEach((li) => { li.hidden = li.classList.contains("tree-more"); });
        setOpen(project, snapshot.get(project), false);
        return;
      }
      const projectMatch = project.querySelector(".tree-project-link").title.toLowerCase().includes(text);
      let childMatch = false;
      children.querySelectorAll("li").forEach((li) => {
        const link = li.querySelector(".tree-exp");
        const hit = link && link.title.toLowerCase().includes(text);
        li.hidden = !(hit || (projectMatch && link && !li.classList.contains("tree-more")));
        if (li.classList.contains("tree-all") || li.classList.contains("tree-empty")) li.hidden = !projectMatch;
        childMatch = childMatch || hit;
      });
      project.hidden = !(projectMatch || childMatch);
      setOpen(project, childMatch || projectMatch, false);
      anything = anything || !project.hidden;
    });
    if (!text) snapshot.clear();
    noMatch.hidden = !text || anything;
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { input.value = ""; input.dispatchEvent(new Event("input")); }
  });
})();
