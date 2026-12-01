(() => {
  const installButton = document.getElementById("pwa-install-button");
  const updateBanner = document.getElementById("pwa-update-banner");
  const updateButton = document.getElementById("pwa-update-button");
  const dismissUpdateButton = document.getElementById("pwa-update-dismiss");
  let installPrompt = null;
  let registration = null;
  let updateDismissed = false;
  let reloadAfterUpdate = false;

  function showUpdatePrompt() {
    if (
      updateBanner &&
      !updateDismissed &&
      registration?.waiting &&
      navigator.serviceWorker.controller
    ) {
      updateBanner.hidden = false;
    }
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!reloadAfterUpdate) return;
      reloadAfterUpdate = false;
      window.location.reload();
    });

    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register("/service-worker.js", { scope: "/" })
        .then((serviceWorkerRegistration) => {
          registration = serviceWorkerRegistration;
          showUpdatePrompt();

            const watchInstallingWorker = () => {
            const installingWorker = registration.installing;
            if (!installingWorker) return;

            installingWorker.addEventListener("statechange", () => {
              if (installingWorker.state === "installed") showUpdatePrompt();
            });
            };

            registration.addEventListener("updatefound", watchInstallingWorker);
            watchInstallingWorker();
        })
        .catch((error) => {
          console.error("Service worker registration failed", error);
        });
    });
  }

  updateButton?.addEventListener("click", () => {
    const waitingWorker = registration?.waiting;
    if (!waitingWorker) return;

    reloadAfterUpdate = true;
    updateButton.disabled = true;
    updateButton.textContent = "Updating...";
    waitingWorker.postMessage({ type: "SKIP_WAITING" });
  });

  dismissUpdateButton?.addEventListener("click", () => {
    updateDismissed = true;
    if (updateBanner) updateBanner.hidden = true;
  });

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    if (installButton) installButton.hidden = false;
  });

  if (installButton) {
    installButton.addEventListener("click", async () => {
      if (!installPrompt) return;
      installPrompt.prompt();
      await installPrompt.userChoice;
      installPrompt = null;
      installButton.hidden = true;
    });
  }

  window.addEventListener("appinstalled", () => {
    installPrompt = null;
    if (installButton) installButton.hidden = true;
  });
})();
