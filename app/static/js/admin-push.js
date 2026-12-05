(() => {
  const control = document.getElementById("browser-push-control");
  if (!control) return;

  const button = control.querySelector("button");
  const label = button.querySelector("span");
  const status = control.querySelector(".push-control-status");
  const configUrl = control.dataset.configUrl;
  const subscriptionUrl = control.dataset.subscriptionUrl;
  let pushConfig;
  let subscription;

  function setStatus(message) {
    status.textContent = message;
  }

  function setLabel(message) {
    label.textContent = message;
  }

  function applicationServerKey(value) {
    const padding = "=".repeat((4 - (value.length % 4)) % 4);
    const base64 = (value + padding).replace(/-/g, "+").replace(/_/g, "/");
    const raw = atob(base64);
    return Uint8Array.from(raw, (character) => character.charCodeAt(0));
  }

  async function saveSubscription(value) {
    await Cellusys.fetchJSON(subscriptionUrl, {
      method: "POST",
      body: JSON.stringify(value.toJSON()),
    });
  }

  async function initialize() {
    if (
      !window.isSecureContext ||
      !("serviceWorker" in navigator) ||
      !("PushManager" in window) ||
      !("Notification" in window)
    ) {
      setLabel("Alerts unavailable");
      setStatus("This browser does not support push notifications.");
      return;
    }

    try {
      pushConfig = await Cellusys.fetchJSON(configUrl);
    } catch (error) {
      console.error("Could not load browser push configuration", error);
      setLabel("Alerts unavailable");
      button.disabled = false;
      return;
    }
    if (!pushConfig.enabled) {
      setLabel("Alerts unavailable");
      setStatus("Push setup is incomplete on this server.");
      return;
    }

    if (Notification.permission === "denied") {
      setLabel("Alerts blocked");
      setStatus("Allow notifications in your browser settings.");
      return;
    }

    try {
      const registration = await navigator.serviceWorker.register("/service-worker.js", {
        scope: "/",
      });
      subscription = await registration.pushManager.getSubscription();
      if (subscription) {
        await saveSubscription(subscription);
        setLabel("Turn off push notifications");
        setStatus("Alerts are enabled for this browser.");
      } else {
        setLabel("Enable push notifications");
        setStatus("Notifications appear on this device when the browser is closed.");
      }
      button.disabled = false;
    } catch (error) {
      setLabel("Alerts unavailable");
      setStatus("Could not register this browser for notifications.");
    }
  }

  button.addEventListener("click", async () => {
    button.disabled = true;
    if (!pushConfig) {
      await initialize();
      return;
    }

    try {
      if (subscription) {
        await Cellusys.fetchJSON(subscriptionUrl, {
          method: "DELETE",
          body: JSON.stringify({ endpoint: subscription.endpoint }),
        });
        await subscription.unsubscribe();
        subscription = null;
        setLabel("Enable push notifications");
        setStatus("Alerts are off for this browser.");
        return;
      }

      const permission =
        Notification.permission === "default"
          ? await Notification.requestPermission()
          : Notification.permission;
      if (permission !== "granted") {
        setLabel("Alerts blocked");
        setStatus("Allow notifications in your browser settings.");
        return;
      }

      const registration = await navigator.serviceWorker.ready;
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: applicationServerKey(pushConfig.public_key),
      });
      await saveSubscription(subscription);
      setLabel("Turn off push notifications");
      setStatus("Alerts are enabled for this browser.");
    } catch (error) {
      if (subscription && Notification.permission === "granted") {
        setLabel("Enable push notifications");
        setStatus("Could not save this subscription. Try again.");
      } else {
        setLabel("Enable push notifications");
        setStatus("Could not update notification settings. Try again.");
      }
      subscription = null;
    } finally {
      button.disabled = false;
    }
  });

  initialize();
})();
