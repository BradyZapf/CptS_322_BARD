// S3-10 (f), #132: the Terms step of setup. While the course scan runs, ask for the courses it has finished
// once a second and list them; when it ends, reload so the page shows the choices form. Once
// the form is there, ask the page for the running total whenever a box changes (the page works
// it out with S3-14's total_for, so nothing is computed here). Everything is written as plain
// text (textContent), so nothing a course is called can become HTML.
(function () {
  var scan = document.getElementById('setup-scan');
  if (scan && scan.getAttribute('data-state') === 'running') {
    var statusUrl = scan.getAttribute('data-status-url');
    var next = parseInt(scan.getAttribute('data-next'), 10) || 0;
    var list = document.getElementById('setup-progress');
    var stateEl = document.getElementById('setup-state');

    var poll = function () {
      fetch(statusUrl + '?since=' + next, { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (snapshot) {
          snapshot.courses.forEach(function (row) {
            var item = document.createElement('li');
            item.textContent = row.code + ': ' + (row.reason
              ? 'unknown (' + row.reason + ')'
              : row.file_count + ' files, ' + row.size + (row.stored ? ' (already saved)' : ''));
            list.appendChild(item);
          });
          next = snapshot.next;
          if (snapshot.state === 'running') {
            stateEl.textContent = 'Looking at your courses… ' + next + ' of ' +
              (snapshot.count || '?') + ' so far.';
            setTimeout(poll, 1000);
          } else {
            window.location.reload();
          }
        })
        .catch(function () {
          stateEl.textContent = 'Lost contact with the page. Canvas Getter may have closed. Open it again from its shortcut. Your saved files are safe.';
        });
    };
    poll();
  }

  var form = document.getElementById('setup-choices');
  if (!form) { return; }
  var totalUrl = form.getAttribute('data-total-url');
  var totalEl = document.getElementById('setup-total');
  var boxes = form.querySelectorAll('input[name="course"]');
  var spaceEl = document.getElementById('setup-space');
  var showSpace = function (warning) {
    var text = document.getElementById('setup-space-text');
    if (text.textContent !== (warning || '')) { text.textContent = warning || ''; }
    spaceEl.hidden = !warning;
  };
  var termBoxes = form.querySelectorAll('input.term-box');

  // A term's box ticks or unticks all its courses; it shows ticked when all are, and half
  // ticked when some are.
  var courseBoxesOf = function (term) {
    return form.querySelectorAll('input[name="course"][data-term="' + term + '"]');
  };
  var showTerms = function () {
    termBoxes.forEach(function (termBox) {
      var courses = Array.prototype.slice.call(courseBoxesOf(termBox.getAttribute('data-term')));
      var ticked = courses.filter(function (box) { return box.checked; }).length;
      termBox.checked = courses.length > 0 && ticked === courses.length;
      termBox.indeterminate = ticked > 0 && ticked < courses.length;
    });
  };
  // #132: the boxes are never greyed out. Ticking or unticking one means "only what I tick",
  // so it chooses that option by itself and says so (a greyed box that ignores clicks did not).
  var chosenRadio = document.getElementById('scope-chosen');
  var scopeNote = document.getElementById('scope-note');
  var chooseTicked = function () {
    if (chosenRadio && !chosenRadio.checked) {
      chosenRadio.checked = true;
      if (scopeNote) { scopeNote.textContent = 'Switched to "Only the terms and courses I tick below".'; }
    }
  };
  termBoxes.forEach(function (termBox) {
    termBox.addEventListener('change', function () {
      courseBoxesOf(termBox.getAttribute('data-term')).forEach(function (box) {
        box.checked = termBox.checked;
      });
      chooseTicked();
    });
  });
  boxes.forEach(function (box) { box.addEventListener('change', chooseTicked); });

  var refresh = function () {
    var chosen = form.querySelector('input[name="scope"]:checked');
    var all = !chosen || chosen.value === 'all';
    var query = ['scope=' + (all ? 'all' : 'chosen')];
    boxes.forEach(function (box) {
      if (box.checked) { query.push('course=' + encodeURIComponent(box.value)); }
    });
    var pastTerms = form.querySelector('input[name="past_terms"]');
    if (pastTerms && pastTerms.checked) { query.push('past_terms=on'); }
    showTerms();
    fetch(totalUrl + '?' + query.join('&'), { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (data) { totalEl.textContent = data.total; showSpace(data.space); })
      .catch(function () {
        totalEl.textContent = 'Could not work out the total. Reload the page.';
        showSpace('');
      });
  };
  form.addEventListener('change', refresh);
  refresh();
})();
