// Catalog "Zapytaj" checkboxes (US-5.2, D19): at most 3 artists. Enhancement only: without
// JavaScript the form submits as it is and the server enforces the limit and the choice.
// Static file, no inline script: the strict CSP stays as it is.
(function () {
  "use strict";

  document.addEventListener("DOMContentLoaded", function () {
    var form = document.getElementById("pick-form");
    if (!form) {
      return;
    }
    var max = parseInt(form.getAttribute("data-max"), 10) || 3;
    var boxes = Array.prototype.slice.call(document.querySelectorAll("[data-pick]"));
    var offPage = Array.prototype.slice.call(form.querySelectorAll('input[type="hidden"][name="artysta"]'));
    var count = document.getElementById("pick-count");
    var limit = document.getElementById("pick-limit");
    var send = form.querySelector("[data-pick-send]");

    function chosen() {
      var slugs = offPage.map(function (input) { return input.value; });
      boxes.forEach(function (box) {
        if (box.checked) { slugs.push(box.value); }
      });
      return slugs;
    }

    function update() {
      var slugs = chosen();
      var full = slugs.length >= max;
      boxes.forEach(function (box) { box.disabled = full && !box.checked; });
      limit.hidden = !full;
      count.textContent = "Wybrano: " + slugs.length + "/" + max;
      send.textContent = "Zapytaj wybranych (" + slugs.length + "/" + max + ")";
      // Keep the choice when moving to another page of results.
      document.querySelectorAll(".catalog-pagination a").forEach(function (link) {
        var url = new URL(link.href, window.location.href);
        url.searchParams.delete("artysta");
        slugs.forEach(function (slug) { url.searchParams.append("artysta", slug); });
        link.href = url.pathname + url.search;
      });
    }

    boxes.forEach(function (box) { box.addEventListener("change", update); });
    update();
  });
})();
