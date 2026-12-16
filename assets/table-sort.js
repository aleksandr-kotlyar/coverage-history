(function(){
  const table = document.getElementById("__TABLE_ID__");
  if (!table) return;
  const tbody = table.tBodies[0];
  function valueFromCell(cell, type) {
    const raw = (cell.innerText || "").trim();
    if (type === "date") {
      const t = Date.parse(raw);
      return Number.isNaN(t) ? -Infinity : t;
    }
    return raw.toLowerCase();
  }
  const headers = table.querySelectorAll("th.sortable");
  headers.forEach(th => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = th.textContent;
    th.replaceChildren(button);
    th.addEventListener("click", () => {
      const idx = th.cellIndex;
      const type = th.dataset.sortType || "string";
      const ascending = th.getAttribute("aria-sort") !== "ascending";
      headers.forEach(header => header.removeAttribute("aria-sort"));
      th.setAttribute("aria-sort", ascending ? "ascending" : "descending");
      const factor = ascending ? 1 : -1;
      const rows = Array.from(tbody.querySelectorAll("tr"));
      rows.sort((a, b) => {
        const av = valueFromCell(a.cells[idx], type);
        const bv = valueFromCell(b.cells[idx], type);
        if (av < bv) return -1 * factor;
        if (av > bv) return 1 * factor;
        return 0;
      });
      rows.forEach(r => tbody.appendChild(r));
    });
  });
})();
