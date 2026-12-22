// S3-10 (c): live progress on the Sync page. While a sync runs, ask the page for the progress
// lines it has not shown yet, once a second, then show the report. Everything is written as
// plain text (textContent), so nothing in a progress line or report can become HTML.
// #132: a progress bar and one plain line ("Course 2 of 3: BIO-106, 4 of 9 files") move as the
// sync goes. On the setup wizard's First sync step (data-reload-when-done) a finished sync
// reloads that same step once, so its "Setup complete" summary shows; it never opens another
// page by itself.
(function () {
  var panel = document.getElementById('sync');
  if (!panel) { return; }
  var statusUrl = panel.getAttribute('data-status-url');
  var next = parseInt(panel.getAttribute('data-next'), 10) || 0;
  var log = document.getElementById('sync-log');
  var stateEl = document.getElementById('sync-state');
  var result = document.getElementById('sync-result');
  var button = document.getElementById('sync-button');
  var bar = document.getElementById('sync-bar');
  var where = document.getElementById('sync-where');
  var connected = panel.getAttribute('data-connected') === 'yes';
  var reloadUrl = panel.getAttribute('data-reload-when-done');
  // A screen reader hears each new course once; the line with the file count is left quiet.
  var announce = document.createElement('p');
  announce.className = 'visually-hidden';
  announce.setAttribute('role', 'status');
  panel.appendChild(announce);
  var course = '';
  var WORDS = { running: 'Syncing…', done: 'Finished.', failed: 'Stopped.' };

  function show(snapshot) {
    if (snapshot.lines.length) {
      log.textContent += (log.textContent ? '\n' : '') + snapshot.lines.join('\n');
      log.scrollTop = log.scrollHeight;
    }
    next = snapshot.next;
    if (snapshot.progress) {
      if (bar) { bar.hidden = false; bar.value = snapshot.progress.percent; bar.textContent = snapshot.progress.percent + '%'; }
      if (where) { where.textContent = snapshot.progress.text; }
      var now = /^Course \d+ of \d+: [^,]+/.exec(snapshot.progress.text || '');
      if (now && now[0] !== course) { course = now[0]; announce.textContent = course; }
    }
    if (snapshot.state === 'running') { return; }
    stateEl.textContent = WORDS[snapshot.state] || '';
    if (reloadUrl && snapshot.state === 'done') {
      stateEl.textContent = 'Finished. Showing what was saved…';
      window.location.replace(reloadUrl);  // its own query, so this always loads the page again
      return;
    }
    document.getElementById('sync-summary').textContent = snapshot.summary;
    document.getElementById('sync-coverage').textContent = snapshot.coverage;
    result.hidden = !(snapshot.message || snapshot.summary || snapshot.coverage);
    // written after the box is shown, so a failure (role="alert") is read out
    document.getElementById('sync-message').textContent = snapshot.message;
    if (button && connected) { button.disabled = false; }
  }

  function poll() {
    fetch(statusUrl + '?since=' + next, { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (snapshot) {
        show(snapshot);
        if (snapshot.state === 'running') { setTimeout(poll, 1000); }
      })
      .catch(function () {
        stateEl.textContent = 'Lost contact with the page. Canvas Getter may have closed. Open it again from its shortcut. Your saved files are safe.';
      });
  }

  if (panel.getAttribute('data-state') === 'running') { poll(); }
})();
