/*
 * The task-grid lighting adapts SpotlightCard by David Haz, React Bits.
 * Source: https://github.com/DavidHDev/react-bits/tree/5427a690fb5f489113f83cbfbde0f29e7f345e0c/src/content/Components/SpotlightCard
 * See react-bits-LICENSE.txt for the copyright and permission notice.
 */

function attachTaskSpotlights(grid) {
  const motion = matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)");
  const cards = [...grid.querySelectorAll(".task-card")].map(card => ({
    card, x: 0, y: 0, presence: 0,
  }));
  let pointer = null;
  let frame = 0;
  let lastTime = 0;

  // Adapted from SpotlightCard's distance-based proximity, smoothing and fade.
  // One grid listener and a single, on-demand frame paint all six surfaces.
  function paint(now) {
    frame = 0;
    const dt = Math.max(0.001, Math.min(0.05, (now - lastTime) / 1000));
    lastTime = now;
    const follow = 1 - Math.exp(-dt / 0.07);
    let settling = false;

    for (const state of cards) {
      let target = 0;
      let x = state.x;
      let y = state.y;
      if (pointer) {
        const rect = state.card.getBoundingClientRect();
        x = pointer.x - rect.left;
        y = pointer.y - rect.top;
        const gap = Math.hypot(Math.max(0, -x, x - rect.width), Math.max(0, -y, y - rect.height));
        target = Math.max(0, 1 - gap / 60) ** 2;
      }
      if (!state.presence && !target) continue;
      const tracking = state.presence > 0.02 ? follow : 1;
      state.x += (x - state.x) * tracking;
      state.y += (y - state.y) * tracking;
      state.presence += (target - state.presence) * (1 - Math.exp(-dt / (target > state.presence ? 0.1 : 0.24)));
      if (Math.abs(target - state.presence) < 0.002) state.presence = target;
      state.card.style.setProperty("--spot-x", state.x.toFixed(1) + "px");
      state.card.style.setProperty("--spot-y", state.y.toFixed(1) + "px");
      state.card.style.setProperty("--spot-presence", state.presence.toFixed(3));
      settling ||= state.presence !== target ||
        (target > 0 && (Math.abs(x - state.x) > 0.1 || Math.abs(y - state.y) > 0.1));
    }
    if (settling) frame = requestAnimationFrame(paint);
  }

  function wake() {
    if (frame) return;
    lastTime = performance.now();
    frame = requestAnimationFrame(paint);
  }

  function clearPointer() {
    if (!pointer) return;
    pointer = null;
    wake();
  }

  grid.addEventListener("pointermove", event => {
    if (!motion.matches || event.pointerType === "touch") return;
    pointer = { x: event.clientX, y: event.clientY };
    wake();
  });
  grid.addEventListener("pointerleave", clearPointer);
  grid.addEventListener("pointercancel", clearPointer);
  window.addEventListener("blur", clearPointer);
  motion.addEventListener("change", clearPointer);
}

const toolGrid = document.querySelector("#empty .task-grid");
if (toolGrid && document.documentElement.dataset.edition === "react-bits") {
  attachTaskSpotlights(toolGrid);
}
