(function(){
  const table = document.getElementById("__TABLE_ID__");
  if (!table) return;
  const tbody = table.tBodies[0];
  const dirs = {};
  function valueFromCell(cell, type) {
    const raw = (cell.innerText || "").trim();
    if (type === "date") {
      const t = Date.parse(raw);
      return Number.isNaN(t) ? -Infinity : t;
    }
    return raw.toLowerCase();
  }
  table.querySelectorAll("th.sortable").forEach((th, idx) => {
    th.addEventListener("click", () => {
      const type = th.dataset.sortType || "string";
      dirs[idx] = dirs[idx] === "asc" ? "desc" : "asc";
      const factor = dirs[idx] === "asc" ? 1 : -1;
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
