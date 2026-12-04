const edition = new URL(location.href).searchParams.get("edition");
const editions = ["creek", "gsap", "react-bits", "taste"];

function loadStyle(name) {
  const href = "/static/editions/" + name + ".css";
  if (document.querySelector(`link[href="${href}"]`)) return;
  const sheet = document.createElement("link");
  sheet.rel = "stylesheet";
  sheet.href = href;
  document.head.append(sheet);
}

async function openEdition() {
  document.documentElement.dataset.edition = edition;
  loadStyle(edition);
  const mapReturn = document.querySelector("#map-workbench-entry a");
  if (mapReturn) {
    mapReturn.href = "/chat?edition=" + edition;
    return;
  }
  loadStyle("composer");
  await import("./composer.js");
  if (edition === "creek") return;
  if (edition === "gsap" && !window.gsap) {
    await new Promise((resolve, reject) => {
      const engine = document.createElement("script");
      engine.src = "/static/editions/vendor/gsap.min.js";
      engine.onload = resolve;
      engine.onerror = reject;
      document.head.append(engine);
    });
  }
  await import("./" + edition + ".js");
}

if (editions.includes(edition)) await openEdition();
