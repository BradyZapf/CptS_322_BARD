// S3-10 (c): live progress on the Sync page. While a sync runs, ask the page for the progress
// lines it has not shown yet, once a second, then show the report. Everything is written as
// plain text (textContent), so nothing in a progress line or report can become HTML.
// #132: on the setup wizard's First sync step (data-done-url), a finished sync opens the
// course list.
(function () {
  var panel = document.getElementById('sync');
  if (!panel) { return; }
  var statusUrl = panel.getAttribute('data-status-url');
  var next = parseInt(panel.getAttribute('data-next'), 10) || 0;
  var log = document.getElementById('sync-log');
  var stateEl = document.getElementById('sync-state');
  var result = document.getElementById('sync-result');
  var button = document.getElementById('sync-button');
  var connected = panel.getAttribute('data-connected') === 'yes';
  var doneUrl = panel.getAttribute('data-done-url');
  var WORDS = { running: 'Syncing…', done: 'Finished.', failed: 'Stopped.' };

  function show(snapshot) {
    if (snapshot.lines.length) {
      log.textContent += (log.textContent ? '\n' : '') + snapshot.lines.join('\n');
      log.scrollTop = log.scrollHeight;
    }
    next = snapshot.next;
    if (snapshot.state === 'running') { return; }
    stateEl.textContent = WORDS[snapshot.state] || '';
    document.getElementById('sync-message').textContent = snapshot.message;
    document.getElementById('sync-summary').textContent = snapshot.summary;
    document.getElementById('sync-coverage').textContent = snapshot.coverage;
    result.hidden = !(snapshot.message || snapshot.summary || snapshot.coverage);
    if (button && connected) { button.disabled = false; }
    if (doneUrl && snapshot.state === 'done') {
      stateEl.textContent = 'Finished. Opening your courses…';
      setTimeout(function () { window.location.href = doneUrl; }, 1500);
    }
  }

  function poll() {
    fetch(statusUrl + '?since=' + next, { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (snapshot) {
        show(snapshot);
        if (snapshot.state === 'running') { setTimeout(poll, 1000); }
      })
      .catch(function () {
        stateEl.textContent = 'Lost contact with the page. Reload to see the progress.';
      });
  }

  if (panel.getAttribute('data-state') === 'running') { poll(); }
})();
