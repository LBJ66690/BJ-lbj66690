function prepareLandscape() {
  const poster = document.querySelector(".auth-landscape");
  const hero = document.querySelector(".landscape");
  const brand = document.querySelector(".sidebar .brand");
  if (!poster || !hero || !brand) return;

  // The poster uses the workbench's own brand and introductory text. It is
  // decorative, so the sign-in form remains the accessible page heading.
  const mark = brand.querySelector(".brand-mark").cloneNode(true);
  const wordmark = document.createElement("div");
  wordmark.className = "poster-brand";
  wordmark.append(mark, brand.querySelector("h1").textContent);
  const caption = document.createElement("div");
  caption.className = "poster-caption";
  caption.textContent = hero.querySelector("h2").textContent;
  poster.append(wordmark, caption);

  for (const landscape of [poster, hero]) {
    const photo = document.createElement("div");
    photo.className = "panorama-photo";
    photo.setAttribute("aria-hidden", "true");
    const fold = document.createElement("div");
    fold.className = "scroll-fold";
    fold.setAttribute("aria-hidden", "true");
    landscape.prepend(photo, fold);
  }
}

function mountMotion(gsap) {
  const media = gsap.matchMedia();
  media.add("(prefers-reduced-motion: no-preference)", () => {
    const auth = document.getElementById("auth");
    const app = document.getElementById("app");
    const empty = document.getElementById("empty");
    const trip = document.getElementById("trip-view");
    const log = document.getElementById("log");
    const active = new Map();

    function stop(channel) {
      active.get(channel)?.revert();
      active.delete(channel);
    }

    function sequence(channel) {
      stop(channel);
      const timeline = gsap.timeline({
        defaults: { duration: 0.42, ease: "power2.out" },
      });
      active.set(channel, timeline);
      return timeline;
    }

    function panorama(timeline, scene) {
      const photo = scene.querySelector(".panorama-photo");
      const fold = scene.querySelector(".scroll-fold");
      if (!photo || !fold) return;
      timeline.addLabel("unroll", 0)
        .from(photo, { scale: 1.055, xPercent: 1.6, duration: 1.05, ease: "power2.out" }, "unroll")
        .fromTo(fold, { scaleX: 1 }, { scaleX: 0, duration: 0.67, ease: "power3.inOut" }, "unroll");
    }

    function showSurface() {
      const timeline = sequence("surface");
      if (auth && !auth.hidden) {
        panorama(timeline, auth);
        timeline.from(auth.querySelector(".poster-caption"), { x: -15, opacity: 0 }, 0.11)
          .from(auth.querySelectorAll("#auth-title, .auth-card > .hint, .auth-card > label, .auth-actions"),
            { y: 12, opacity: 0, stagger: 0.045 }, 0.08);
      } else if (app && !app.hidden && empty && !empty.hidden) {
        panorama(timeline, empty);
        timeline.from(empty.querySelector(".hero-copy"), { x: -14, opacity: 0 }, 0.12)
          .from(empty.querySelectorAll(".task-card"), { x: -7, opacity: 0.5, stagger: 0.035 }, 0.17);
      } else if (app && !app.hidden && log?.lastElementChild) {
        timeline.from(log.lastElementChild, { y: 8, opacity: 0.65, duration: 0.32 });
      }
    }

    function showTask(dialog) {
      stop("task");
      if (!dialog.open) return;
      const form = dialog.querySelector(".task-form");
      if (!form) return;
      sequence("task")
        .from(form, { y: 7, opacity: 0.75, duration: 0.24 }, 0)
        .from(form.querySelector(".task-panel-head h2"), { x: -10, duration: 0.34 }, 0.04);
    }

    const observer = new MutationObserver(changes => {
      let changedSurface = false;
      for (const change of changes) {
        if (change.type === "childList") {
          for (const node of change.addedNodes) {
            if (node instanceof Element && node.matches(".travel-task-dialog")) watchDialog(node);
          }
        } else if (change.target.matches(".travel-task-dialog")) {
          if (change.target.open !== (change.oldValue !== null)) showTask(change.target);
        } else if (change.target.hidden !== (change.oldValue !== null)) {
          if (change.target === trip) {
            stop("trip");
            if (!trip.hidden) sequence("trip").from(trip, { y: 12, opacity: 0.65 });
          } else {
            changedSurface = true;
          }
        }
      }
      if (changedSurface) showSurface();
    });

    function watchDialog(dialog) {
      observer.observe(dialog, { attributeFilter: ["open"], attributeOldValue: true });
      if (dialog.open) showTask(dialog);
    }

    for (const surface of [auth, app, empty, trip].filter(Boolean)) {
      observer.observe(surface, { attributeFilter: ["hidden"], attributeOldValue: true });
    }
    const dialogHost = document.getElementById("map-workbench") || document.body;
    observer.observe(dialogHost, { childList: true });
    dialogHost.querySelectorAll(".travel-task-dialog").forEach(watchDialog);
    showSurface();
    return () => {
      observer.disconnect();
      for (const channel of active.keys()) stop(channel);
    };
  });
  return media;
}

if (document.documentElement.dataset.edition === "gsap") {
  prepareLandscape();
  const { gsap } = window;
  let media = mountMotion(gsap);
  window.addEventListener("pagehide", () => media.revert());
  window.addEventListener("pageshow", event => {
    if (event.persisted) media = mountMotion(gsap);
  });
}
