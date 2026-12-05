(() => {
  let reloadAfterUpdate = false;

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.addEventListener("controllerchange", () => {
      if (!reloadAfterUpdate) return;
      reloadAfterUpdate = false;
      window.location.reload();
    });

    window.addEventListener("load", () => {
      navigator.serviceWorker
        .register("/service-worker.js", { scope: "/" })
        .then((registration) => {
          let activationRequestedFor = null;
          const activateWorker = (worker) => {
            if (!worker || worker === activationRequestedFor) return;
            activationRequestedFor = worker;

            if (navigator.serviceWorker.controller) {
              reloadAfterUpdate = true;
            }
            worker.postMessage({ type: "SKIP_WAITING" });
          };

          const activateWaitingWorker = () => {
            activateWorker(registration.waiting);
          };

          const watchInstallingWorker = () => {
            const installingWorker = registration.installing;
            if (!installingWorker) return;

            installingWorker.addEventListener("statechange", () => {
              if (installingWorker.state === "installed") {
                activateWorker(installingWorker);
              }
            });
          };

          registration.addEventListener("updatefound", watchInstallingWorker);
          activateWaitingWorker();
          watchInstallingWorker();

          // Check on every page load so deployments are picked up promptly.
          registration.update().catch((error) => {
            console.error("Service worker update check failed", error);
          });
        })
        .catch((error) => {
          console.error("Service worker registration failed", error);
        });
    });
  }

})();
