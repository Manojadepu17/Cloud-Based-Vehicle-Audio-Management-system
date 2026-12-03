/* AI Sound Lab: charts + live classification (samples, microphone, upload). */
(function () {
    "use strict";
    const L = window.LAB;
    Chart.defaults.color = "#8a97b1";
    Chart.defaults.borderColor = "rgba(148,163,184,.1)";
    Chart.defaults.font.family = "Inter, system-ui, sans-serif";
    const pretty = (c) => LABELS[c] || c;

    // leaderboard
    new Chart($("#lbChart"), {
        type: "bar",
        data: { labels: L.leaderboard, datasets: [
            { label: "Accuracy", data: L.acc.map((x) => +(x * 100).toFixed(1)), backgroundColor: "rgba(34,211,238,.75)", borderRadius: 6 },
            { label: "Macro F1", data: L.f1.map((x) => +(x * 100).toFixed(1)), backgroundColor: "rgba(168,85,247,.75)", borderRadius: 6 }] },
        options: { indexAxis: "y", responsive: true, maintainAspectRatio: false,
            scales: { x: { min: 40, max: 100, ticks: { callback: (v) => v + "%" } }, y: { ticks: { font: { size: 11 } } } },
            plugins: { legend: { position: "bottom", labels: { boxWidth: 10 } } } }
    });

    // per-class F1
    new Chart($("#f1Chart"), {
        type: "bar",
        data: { labels: L.classes.map(pretty), datasets: [
            { label: "Precision", data: L.classes.map((c) => +(L.perClass[c].precision * 100).toFixed(1)), backgroundColor: "rgba(34,211,238,.7)", borderRadius: 4 },
            { label: "Recall", data: L.classes.map((c) => +(L.perClass[c].recall * 100).toFixed(1)), backgroundColor: "rgba(52,211,153,.7)", borderRadius: 4 },
            { label: "F1", data: L.classes.map((c) => +(L.perClass[c]["f1-score"] * 100).toFixed(1)), backgroundColor: "rgba(168,85,247,.8)", borderRadius: 4 }] },
        options: { responsive: true, maintainAspectRatio: false, scales: { y: { min: 0, max: 100 }, x: { ticks: { font: { size: 10 }, maxRotation: 40 } } },
            plugins: { legend: { position: "bottom", labels: { boxWidth: 10 } } } }
    });

    // training curves
    const h = L.history || {};
    const curves = [];
    if (h.cnn) curves.push({ label: "CNN (log-mel)", data: h.cnn.val_accuracy.map((x) => +(x * 100).toFixed(1)), borderColor: "#22d3ee" });
    if (h.yamnet_head) curves.push({ label: "YAMNet + Deep MLP", data: h.yamnet_head.val_accuracy.map((x) => +(x * 100).toFixed(1)), borderColor: "#a855f7" });
    const maxLen = Math.max(0, ...curves.map((c) => c.data.length));
    new Chart($("#curveChart"), {
        type: "line",
        data: { labels: Array.from({ length: maxLen }, (_, i) => i + 1), datasets: curves.map((c) => Object.assign(c, { pointRadius: 0, borderWidth: 2, tension: 0.3 })) },
        options: { responsive: true, maintainAspectRatio: false, scales: { y: { min: 0, max: 100, ticks: { callback: (v) => v + "%" } }, x: { title: { display: true, text: "epoch" }, ticks: { maxTicksLimit: 10 } } },
            plugins: { legend: { position: "bottom", labels: { boxWidth: 10 } } } }
    });

    // dataset
    new Chart($("#dsChart"), {
        type: "doughnut",
        data: { labels: Object.keys(L.counts).map(pretty), datasets: [{ data: Object.values(L.counts), borderWidth: 0,
            backgroundColor: ["#f43f5e", "#fbbf24", "#94a3b8", "#60a5fa", "#22d3ee", "#ec4899", "#f97316", "#a855f7", "#34d399"] }] },
        options: { responsive: true, maintainAspectRatio: false, cutout: "62%", plugins: { legend: { position: "right", labels: { boxWidth: 10, font: { size: 11 } } } } }
    });

    // ------------------------------------------------------------ inference
    const box = $("#resultBox");
    const sevColor = { critical: "#f43f5e", warning: "#fbbf24", info: "#22d3ee" };
    const ACTION = { audio_ducked: "Vehicle audio was ducked automatically so the driver can hear.",
        security_alert: "Security alert raised on the vehicle and to operations.", operator_notified: "Operator notified.", none: "Logged, no action needed." };

    function show(r, audioSrc) {
        box.classList.remove("hidden");
        const pct = Math.round(r.confidence * 100), col = sevColor[r.policy.severity] || "#22d3ee";
        $("#rRing").textContent = pct + "%";
        $("#rRing").style.background = "conic-gradient(" + col + " " + pct * 3.6 + "deg, #1e293b 0)";
        $("#rRing").style.boxShadow = "inset 0 0 0 8px #0f1729";
        $("#rLabel").textContent = r.policy.label;
        $("#rSev").className = "badge badge-" + r.policy.severity; $("#rSev").textContent = r.policy.severity;
        const act = r.event ? r.event.action : "none";
        const withVehicle = $("#targetVehicle").value;
        $("#rAction").textContent = withVehicle ? ACTION[act] || act : "Pick a vehicle above to run the safety policy on it.";
        $("#rMeta").textContent = r.model + " · " + r.latency_ms + " ms end-to-end" + (r.sample ? " · clip " + r.sample : "");
        $("#rProbs").innerHTML = Object.entries(r.probabilities).map(([k, p], i) =>
            '<div class="prob-row ' + (i === 0 ? "top" : "") + '"><span>' + esc(pretty(k)) + '</span><div class="prob-bar"><i style="width:0%" data-w="' + (p * 100).toFixed(1) + '"></i></div><span class="num">' + (p * 100).toFixed(1) + "%</span></div>").join("");
        $("#rTags").innerHTML = r.audioset_tags.map((t) =>
            '<div class="prob-row"><span>' + esc(t.name) + '</span><div class="prob-bar"><i style="width:0%" data-w="' + (t.score * 100).toFixed(1) + '"></i></div><span class="num">' + (t.score * 100).toFixed(0) + "%</span></div>").join("");
        requestAnimationFrame(() => $$("#resultBox .prob-bar i[data-w]").forEach((el) => { el.style.width = el.dataset.w + "%"; }));
        const a = $("#rAudio");
        if (audioSrc) { a.src = audioSrc; a.classList.remove("hidden"); } else a.classList.add("hidden");
        addHistory(r);
    }
    function addHistory(r) {
        const tb = $("#histTable tbody"); if (!tb) return;
        const e = tb.querySelector(".empty-row"); if (e) e.remove();
        const ev = r.event || {};
        const tr = document.createElement("tr");
        tr.innerHTML = '<td class="num">' + new Date().toLocaleTimeString() + "</td><td>" + esc(r.policy.label) + '</td><td class="num">' + Math.round(r.confidence * 100) +
            "%</td><td>" + esc(ev.vehicle || "-") + '</td><td><span class="badge">' + esc(ev.source || "") + '</span></td><td><span class="badge badge-' + esc(r.policy.severity) + '">' + esc((ev.action || "none").replace(/_/g, " ")) + "</span></td>";
        tb.prepend(tr);
    }
    function busy(on, label) {
        $$(".sample-btn, #micBtn").forEach((b) => { b.disabled = on; });
        if (on) { box.classList.remove("hidden"); $("#rLabel").textContent = label || "Analysing…"; $("#rRing").innerHTML = '<span class="spinner"></span>'; }
    }
    function run(fd, audioSrc) {
        const vid = $("#targetVehicle").value;
        if (vid) fd.append("vehicle_id", vid);
        busy(true);
        return api("/api/ai/classify", fd).then((r) => show(r, audioSrc)).catch((e) => { toast("Analysis failed", e.message, "danger"); $("#rLabel").textContent = "-"; })
            .finally(() => busy(false));
    }

    $$(".sample-btn").forEach((b) => b.addEventListener("click", () => {
        const fd = new FormData(); fd.append("sample", b.dataset.sample);
        run(fd, L.sampleUrl + b.dataset.sample);
    }));
    $("#clipFile").addEventListener("change", (e) => {
        const f = e.target.files[0]; if (!f) return;
        const fd = new FormData(); fd.append("audio", f);
        run(fd, URL.createObjectURL(f));
        e.target.value = "";
    });
    const mic = $("#micBtn");
    mic.addEventListener("click", async () => {
        if (mic.classList.contains("rec")) return;
        try {
            mic.classList.add("rec"); $("#micHint").textContent = "Recording 5 s…";
            const blob = await recordWav(5, (lvl) => { $("#micLevel").style.width = Math.min(100, lvl * 400) + "%"; });
            mic.classList.remove("rec"); $("#micLevel").style.width = "0%"; $("#micHint").textContent = "Analysing your recording…";
            const fd = new FormData(); fd.append("audio", blob, "mic.wav"); fd.append("source", "mic");
            await run(fd, URL.createObjectURL(blob));
            $("#micHint").textContent = "Record again any time";
        } catch (e) {
            mic.classList.remove("rec"); toast("Microphone unavailable", e.message, "warning");
            $("#micHint").textContent = "Allow microphone access in your browser";
        }
    });

    // autopilot
    const ap = $("#autopilot");
    ap.addEventListener("change", () => api("/api/ai/autopilot", { enabled: ap.checked })
        .then((d) => toast(d.enabled ? "Simulation running" : "Simulation stopped", d.enabled ? "Road events will stream from your fleet every ~40 s" : "", d.enabled ? "success" : "info"))
        .catch((e) => { ap.checked = !ap.checked; toast("Failed", e.message, "danger"); }));

    // engine status
    const badge = $("#engineBadge");
    const poll = () => api("/api/ai/status").then((s) => {
        if (s.ready) { badge.className = "badge badge-online"; badge.innerHTML = '<i class="ri-cpu-line"></i> Engine ready'; }
        else if (s.error) { badge.className = "badge badge-red"; badge.textContent = "Engine error"; badge.title = s.error; }
        else setTimeout(poll, 2000);
    }).catch(() => setTimeout(poll, 4000));
    poll();

    if (window.socket) socket.on("detection", (d) => {
        if (d.source !== "simulator" && d.source !== "device") return;
        addHistory({ confidence: d.confidence, policy: { label: d.title, severity: d.severity }, event: d });
    });
})();
