const buttons = document.querySelectorAll("[data-view]");
for (const button of buttons) {
  button.addEventListener("click", () => {
    for (const item of buttons) item.setAttribute("aria-pressed", String(item === button));
    for (const link of document.querySelectorAll("nav a")) {
      const edition = new URL(link.href).searchParams.get("edition");
      const suffix = button.dataset.view === "desktop" ? "" : "-" + button.dataset.view;
      link.querySelector("img").src = "/static/editions/previews/" + edition + suffix + ".webp";
    }
  });
}
