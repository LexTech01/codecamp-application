/**
 * Notification dropdown handling
 */
document.addEventListener("DOMContentLoaded", () => {
  const bell = document.querySelector(".notif-bell");
  const dropdown = document.querySelector(".notif-dropdown");

  if (!bell || !dropdown) return;

  const setOpen = (open) => {
    dropdown.classList.toggle("open", open);
    bell.setAttribute("aria-expanded", String(open));
  };

  bell.addEventListener("click", (e) => {
    e.stopPropagation();
    const mobile = window.matchMedia("(max-width: 1024px)").matches;
    const target = bell.dataset.notificationsHref;
    if (mobile && target) {
      window.location.href = target;
      return;
    }
    const open = !dropdown.classList.contains("open");
    setOpen(open);
    if (open) loadNotifications();
  });

  document.addEventListener("click", () => setOpen(false));

  dropdown.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      setOpen(false);
      bell.focus();
    }
  });

  dropdown.addEventListener("click", (e) => e.stopPropagation());

  document
    .querySelector(".mark-all-read")
    ?.addEventListener("click", async (e) => {
      e.preventDefault();
      await Cellusys.fetchJSON("/api/notifications/read-all", {
        method: "POST",
      });
      document.querySelectorAll(".notif-item.unread").forEach((i) => {
        i.classList.remove("unread");
        i.classList.add("read");
      });
      const badge = document.querySelector(".notif-badge");
      if (badge) {
        badge.textContent = "0";
        badge.style.display = "none";
      }
    });

  async function loadNotifications() {
    const list = dropdown.querySelector(".notif-list");
    if (!list || list.dataset.loaded) return;
    try {
      const data = await Cellusys.fetchJSON("/api/notifications");
      if (!data.length) {
        const empty = document.createElement("div");
        empty.className = "notif-empty";
        empty.textContent = "No notifications";
        list.appendChild(empty);
        list.dataset.loaded = "true";
        return;
      }
      data.forEach((n) => {
        const item = document.createElement("a");
        const link = n.link || "#";
        item.href = (link.startsWith("/") && !link.startsWith("//")) || link === "#" ? link : "#";
        item.className = `notif-item ${n.is_read ? "read" : "unread"}`;
        item.dataset.id = n.id;

        item.addEventListener("click", async (e) => {
          if (
            !item.classList.contains("unread") ||
            e.button !== 0 ||
            e.metaKey || e.ctrlKey || e.shiftKey || e.altKey
          ) return;
          e.preventDefault();
          const destination = item.href;
          try {
            await Cellusys.fetchJSON(`/api/notifications/${n.id}/read`, {
              method: "POST",
            });
            item.classList.remove("unread");
            item.classList.add("read");
            const badge = document.querySelector(".notif-badge");
            if (badge) {
              const remaining = Math.max(0, (Number(badge.textContent) || 0) - 1);
              badge.textContent = String(remaining);
              badge.style.display = remaining ? "" : "none";
            }
          } catch (error) {
            console.error("Could not mark notification read", error);
          }
          window.location.assign(destination);
        });

        const dot = document.createElement("div");
        dot.className = "notif-item-dot";

        const body = document.createElement("div");
        body.className = "notif-item-body";

        const title = document.createElement("div");
        title.className = "notif-item-title";
        title.textContent = n.title || "";

        const msg = document.createElement("div");
        msg.className = "notif-item-msg";
        msg.textContent = n.message || "";

        const time = document.createElement("div");
        time.className = "notif-item-time";
        time.textContent = n.created_at;

        body.append(title, msg, time);
        item.append(dot, body);
        list.appendChild(item);
      });
      list.dataset.loaded = "true";
    } catch (err) {
      console.error("Failed to load notifications", err);
    }
  }
});
