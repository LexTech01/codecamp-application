const retryButton = document.getElementById("offline-retry");

if (retryButton) {
  retryButton.addEventListener("click", () => window.location.reload());
}
