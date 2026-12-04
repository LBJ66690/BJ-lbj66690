// Keep the original controls (and their listeners) as the working parts of the handbook.
const app = document.getElementById("app");
if (document.documentElement.dataset.edition === "taste" && app) {
  const make = (name, className, text) => {
    const element = document.createElement(name);
    element.className = className;
    if (text) element.textContent = text;
    return element;
  };

  function bookTitle(element) {
    element.replaceChildren(make("span", "taste-title-place", "贵州"), make("span", "taste-title-subject", "旅行手册"));
  }

  const home = document.getElementById("empty");
  const hero = home.querySelector(".landscape");
  const photo = make("img", "taste-hero-photo");
  photo.src = "/static/assets/guizhou-karst.webp";
  photo.alt = "群峰之间，溪水穿过山林和层叠的瀑布";
  photo.width = 1774;
  photo.height = 887;
  hero.append(photo);
  bookTitle(hero.querySelector("h2"));
  hero.querySelector("p").textContent = "从一张车票开始，安排你的贵州之行。";
  home.querySelector(".task-heading").textContent = "工具目录";

  const cover = document.querySelector(".auth-landscape");
  const form = document.getElementById("auth-form");
  form.before(cover);
  cover.removeAttribute("aria-hidden");
  const coverTitle = make("div", "taste-cover-title");
  bookTitle(coverTitle);
  cover.append(coverTitle);
  const wordmark = app.querySelector(".brand").cloneNode(true);
  wordmark.className = "taste-auth-brand";
  wordmark.querySelector("div").replaceChildren(make("span", "taste-wordmark", "黔游"));
  form.prepend(wordmark);
  document.getElementById("auth-title").textContent = "登录旅行工作台";
  const password = document.getElementById("auth-password");
  const help = make("small", "taste-field-help", "注册时请设置至少 12 位密码。");
  help.id = "taste-password-help";
  password.closest("label").after(help);
  password.setAttribute("aria-describedby", help.id);

}
