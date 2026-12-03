/* In-vehicle head unit client: obeys cloud commands over WebSocket, reports state back. */
(function () {
    "use strict";
    const $ = (s) => document.querySelector(s);
    const D = window.DEVICE;
    const player = $("#player"), cabin = $("#cabin");
    let volume = D.volume, duckUntil = 0, duckTimer = null, emergency = null, speakTimer = null, actx = null, analyser = null;
    let current = null; // {track, file_id, category, url, source}

    const fmt = (s) => { s = Math.max(0, Math.floor(s || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
    const log = (msg) => {
        const el = document.createElement("div");
        el.innerHTML = "<span>" + new Date().toLocaleTimeString([], { hour12: false }) + "</span> " + msg.replace(/</g, "&lt;");
        $("#huLog").prepend(el);
        while ($("#huLog").children.length > 40) $("#huLog").lastChild.remove();
    };
    setInterval(() => { $("#huClock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }, 1000);

    // ------------------------------------------------------------ audio
    function effectiveVolume() {
        let v = volume / 100;
        if (Date.now() < duckUntil) v = Math.min(v, 0.15);
        if (emergency) v = 0;
        return v;
    }
    function applyVolume() {
        player.volume = effectiveVolume();
        $("#huVolBar").style.width = volume + "%";
        $("#huVol").textContent = volume + "%";
    }
    function setArt(cat) {
        const art = $("#huArt");
        art.className = "hu-art " + (cat || "idle");
        $("#huArtIcon").className = { music: "ri-music-2-fill", announcement: "ri-megaphone-fill", emergency: "ri-alarm-warning-fill" }[cat] || "ri-music-2-fill";
        $("#huCat").textContent = cat || "idle";
        $("#huCat").className = "badge badge-" + (cat || "general");
    }
    function play(cmd) {
        current = cmd;
        $("#huTrack").textContent = cmd.track;
        $("#huSource").textContent = cmd.source === "schedule" ? "Started by the scheduler" : "Pushed from the fleet console";
        setArt(cmd.category || "music");
        player.src = cmd.url;
        applyVolume();
        player.play().catch((e) => log("autoplay blocked: " + e.message));
    }
    function stop() {
        player.pause(); player.removeAttribute("src"); player.load();
        current = null;
        $("#huTrack").textContent = "Nothing playing";
        $("#huSource").textContent = "Waiting for the next command";
        setArt(null);
        $("#huBar").style.width = "0%"; $("#huPos").textContent = "0:00"; $("#huDur").textContent = "0:00";
    }
    player.addEventListener("timeupdate", () => {
        if (!player.duration) return;
        $("#huBar").style.width = (100 * player.currentTime / player.duration) + "%";
        $("#huPos").textContent = fmt(player.currentTime); $("#huDur").textContent = fmt(player.duration);
    });
    player.addEventListener("ended", () => { log("track finished"); report(true); stop(); });

    function duck(seconds, reason) {
        duckUntil = Date.now() + seconds * 1000;
        applyVolume();
        $("#huDuck").classList.remove("hidden");
        $("#huDuckText").textContent = reason + ": audio ducked for " + seconds + " s";
        $("#frame").classList.add("ducked");
        clearTimeout(duckTimer);
        duckTimer = setTimeout(() => { $("#huDuck").classList.add("hidden"); $("#frame").classList.remove("ducked"); applyVolume(); log("audio restored"); }, seconds * 1000);
    }

    // alarm tone + speech
    function alarm(times) {
        if (!actx) return;
        for (let i = 0; i < times; i++) {
            const o = actx.createOscillator(), g = actx.createGain(), t = actx.currentTime + i * 0.9;
            o.type = "sawtooth"; o.frequency.setValueAtTime(700, t); o.frequency.linearRampToValueAtTime(1300, t + 0.45); o.frequency.linearRampToValueAtTime(700, t + 0.9);
            g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(0.18, t + 0.05); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.88);
            o.connect(g); g.connect(actx.destination); o.start(t); o.stop(t + 0.9);
        }
    }
    function speak(text) {
        if (!("speechSynthesis" in window)) return;
        speechSynthesis.cancel();
        const u = new SpeechSynthesisUtterance(text);
        u.rate = 0.95; u.pitch = 1; u.volume = 1;
        speechSynthesis.speak(u);
    }
    function showEmergency(cmd) {
        emergency = cmd;
        applyVolume();
        $("#emgTitle").textContent = cmd.title; $("#emgMsg").textContent = cmd.message;
        $("#emgSev").textContent = cmd.severity || "high";
        $("#emg").classList.remove("hidden");
        const announce = () => { alarm(2); setTimeout(() => speak("Attention. " + cmd.title + ". " + cmd.message), 1900); };
        announce();
        clearInterval(speakTimer);
        speakTimer = setInterval(announce, 15000);
    }
    function clearEmergency() {
        clearInterval(speakTimer);
        if ("speechSynthesis" in window) speechSynthesis.cancel();
        emergency = null;
        $("#emg").classList.add("hidden");
        applyVolume();
    }
    $("#emgAck").addEventListener("click", () => {
        if (emergency) { socket.emit("device_ack", { alert_id: emergency.alert_id }); log("driver acknowledged alert #" + emergency.alert_id); }
        clearEmergency();
    });

    // visualiser
    function viz() {
        const cv = $("#viz"), ctx = cv.getContext("2d");
        const data = new Uint8Array(analyser.frequencyBinCount);
        (function frame() {
            cv.width = cv.clientWidth; cv.height = cv.clientHeight;
            analyser.getByteFrequencyData(data);
            const n = 32, bw = cv.width / n;
            for (let i = 0; i < n; i++) {
                const v = data[Math.floor(i * data.length / n / 1.5)] / 255;
                const h = v * cv.height * 0.9;
                ctx.fillStyle = "rgba(255,255,255," + (0.25 + v * 0.5) + ")";
                ctx.fillRect(i * bw + 2, cv.height - h, bw - 4, h);
            }
            requestAnimationFrame(frame);
        })();
    }

    // ------------------------------------------------------------ socket
    let socket;
    function connect() {
        socket = io({ auth: { device_token: D.token }, transports: ["websocket", "polling"] });
        const chip = $("#huConn");
        socket.on("connect", () => { chip.classList.remove("off"); chip.lastElementChild.textContent = "Cloud connected"; log("connected to fleet cloud"); });
        socket.on("disconnect", () => { chip.classList.add("off"); chip.lastElementChild.textContent = "Reconnecting"; log("connection lost"); });
        socket.on("connect_error", () => { chip.classList.add("off"); chip.lastElementChild.textContent = "Offline"; });
        socket.on("command", (cmd) => {
            log("cmd " + cmd.type + (cmd.track ? " · " + cmd.track : "") + (cmd.volume != null ? " · vol " + cmd.volume : ""));
            switch (cmd.type) {
                case "sync":
                    volume = cmd.volume; applyVolume();
                    if (cmd.url && !current) play({ track: cmd.track, url: cmd.url, file_id: cmd.file_id, category: "music", source: "sync" });
                    break;
                case "play": if (cmd.volume != null) volume = cmd.volume; play(cmd); break;
                case "stop": stop(); break;
                case "volume": volume = cmd.volume; applyVolume(); break;
                case "duck": duck(cmd.seconds || 12, cmd.reason || "Siren detected"); alarm(1); break;
                case "security": alarm(3); speak("Security alert. " + (cmd.reason || "Possible break-in detected.")); log("SECURITY: " + cmd.reason); break;
                case "emergency": showEmergency(cmd); break;
                case "all_clear": if (emergency && emergency.alert_id === cmd.alert_id) { clearEmergency(); speak("All clear. Normal service resumes."); } break;
                case "status": if (cmd.status !== "online") { stop(); $("#huTrack").textContent = "Vehicle " + cmd.status; } break;
            }
            report();
        });
    }
    function report(ended) {
        if (!socket || !socket.connected) return;
        socket.emit("device_state", { playing: !!current && !player.paused, track: current ? current.track : null,
            position: player.currentTime || 0, duration: player.duration || 0, volume: volume, ended: !!ended });
    }
    setInterval(() => report(false), 5000);

    // ------------------------------------------------------------ cabin mic (edge -> cloud AI)
    function showResult(r) {
        const box = $("#huResult");
        box.classList.remove("hidden");
        const c = Math.round(r.confidence * 100);
        box.innerHTML = "<b>" + r.policy.label + "</b> · " + c + "% · " + r.latency_ms + " ms<br><span class='muted'>" +
            ({ audio_ducked: "Audio ducked automatically", security_alert: "Security alert raised", operator_notified: "Operator notified", none: "No action needed" }[r.event.action] || r.event.action) + "</span>";
        log("AI: " + r.label + " (" + c + "%)");
    }
    document.querySelectorAll(".hu-chip").forEach((b) => b.addEventListener("click", async () => {
        document.querySelectorAll(".hu-chip").forEach((x) => { x.disabled = true; });
        cabin.src = "/device/" + D.token + "/sample/" + b.dataset.sample; cabin.volume = 0.8; cabin.play().catch(() => {});
        const fd = new FormData(); fd.append("sample", b.dataset.sample);
        try {
            const r = await fetch("/device/" + D.token + "/detect", { method: "POST", body: fd }).then((x) => x.json());
            if (r.error) throw new Error(r.error);
            showResult(r);
        } catch (e) { log("AI error: " + e.message); }
        document.querySelectorAll(".hu-chip").forEach((x) => { x.disabled = false; });
    }));
    $("#huMic").addEventListener("click", async () => {
        const b = $("#huMic");
        b.disabled = true; b.innerHTML = '<span class="spinner"></span> Listening 5 s…';
        try {
            const blob = await recordWav(5);
            b.innerHTML = '<span class="spinner"></span> Classifying…';
            const fd = new FormData(); fd.append("audio", blob, "cabin.wav");
            const r = await fetch("/device/" + D.token + "/detect", { method: "POST", body: fd }).then((x) => x.json());
            if (r.error) throw new Error(r.error);
            showResult(r);
        } catch (e) { log("mic error: " + e.message); }
        b.disabled = false; b.innerHTML = '<i class="ri-mic-fill"></i> Listen with real mic (5 s)';
    });

    // ------------------------------------------------------------ power on
    $("#startBtn").addEventListener("click", () => {
        try {
            actx = new (window.AudioContext || window.webkitAudioContext)();
            const src = actx.createMediaElementSource(player);
            analyser = actx.createAnalyser(); analyser.fftSize = 256;
            src.connect(analyser); analyser.connect(actx.destination);
            viz();
        } catch (e) { log("visualiser unavailable"); }
        $("#startOverlay").remove();
        applyVolume();
        setArt(null);
        $("#huTrack").textContent = "Nothing playing";
        connect();
    });
})();
