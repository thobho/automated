/* On a phone, fold the filter panel once a search is showing, so the results come first. Without
   JavaScript the panel stays open and works as a plain GET form. */
(function () {
  var panel = document.querySelector("[data-filter-panel][data-filtered]");
  if (panel && window.matchMedia("(max-width: 47.99em)").matches) {
    panel.removeAttribute("open");
  }
})();
