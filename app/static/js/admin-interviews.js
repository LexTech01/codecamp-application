/**
 * Admin interviews: toggle rejection reason on result and manage time rows.
 */
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".booking-result").forEach((select) => {
    const toggle = () => {
      const reason = select.closest("form")?.querySelector(".booking-reason");
      if (reason) reason.style.display = select.value === "failed" ? "" : "none";
    };
    select.addEventListener("change", toggle);
    toggle();
  });

  const slotTimeRows = document.getElementById("slot-time-rows");
  const addSlotTimeButton = document.getElementById("add-slot-time");
  if (slotTimeRows && addSlotTimeButton) {
    const syncSlotTimeButtons = () => {
      const rows = slotTimeRows.querySelectorAll(".slot-time-row");
      addSlotTimeButton.disabled = rows.length >= 4;
      rows.forEach((row) => {
        const removeButton = row.querySelector(".remove-slot-time");
        if (removeButton) removeButton.disabled = rows.length === 1;
      });
    };

    addSlotTimeButton.addEventListener("click", () => {
      const firstRow = slotTimeRows.querySelector(".slot-time-row");
      if (!firstRow) return;
      const newRow = firstRow.cloneNode(true);
      newRow.querySelectorAll("input").forEach((input) => {
        input.value = "";
      });
      slotTimeRows.appendChild(newRow);
      syncSlotTimeButtons();
    });

    slotTimeRows.addEventListener("click", (event) => {
      const removeButton = event.target.closest(".remove-slot-time");
      if (!removeButton) return;
      removeButton.closest(".slot-time-row")?.remove();
      syncSlotTimeButtons();
    });

    syncSlotTimeButtons();
  }
});