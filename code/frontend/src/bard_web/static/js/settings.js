// #132: the Settings step. While a model downloads, ask the page for its progress lines once
// a second; when it ends, reload so the page shows the new state. Lines are written as plain
// text (textContent), so nothing in them can become HTML.
(function () {
  var boxes = document.querySelectorAll('.download-progress');
  boxes.forEach(function (box) {
    if (box.getAttribute('data-state') !== 'running') { return; }
    var url = box.getAttribute('data-status-url');
    var log = box.querySelector('.download-log');
    var stateEl = box.querySelector('.download-state');
    var poll = function () {
      fetch(url, { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (snapshot) {
          log.textContent = snapshot.lines.join('\n');
          if (snapshot.state === 'running') {
            setTimeout(poll, 1000);
          } else {
            window.location.reload();
          }
        })
        .catch(function () {
          stateEl.textContent = 'Lost contact with the page. Reload to see the download.';
        });
    };
    poll();
  });
})();
