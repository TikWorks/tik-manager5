// Click a picture to see it as large as the window allows; click again, or Esc, to close it.
document.addEventListener("DOMContentLoaded", () => {
  const view = document.createElement("dialog");
  const large = document.createElement("img");
  view.className = "zoom";
  view.append(large);
  view.addEventListener("click", () => view.close());
  document.body.append(view);
  for (const picture of document.querySelectorAll("article img:not(.sd-card-img-top)")) {
    if (picture.closest("a") || picture.closest(".sd-card")) continue;
    picture.classList.add("zooms");
    picture.addEventListener("click", () => {
      large.src = picture.src;
      large.alt = picture.alt;
      view.showModal();
    });
  }
});
