// #132: tell BARD's local page server this page is open and someone is using it, so it can
// shut itself down when every BARD tab is closed or left alone. A heartbeat goes out every
// data-heartbeat-ms while there was mouse, keyboard, touch or scroll activity in the last
// data-idle-ms; after that the page stays quiet and the server stops on its own.
(function () {
  var body = document.body;
  var url = body.getAttribute('data-heartbeat-url');
  if (!url) { return; }
  var every = parseInt(body.getAttribute('data-heartbeat-ms'), 10) || 30000;
  var idle = parseInt(body.getAttribute('data-idle-ms'), 10) || 300000;
  var lastActive = Date.now();
  ['mousemove', 'mousedown', 'keydown', 'scroll', 'wheel', 'touchstart'].forEach(function (name) {
    window.addEventListener(name, function () { lastActive = Date.now(); },
                            { passive: true, capture: true });
  });
  function beat() {
    if (Date.now() - lastActive < idle) {
      fetch(url, { cache: 'no-store' }).catch(function () {});
    }
  }
  beat();
  setInterval(beat, every);
})();
