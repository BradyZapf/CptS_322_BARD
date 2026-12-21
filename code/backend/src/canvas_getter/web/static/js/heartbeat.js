// #132: tell Canvas Getter's local page server this page is open and someone is using it, so it can
// shut itself down when every Canvas Getter tab is closed or left alone. A heartbeat goes out every
// data-heartbeat-ms while there was mouse, keyboard, touch or scroll activity in the last
// data-idle-ms; after that the page stays quiet and the server stops on its own.
// When someone comes back to a quiet page, it checks at once; if Canvas Getter has stopped (two checks
// in a row get no answer), the page is covered with what happened and what to do, instead of
// the next click landing on the browser's "This site can't be reached". Built with textContent
// (the CSP allows no inline script or style).
(function () {
  var body = document.body;
  var url = body.getAttribute('data-heartbeat-url');
  if (!url) { return; }
  var every = parseInt(body.getAttribute('data-heartbeat-ms'), 10) || 30000;
  var idle = parseInt(body.getAttribute('data-idle-ms'), 10) || 300000;
  var lastActive = Date.now();
  var failures = 0;
  var cover = null;

  function showClosed() {
    if (cover) { return; }
    var minutes = Math.max(1, Math.round(idle / 60000));
    cover = document.createElement('div');
    cover.className = 'closed-cover';
    cover.setAttribute('role', 'alertdialog');
    cover.setAttribute('aria-labelledby', 'closed-title');
    var box = document.createElement('div');
    box.className = 'closed-box';
    var title = document.createElement('h2');
    title.id = 'closed-title';
    title.textContent = 'Canvas Getter has closed';
    var text = document.createElement('p');
    text.textContent = 'Canvas Getter closed after ' + minutes + ' minute' + (minutes === 1 ? '' : 's') +
      ' without use, to save battery. Open it again from the Canvas Getter shortcut; this tab can be closed.';
    box.appendChild(title);
    box.appendChild(text);
    cover.appendChild(box);
    body.appendChild(cover);
  }

  function beat() {
    fetch(url, { cache: 'no-store' })
      .then(function (r) {
        if (r.ok) { failures = 0; } else { throw new Error('no'); }
      })
      .catch(function () {
        failures += 1;
        if (failures >= 2) { showClosed(); } else { setTimeout(beat, 1000); }
      });
  }

  function tick() {
    if (Date.now() - lastActive < idle) { beat(); }
  }

  ['mousemove', 'mousedown', 'keydown', 'scroll', 'wheel', 'touchstart'].forEach(function (name) {
    window.addEventListener(name, function () {
      var wasQuiet = Date.now() - lastActive >= idle;
      lastActive = Date.now();
      if (wasQuiet) { beat(); }  // back after a quiet spell: is Canvas Getter still there?
    }, { passive: true, capture: true });
  });
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') { beat(); }
  });
  tick();
  setInterval(tick, every);
})();
