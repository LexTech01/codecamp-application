/**
 * Admin interviews: toggle rejection reason on result, and slot mode forms.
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

  const singleFields = document.getElementById("slot-fields-single");
  const recurringFields = document.getElementById("slot-fields-recurring");

  const setFieldsActive = (container, active) => {
    if (!container) return;
    container.style.display = active ? "" : "none";
    container.querySelectorAll("input, select, textarea").forEach((field) => {
      field.disabled = !active;
    });
  };

  const syncSlotMode = () => {
    const recurringSelected = Array.from(
      document.querySelectorAll(".slot-mode"),
    ).some((radio) => radio.value === "recurring" && radio.checked);
    setFieldsActive(singleFields, !recurringSelected);
    setFieldsActive(recurringFields, recurringSelected);
  };

  document.querySelectorAll(".slot-mode").forEach((radio) => {
    radio.addEventListener("change", syncSlotMode);
  });
  syncSlotMode();
});