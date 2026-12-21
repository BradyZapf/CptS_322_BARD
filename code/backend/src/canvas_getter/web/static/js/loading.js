// Shows "Loading..." while the browser waits for the next page (S3-11). Same-origin script,
// so the page's Content-Security-Policy needs no exception. It only toggles the `hidden`
// attribute of the status element in base.html; it never writes markup.
(function () {
  "use strict";
  var DELAY_MS = 250; // fast pages never show it
  // These send a file: the page does not unload, so the indicator would stay up.
  var FILE_ROUTES = ["/file/", "/export/"];
  var box = document.getElementById("page-loading");
  if (!box) { return; }
  var timer = null;

  function show() {
    if (timer === null) {
      timer = window.setTimeout(function () { box.hidden = false; }, DELAY_MS);
    }
  }

  function reset() {
    if (timer !== null) { window.clearTimeout(timer); timer = null; }
    box.hidden = true;
  }

  function opensAnotherPage(link, event) {
    if (event.defaultPrevented || event.button !== 0) { return false; }
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) { return false; }
    if (link.target || link.hasAttribute("download")) { return false; }
    if (link.origin !== window.location.origin) { return false; }
    if (link.pathname === window.location.pathname && link.search === window.location.search) {
      return false; // only the #hash changes
    }
    for (var i = 0; i < FILE_ROUTES.length; i++) {
      if (link.pathname.indexOf(FILE_ROUTES[i]) !== -1) { return false; }
    }
    return true;
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest ? event.target.closest("a[href]") : null;
    if (link && opensAnotherPage(link, event)) { show(); }
  });
  document.addEventListener("submit", function (event) {
    if (!event.defaultPrevented && !event.target.target) { show(); }
  });
  // Back/forward cache restores the page as it was: never leave it showing.
  window.addEventListener("pageshow", reset);
})();
