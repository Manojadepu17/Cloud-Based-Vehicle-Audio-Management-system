/* Command Center: live map, fleet controls, noise chart, detections. */
(function () {
    "use strict";
    const D = window.DASH;
    const state = {};            // vehicle id -> latest payload
    D.fleet.forEach((v) => { state[v.id] = v; });
    let filter = "all";

    // ------------------------------------------------------------ map
    const map = L.map("map", { zoomControl: true, attributionControl: true }).setView(D.center, 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19, className: "dark-tiles",
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
    }).addTo(map);
    D.routes.forEach((pts) => {
        const ll = pts.map((p) => [p[0], p[1]]);
        ll.push(ll[0]);
        L.polyline(ll, { color: "#6366f1", weight: 3, opacity: 0.25, dashArray: "6 8" }).addTo(map);
    });

    const markers = {};
    const isPlaying = (v) => v.now_playing && v.now_playing !== "Nothing";
    function markerHtml(v) {
        const cls = ["veh-marker", v.status, isPlaying(v) ? "playing" : "", v.ducked ? "ducked" : ""].join(" ");
        return '<div class="' + cls + '"><div class="halo"></div><div class="pin"><i class="' + (VEHICLE_ICON[v.type] || VEHICLE_ICON.car) +
            '"></i></div><div class="lbl">' + esc(v.name) + "</div></div>";
    }
    function popupHtml(v) {
        return "<b>" + esc(v.name) + "</b> <span class='muted'>" + esc(v.registration_no) + "</span><br>" +
            "Driver: " + esc(v.driver || "-") + "<br>Route: " + esc(v.route || "-") + "<br>" +
            "Near: " + esc(v.place || v.location) + "<br>" +
            "Speed: <b>" + Math.round(v.speed || 0) + " km/h</b> · Cabin: " + (v.cabin_db || "-") + " dB<br>" +
            "Playing: " + esc(v.now_playing) + " @ " + v.volume + "%<br>" +
            "LTE: " + (v.signal || 0) + "% · " + (v.device_online ? "<span style='color:#34d399'>head unit online</span>" : "<span class='muted'>head unit offline</span>");
    }
    function visible(v) {
        return filter === "all" || (filter === "online" && v.status === "online") || (filter === "playing" && isPlaying(v));
    }
    function renderMarker(v) {
        if (v.lat == null || v.lng == null) return;
        let m = markers[v.id];
        const icon = L.divIcon({ html: markerHtml(v), className: "", iconSize: [34, 34], iconAnchor: [17, 17] });
        if (!m) {
            m = markers[v.id] = L.marker([v.lat, v.lng], { icon: icon }).bindPopup(popupHtml(v));
        } else {
            m.setLatLng([v.lat, v.lng]);
            m.setIcon(icon);
            if (m.isPopupOpen()) m.setPopupContent(popupHtml(v)); else m.getPopup().setContent(popupHtml(v));
        }
        if (visible(v)) { if (!map.hasLayer(m)) m.addTo(map); } else if (map.hasLayer(m)) map.removeLayer(m);
    }
    D.fleet.forEach(renderMarker);
    const pts = D.fleet.filter((v) => v.lat != null).map((v) => [v.lat, v.lng]);
    if (pts.length > 1) map.fitBounds(pts, { padding: [40, 40], maxZoom: 13 });

    $$("#mapFilter button").forEach((b) => b.addEventListener("click", () => {
        $$("#mapFilter button").forEach((x) => x.classList.remove("on"));
        b.classList.add("on");
        filter = b.dataset.f;
        Object.values(state).forEach(renderMarker);
    }));

    // ------------------------------------------------------------ fleet rows
    function renderRow(v) {
        const row = $('.fleet-row[data-vid="' + v.id + '"]');
        if (!row) return;
        $(".status-dot", row).className = "status-dot " + v.status;
        $(".v-speed", row).textContent = Math.round(v.speed || 0);
        if (v.place) $(".v-place", row).textContent = v.place;
        $(".v-np", row).textContent = v.ducked ? v.now_playing + " (ducked)" : v.now_playing;
        $(".eq", row).classList.toggle("paused", !isPlaying(v));
        $(".dev-badge", row).classList.toggle("hidden", !v.device_online);
        const slider = $(".volume-slider", row);
        if (document.activeElement !== slider) { slider.value = v.volume; $(".vol-val", row).textContent = v.volume; }
    }

    // ------------------------------------------------------------ noise chart
    const palette = ["#22d3ee", "#a855f7", "#34d399", "#fbbf24", "#f43f5e", "#60a5fa", "#ec4899", "#94a3b8"];
    Chart.defaults.color = "#8a97b1";
    Chart.defaults.borderColor = "rgba(148,163,184,.1)";
    Chart.defaults.font.family = "Inter, system-ui, sans-serif";
    const ids = D.fleet.map((v) => v.id);
    const noise = new Chart($("#noiseChart"), {
        type: "line",
        data: { labels: [], datasets: D.fleet.map((v, i) => ({ label: v.name, data: [], borderColor: palette[i % palette.length], backgroundColor: "transparent", borderWidth: 2, pointRadius: 0, tension: 0.35 })) },
        options: {
            responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
            scales: { y: { suggestedMin: 40, suggestedMax: 85, ticks: { callback: (v) => v + " dB" } }, x: { ticks: { maxTicksLimit: 6 } } },
            plugins: { legend: { position: "bottom", labels: { boxWidth: 10, boxHeight: 10, usePointStyle: true } } }
        }
    });

    // ------------------------------------------------------------ realtime
    const socket = window.socket;
    if (socket) {
        socket.on("telemetry", (msg) => {
            let moving = 0, online = 0, dev = 0, noiseSum = 0, noiseN = 0;
            msg.vehicles.forEach((v) => {
                state[v.id] = Object.assign(state[v.id] || {}, v);
                renderMarker(state[v.id]);
                renderRow(state[v.id]);
                if (v.status === "online") online++;
                if (v.speed > 3) { moving++; noiseSum += v.cabin_db; noiseN++; }
                if (v.device_online) dev++;
            });
            $("#kOnline").textContent = online;
            $("#kMoving").textContent = moving;
            $("#kDevices").textContent = dev;
            $("#kNoise").textContent = noiseN ? (noiseSum / noiseN).toFixed(1) : "-";

            noise.data.labels.push(new Date(msg.ts).toLocaleTimeString([], { minute: "2-digit", second: "2-digit" }));
            ids.forEach((id, i) => {
                const v = msg.vehicles.find((x) => x.id === id);
                noise.data.datasets[i].data.push(v ? v.cabin_db : null);
            });
            if (noise.data.labels.length > 60) { noise.data.labels.shift(); noise.data.datasets.forEach((d) => d.data.shift()); }
            noise.update("none");
        });

        socket.on("vehicle_update", (v) => {
            state[v.id] = Object.assign(state[v.id] || {}, v);
            renderMarker(state[v.id]);
            renderRow(state[v.id]);
        });

        socket.on("activity", (d) => {
            if (d.kind === "playback" && /^(Playing|Scheduled)/.test(d.action)) $("#kPlays").textContent = (+$("#kPlays").textContent || 0) + 1;
        });
        socket.on("alert", () => { $("#kAlerts").textContent = (+$("#kAlerts").textContent || 0) + 1; });

        socket.on("detection", (d) => {
            $("#kDet").textContent = (+$("#kDet").textContent || 0) + 1;
            const feed = $("#detFeed");
            const empty = feed.querySelector(".empty-msg");
            if (empty) empty.remove();
            const el = document.createElement("div");
            el.className = "feed-item";
            el.innerHTML = '<div class="feed-icon ' + (d.severity === "critical" ? "alert" : "ai") + '"><i class="ri-radar-line"></i></div>' +
                '<div style="flex:1"><div class="feed-text"><b>' + esc(LABELS[d.label] || d.label) + "</b> · " + Math.round(d.confidence * 100) + "%" + (d.vehicle ? " · " + esc(d.vehicle) : "") + "</div>" +
                '<div class="feed-time">' + esc(d.action.replace(/_/g, " ")) + " · " + d.latency_ms + " ms inference</div></div>" +
                '<span class="badge badge-' + esc(d.severity) + '">' + esc(d.severity) + "</span>";
            feed.prepend(el);
            while (feed.children.length > 8) feed.lastChild.remove();
            if (d.lat != null && d.severity !== "info") {
                const color = d.severity === "critical" ? "#f43f5e" : "#fbbf24";
                const c = L.circle([d.lat, d.lng], { radius: 260, color: color, weight: 2, fillColor: color, fillOpacity: 0.25 }).addTo(map)
                    .bindTooltip((LABELS[d.label] || d.label) + (d.vehicle ? " · " + d.vehicle : ""), { permanent: false });
                let r = 260;
                const grow = setInterval(() => { r += 40; c.setRadius(r); c.setStyle({ fillOpacity: Math.max(0, 0.25 - (r - 260) / 3000) }); }, 120);
                setTimeout(() => { clearInterval(grow); map.removeLayer(c); }, 8000);
                if (d.vehicle_id && markers[d.vehicle_id]) markers[d.vehicle_id].openPopup();
            }
        });
    }

    // ------------------------------------------------------------ controls
    let volTimer = {};
    $$(".volume-slider").forEach((s) => s.addEventListener("input", function () {
        const vid = this.dataset.vid, val = +this.value;
        this.parentElement.querySelector(".vol-val").textContent = val;
        clearTimeout(volTimer[vid]);
        volTimer[vid] = setTimeout(() => api("/vehicles/" + vid + "/volume", { volume: val }).catch((e) => toast("Volume", e.message, "danger")), 150);
    }));
    $$(".stop-btn").forEach((b) => b.addEventListener("click", () => {
        api("/api/vehicles/" + b.dataset.vid + "/stop", {}).then(() => toast("Stopped", state[b.dataset.vid].name, "info")).catch((e) => toast("Stop failed", e.message, "danger"));
    }));

    let playVid = null;
    window.openPlay = function (vid, name) { playVid = vid; $("#playVehicleName").textContent = name; openModal("playModal"); };
    const pc = $("#playConfirm");
    if (pc) pc.addEventListener("click", () => {
        api("/api/vehicles/" + playVid + "/play", { file_id: +$("#playTrack").value })
            .then((d) => { closeModal("playModal"); toast("Now playing", d.track + (d.device_online ? "" : " - head unit offline, it will start when it reconnects"), "success"); })
            .catch((e) => toast("Cannot play", e.message, "danger"));
    });
    const bc = $("#bcConfirm");
    if (bc) bc.addEventListener("click", () => {
        api("/api/fleet/play", { file_id: +$("#bcTrack").value })
            .then((d) => { closeModal("broadcastModal"); toast("Broadcast started", "Playing on " + d.vehicles + " vehicles", "success"); })
            .catch((e) => toast("Broadcast failed", e.message, "danger"));
    });
})();
