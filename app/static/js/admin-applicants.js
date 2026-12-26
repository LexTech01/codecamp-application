document.addEventListener("click", (event) => {
  const row = event.target.closest("[data-applicant-href]");
  if (!row || event.target.closest("a, button, input, select, textarea")) return;
  window.location.assign(row.dataset.applicantHref);
});
