const copy = document.getElementById("copy"), first = document.querySelector("main");
document.getElementById("print").addEventListener("click", () => window.print());
copy?.addEventListener("change", () => {
  document.querySelectorAll("main + main").forEach(m => m.remove());
  const marks = copy.value ? [copy.value] : [...copy.options].map(o => o.value).filter(Boolean);
  first.after(...marks.slice(1).map(() => first.cloneNode(true)));
  document.querySelectorAll(".copy").forEach((p, i) => { p.textContent = marks[i]; });
});
