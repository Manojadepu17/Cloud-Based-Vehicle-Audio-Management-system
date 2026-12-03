/* Landing page: animated sound-wave field, word rotator, count-up stats, scroll reveals, live spectrogram. */
(function () {
    "use strict";
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    // nav shadow
    const nav = document.getElementById("lnav");
    const onScroll = () => nav.classList.toggle("scrolled", window.scrollY > 30);
    window.addEventListener("scroll", onScroll, { passive: true }); onScroll();

    // hero waves
    const cv = document.getElementById("heroWave");
    const ctx = cv.getContext("2d");
    let w, h, dpr, t = 0, mouse = 0.5;
    function resize() {
        dpr = Math.min(window.devicePixelRatio || 1, 2);
        w = cv.clientWidth; h = cv.clientHeight;
        cv.width = w * dpr; cv.height = h * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    resize(); window.addEventListener("resize", resize);
    window.addEventListener("mousemove", (e) => { mouse = e.clientX / window.innerWidth; });
    const lines = [
        { c: "34,211,238", a: 0.55, f: 0.0085, s: 0.9, amp: 60, y: 0.62 },
        { c: "99,102,241", a: 0.45, f: 0.011, s: 1.25, amp: 45, y: 0.66 },
        { c: "168,85,247", a: 0.40, f: 0.006, s: 0.7, amp: 75, y: 0.70 },
        { c: "236,72,153", a: 0.22, f: 0.014, s: 1.6, amp: 30, y: 0.74 },
    ];
    function draw() {
        ctx.clearRect(0, 0, w, h);
        lines.forEach((L, i) => {
            ctx.beginPath();
            for (let x = 0; x <= w; x += 6) {
                const env = Math.sin((x / w) * Math.PI);
                const y = h * L.y + Math.sin(x * L.f + t * L.s + i) * L.amp * env * (0.7 + mouse * 0.6)
                    + Math.sin(x * L.f * 2.3 - t * L.s * 1.4) * L.amp * 0.3 * env;
                x === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
            }
            const g = ctx.createLinearGradient(0, 0, w, 0);
            g.addColorStop(0, "rgba(" + L.c + ",0)"); g.addColorStop(0.5, "rgba(" + L.c + "," + L.a + ")"); g.addColorStop(1, "rgba(" + L.c + ",0)");
            ctx.strokeStyle = g; ctx.lineWidth = 2; ctx.stroke();
        });
        // particles
        for (let i = 0; i < 40; i++) {
            const px = ((i * 97.3 + t * 18 * (1 + (i % 3))) % (w + 40)) - 20;
            const py = h * 0.62 + Math.sin(i * 12.7 + t) * 110 * Math.sin((px / w) * Math.PI);
            ctx.fillStyle = "rgba(165,243,252," + (0.15 + (i % 5) * 0.08) + ")";
            ctx.beginPath(); ctx.arc(px, py, 1.2 + (i % 3) * 0.6, 0, 6.3); ctx.fill();
        }
        t += 0.012;
        if (!reduce) requestAnimationFrame(draw);
    }
    draw();

    // word rotator
    const words = ["connected fleets", "city buses", "airport cabs", "logistics trucks", "tour coaches"];
    const rot = document.getElementById("rotator");
    let wi = 0;
    if (!reduce) setInterval(() => {
        rot.classList.add("swap");
        setTimeout(() => { wi = (wi + 1) % words.length; rot.textContent = words[wi]; rot.classList.remove("swap"); }, 350);
    }, 2600);

    // reveal + count-up
    const countUp = (el) => {
        const target = parseFloat(el.dataset.count) || 0, dec = +(el.dataset.dec || 0);
        const start = performance.now(), dur = 1400;
        const step = (now) => {
            const p = Math.min(1, (now - start) / dur), e = 1 - Math.pow(1 - p, 3);
            el.textContent = (target * e).toFixed(dec);
            if (p < 1) requestAnimationFrame(step);
        };
        requestAnimationFrame(step);
    };
    const io = new IntersectionObserver((entries) => entries.forEach((en) => {
        if (!en.isIntersecting) return;
        en.target.classList.add("in");
        en.target.querySelectorAll("[data-count]").forEach(countUp);
        io.unobserve(en.target);
    }), { threshold: 0.15 });
    document.querySelectorAll(".reveal").forEach((el, i) => { el.style.transitionDelay = (i % 4) * 80 + "ms"; io.observe(el); });

    // faux live spectrogram (scrolling columns, a siren sweep appears periodically)
    const sc = document.getElementById("specCanvas");
    if (sc) {
        const s = sc.getContext("2d");
        const W = sc.width, H = sc.height, bins = 40;
        let col = 0;
        const colour = (v) => {
            const r = Math.round(20 + 220 * Math.max(0, v - 0.45) * 1.8), g = Math.round(30 + 180 * v), b = Math.round(80 + 170 * v);
            return "rgb(" + Math.min(255, r) + "," + Math.min(255, g) + "," + Math.min(255, b) + ")";
        };
        setInterval(() => {
            const img = s.getImageData(4, 0, W - 4, H);
            s.putImageData(img, 0, 0);
            const siren = (col % 160) > 60 && (col % 160) < 140;
            const sweep = 0.35 + 0.25 * Math.sin(col * 0.12);
            for (let b = 0; b < bins; b++) {
                const fy = 1 - b / bins;
                let v = Math.random() * 0.25 + (fy > 0.75 ? 0.25 : 0);
                if (siren && Math.abs(fy - sweep) < 0.05) v = 0.95;
                if (siren && Math.abs(fy - sweep * 2) < 0.03) v = Math.max(v, 0.7);
                s.fillStyle = colour(Math.min(1, v));
                s.fillRect(W - 4, (b / bins) * H, 4, H / bins + 1);
            }
            col++;
        }, 50);
    }
})();
