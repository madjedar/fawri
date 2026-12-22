(function () {
  if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    return;
  }

  const root = document.documentElement;
  let rafId = 0;
  let targetX = window.innerWidth * 0.5;
  let targetY = window.innerHeight * 0.4;
  let curX = targetX;
  let curY = targetY;

  // Smooth spring-lerped global cursor spotlight following pointer
  function tickLight() {
    curX += (targetX - curX) * 0.16;
    curY += (targetY - curY) * 0.16;
    root.style.setProperty("--mx", `${curX.toFixed(1)}px`);
    root.style.setProperty("--my", `${curY.toFixed(1)}px`);
    if (Math.abs(targetX - curX) > 0.3 || Math.abs(targetY - curY) > 0.3) {
      rafId = requestAnimationFrame(tickLight);
    } else {
      rafId = 0;
    }
  }

  window.addEventListener(
    "pointermove",
    (e) => {
      targetX = e.clientX;
      targetY = e.clientY;
      if (!rafId) rafId = requestAnimationFrame(tickLight);
    },
    { passive: true }
  );

  // Subtle GPU-composited 3D perspective tilt on interactive glass cards & buttons
  const TILT_SELECTOR = ".quick-card, .msg-assistant, .history-item, .bar-row";
  document.addEventListener(
    "pointermove",
    (e) => {
      const card = e.target.closest ? e.target.closest(TILT_SELECTOR) : null;
      if (!card) return;
      const rect = card.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const px = (e.clientX - rect.left) / rect.width;
      const py = (e.clientY - rect.top) / rect.height;
      const isBar = card.classList.contains("bar-row");
      const maxDeg = isBar ? 3.5 : card.classList.contains("quick-card") ? 10 : 3.2;
      const rx = ((0.5 - py) * 2 * maxDeg).toFixed(2);
      const ry = ((px - 0.5) * 2 * maxDeg).toFixed(2);
      card.style.setProperty("--lx", `${(px * 100).toFixed(1)}%`);
      card.style.setProperty("--ly", `${(py * 100).toFixed(1)}%`);
      card.style.transform = `perspective(900px) rotateX(${rx}deg) rotateY(${ry}deg) translateZ(${isBar ? 2 : 6}px)`;
      card.classList.add("is-tilting");
    },
    { passive: true }
  );

  document.addEventListener(
    "pointerout",
    (e) => {
      const card = e.target.closest ? e.target.closest(TILT_SELECTOR) : null;
      if (!card) return;
      if (e.relatedTarget && card.contains(e.relatedTarget)) return;
      card.style.transform = "";
      card.classList.remove("is-tilting");
    },
    { passive: true }
  );

  // Luminous frost-ice click light ripple + expanding halo anywhere you click!
  document.addEventListener(
    "pointerdown",
    (e) => {
      // 1) Floating ambient light burst at exact click coordinates
      const burst = document.createElement("span");
      burst.className = "fx-click-burst";
      burst.style.left = `${e.clientX}px`;
      burst.style.top = `${e.clientY}px`;
      document.body.appendChild(burst);
      setTimeout(() => burst.remove(), 680);

      // 2) Inner glossy light wave on buttons / cards / pills
      const btn = e.target.closest
        ? e.target.closest(".btn, .quick-card, .icon-btn, .drawer-tab, .composer, .bar-row")
        : null;
      if (btn) {
        const rect = btn.getBoundingClientRect();
        const wave = document.createElement("span");
        wave.className = "fx-ripple";
        const size = Math.max(rect.width, rect.height) * 1.45;
        wave.style.width = `${size}px`;
        wave.style.height = `${size}px`;
        wave.style.left = `${e.clientX - rect.left - size / 2}px`;
        wave.style.top = `${e.clientY - rect.top - size / 2}px`;
        btn.classList.add("fx-host");
        btn.appendChild(wave);
        setTimeout(() => wave.remove(), 620);
      }
    },
    { passive: true }
  );

  // Initial gentle spotlight center
  root.style.setProperty("--mx", `${curX.toFixed(1)}px`);
  root.style.setProperty("--my", `${curY.toFixed(1)}px`);
})();
