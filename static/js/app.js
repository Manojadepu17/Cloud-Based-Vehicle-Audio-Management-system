/* SonicFleet core client: realtime socket, toasts, activity feed, shared helpers. */
(function () {
    "use strict";

    // ------------------------------------------------------------ helpers
    window.$ = (sel, root) => (root || document).querySelector(sel);
    window.$$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
    window.esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

    window.api = async function (url, body, method) {
        const opts = { method: method || (body === undefined ? "GET" : "POST"), headers: {} };
        if (body instanceof FormData) opts.body = body;
        else if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
        const r = await fetch(url, opts);
        let data = {};
        try { data = await r.json(); } catch (e) { /* non-json */ }
        if (!r.ok) throw new Error(data.error || ("Request failed (" + r.status + ")"));
        return data;
    };

    const ICONS = { success: "ri-checkbox-circle-fill", danger: "ri-error-warning-fill", critical: "ri-alarm-warning-fill",
                    warning: "ri-alert-fill", info: "ri-information-fill", ai: "ri-brain-fill" };
    window.toast = function (title, message, level) {
        level = level || "info";
        const box = document.getElementById("toasts");
        if (!box) return;
        const el = document.createElement("div");
        el.className = "toast " + level;
        el.innerHTML = '<i class="' + (ICONS[level] || ICONS.info) + '"></i><div><b>' + esc(title) + "</b>" + (message ? "<p>" + esc(message) + "</p>" : "") + "</div>";
        box.appendChild(el);
        while (box.children.length > 4) box.firstChild.remove();
        setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, level === "critical" ? 9000 : 5000);
    };

    window.timeAgo = function (iso) {
        const d = new Date(iso);
        const s = Math.max(0, (Date.now() - d.getTime()) / 1000);
        if (s < 45) return "just now";
        if (s < 3600) return Math.round(s / 60) + " min ago";
        if (s < 86400) return Math.round(s / 3600) + " h ago";
        return d.toLocaleDateString(undefined, { day: "2-digit", month: "short" });
    };

    window.LABELS = {
        siren: "Emergency siren", car_horn: "Car horn", engine: "Engine / traffic", train: "Train / rail",
        aircraft: "Aircraft", glass_break: "Glass breaking", alarm_bell: "Alarm / bell",
        cabin_human: "Passenger sounds", ambient: "Ambient / weather"
    };
    window.VEHICLE_ICON = { bus: "ri-bus-2-fill", car: "ri-roadster-fill", truck: "ri-truck-fill", bike: "ri-e-bike-2-fill" };

    // ------------------------------------------------------------ flash + sidebar + clock
    $$(".flash").forEach((el) => setTimeout(() => { el.style.opacity = "0"; setTimeout(() => el.remove(), 300); }, 5000));
    window.toggleSidebar = function () {
        $("#sidebar") && $("#sidebar").classList.toggle("open");
        $("#sidebarBackdrop") && $("#sidebarBackdrop").classList.toggle("open");
    };
    window.closeModal = (id) => document.getElementById(id).classList.add("hidden");
    window.openModal = (id) => document.getElementById(id).classList.remove("hidden");
    const clock = $("#clock");
    if (clock) {
        const tick = () => { clock.textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }); };
        tick(); setInterval(tick, 1000);
    }

    // ------------------------------------------------------------ realtime
    if (!window.APP || !window.APP.user || typeof io === "undefined") return;

    const socket = io({ transports: ["websocket", "polling"] });
    window.socket = socket;
    const chip = $("#liveChip"), liveText = $("#liveText");
    const setLive = (on, txt) => { if (!chip) return; chip.classList.toggle("off", !on); liveText.textContent = txt; };
    socket.on("connect", () => setLive(true, "Live"));
    socket.on("disconnect", () => setLive(false, "Reconnecting"));
    socket.on("connect_error", () => setLive(false, "Offline"));

    socket.on("toast", (d) => toast(d.title, d.message, d.level));

    let alertCount = 0;
    socket.on("alert", (d) => {
        toast("Emergency broadcast: " + d.title, d.message + " - delivered to " + d.delivered + "/" + d.targets + " head units", "critical");
        alertCount++;
        const pill = $("#navAlertPill");
        if (pill) { pill.textContent = alertCount; pill.classList.remove("hidden"); }
    });
    socket.on("alert_ack", (d) => toast("Alert acknowledged", d.vehicle + " confirmed the emergency broadcast", "success"));
    socket.on("device_presence", (d) => toast(d.online ? "Head unit connected" : "Head unit disconnected", d.name, d.online ? "success" : "warning"));
    socket.on("detection", (d) => {
        if (d.severity === "info") return;
        const where = d.vehicle ? " · " + d.vehicle : "";
        const act = d.action === "audio_ducked" ? " - audio auto-ducked" : d.action === "security_alert" ? " - security alert raised" : "";
        toast("AI: " + d.title + where, Math.round(d.confidence * 100) + "% confidence" + act, d.severity === "critical" ? "critical" : "ai");
    });

    // live activity feed (any page that has #activityFeed)
    const FEED_ICON = { playback: "ri-play-circle-line", alert: "ri-alarm-warning-line", ai: "ri-brain-line", system: "ri-settings-3-line", info: "ri-information-line" };
    window.pushFeed = function (d) {
        const feed = $("#activityFeed");
        if (!feed) return;
        const empty = feed.querySelector(".empty-msg");
        if (empty) empty.remove();
        const el = document.createElement("div");
        el.className = "feed-item";
        el.innerHTML = '<div class="feed-icon ' + esc(d.kind) + '"><i class="' + (FEED_ICON[d.kind] || FEED_ICON.info) + '"></i></div>' +
            '<div><div class="feed-text">' + esc(d.action) + '</div><div class="feed-time" data-ts="' + esc(d.time) + '">' + timeAgo(d.time) + "</div></div>";
        feed.prepend(el);
        while (feed.children.length > 30) feed.lastChild.remove();
    };
    socket.on("activity", pushFeed);
    setInterval(() => $$(".feed-time[data-ts]").forEach((el) => { el.textContent = timeAgo(el.dataset.ts); }), 30000);
})();
