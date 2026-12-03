/* Animated equaliser backdrop for the sign-in screens. */
(function () {
    const cv = document.getElementById("authWave");
    if (!cv) return;
    const ctx = cv.getContext("2d");
    let w, h, t = 0;
    function resize() { w = cv.width = cv.clientWidth; h = cv.height = cv.clientHeight; }
    resize(); window.addEventListener("resize", resize);
    (function frame() {
        ctx.clearRect(0, 0, w, h);
        const bars = 64, bw = w / bars;
        for (let i = 0; i < bars; i++) {
            const v = (Math.sin(i * 0.35 + t) * 0.5 + 0.5) * (Math.sin(i * 0.11 - t * 0.7) * 0.5 + 0.5);
            const bh = 20 + v * h * 0.35;
            const g = ctx.createLinearGradient(0, h - bh, 0, h);
            g.addColorStop(0, "rgba(168,85,247,0.55)"); g.addColorStop(1, "rgba(34,211,238,0.05)");
            ctx.fillStyle = g;
            ctx.fillRect(i * bw + 2, h - bh, bw - 4, bh);
        }
        t += 0.03;
        requestAnimationFrame(frame);
    })();
})();
