// #132: the Settings and First sync steps. While a model downloads, ask the page for its
// progress once a second and update the status where it is. The page is never reloaded: that
// would throw away choices not saved yet and move the keyboard focus. A screen reader hears the
// start, halfway and the end, not every second. Lines are written as plain text (textContent),
// so nothing in them can become HTML.
(function () {
  var LOST = 'Lost contact with the page. Canvas Getter may have closed. Open it again from ' +
    'its shortcut. Your saved files are safe.';
  var boxes = document.querySelectorAll('.download-progress');
  boxes.forEach(function (box) {
    if (box.getAttribute('data-state') !== 'running') { return; }
    var url = box.getAttribute('data-status-url');
    var ocr = box.getAttribute('data-kind') === 'ocr';
    var name = ocr ? 'Reading scanned files' : 'Search by meaning';
    var log = box.querySelector('.download-log');  // OCR: every line it said
    // "23 of about 67 MB, about 1 min left": both downloads count the bytes on disk (#132)
    var line = box.querySelector('.download-line');
    var prefix = line ? (line.getAttribute('data-prefix') || ', ') : '';
    var empty = line ? (line.getAttribute('data-empty') || '') : '';
    var stateEl = box.querySelector('.download-state');
    stateEl.removeAttribute('role');
    stateEl.removeAttribute('aria-live');
    var announce = document.createElement('p');
    announce.className = 'visually-hidden';
    announce.setAttribute('role', 'status');
    box.parentNode.insertBefore(announce, box);
    var halfway = false;
    setTimeout(function () { announce.textContent = name + ': download started.'; }, 100);

    var finish = function (done) {
      var first = box.closest('#ocr-waiting');  // the First sync step: the sync can read scans now
      if (done && first) {
        first.textContent = 'Reading scanned files is ready. Press Start sync.';
        document.getElementById('sync-button').textContent = 'Start sync';
        return;
      }
      var engine = box.getAttribute('data-engine');
      var button = ocr && engine ? document.querySelector('button[form="ocr-setup-' + engine + '"]') : null;
      if (done) {
        stateEl.textContent = ocr ? 'Ready.'
          : 'Search by meaning: ready. Searching "late work" also finds "extension policy".';
        if (button) { button.parentNode.textContent = 'Ready.'; }
        var waiting = ocr ? document.querySelector('#ocr > p.status-reason') : null;
        if (waiting) { waiting.remove(); }  // "It is on, but it cannot run until..."
      } else {
        stateEl.textContent = ocr
          ? 'The setup did not finish. Your saved files are safe. Click the button to try again.'
          : 'Search by meaning: the download failed. Your saved files are safe and syncs still ' +
            'work. To try again, save any choices you made, then reload this page.';
        if (button) { button.disabled = false; }
      }
      announce.textContent = name + (done ? ': download finished.' : ': the download did not finish.');
    };

    var poll = function () {
      fetch(url, { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (snapshot) {
          if (log) { log.textContent = snapshot.lines.join('\n'); }
          if (snapshot.state !== 'running') { finish(snapshot.state === 'done'); return; }
          if (line) { line.textContent = snapshot.progress ? prefix + snapshot.progress : empty; }
          var count = /(\d+) of about (\d+)/.exec(snapshot.progress || '');
          if (!halfway && count && 2 * count[1] >= Number(count[2])) {
            halfway = true;
            announce.textContent = name + ': download halfway.';
          }
          setTimeout(poll, 1000);
        })
        .catch(function () {
          stateEl.textContent = LOST;
          announce.textContent = LOST;
        });
    };
    poll();
  });
})();
