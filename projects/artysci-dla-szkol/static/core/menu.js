/* Mobile menu of the site header (US-12.2). Loaded without `defer` from <head> so the "js"
   class is on <html> before the first paint: below 768 px the menu then starts collapsed
   behind the "Menu" button. Without JavaScript the button stays hidden and the menu is always
   shown, so every link is still reachable. No inline script (strict CSP). */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  function setup() {
    var button = document.querySelector("[data-menu-toggle]");
    if (!button) return;
    var menu = document.getElementById(button.getAttribute("aria-controls"));
    if (!menu) return;

    function set(open) {
      button.setAttribute("aria-expanded", open ? "true" : "false");
      menu.classList.toggle("is-open", open);
    }

    button.addEventListener("click", function () {
      set(button.getAttribute("aria-expanded") !== "true");
    });
    // Escape closes the open menu and returns focus to the button.
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && button.getAttribute("aria-expanded") === "true") {
        set(false);
        button.focus();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", setup);
  } else {
    setup();
  }
})();
