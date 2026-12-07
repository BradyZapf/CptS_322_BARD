// S3-10 (f): the Setup page. While the course scan runs, ask for the courses it has finished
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
              : row.file_count + ' files, ' + row.size);
            list.appendChild(item);
          });
          next = snapshot.next;
          if (snapshot.state === 'running') {
            stateEl.textContent = 'Scanning… ' + next + ' of ' + (snapshot.count || '?') +
              ' courses so far.';
            setTimeout(poll, 1000);
          } else {
            window.location.reload();
          }
        })
        .catch(function () {
          stateEl.textContent = 'Lost contact with the page. Reload to see the scan.';
        });
    };
    poll();
  }

  var form = document.getElementById('setup-choices');
  if (!form) { return; }
  var totalUrl = form.getAttribute('data-total-url');
  var totalEl = document.getElementById('setup-total');
  var boxes = form.querySelectorAll('input[name="course"]');

  var refresh = function () {
    var chosen = form.querySelector('input[name="scope"]:checked');
    var all = !chosen || chosen.value === 'all';
    var query = ['scope=' + (all ? 'all' : 'chosen')];
    boxes.forEach(function (box) {
      box.disabled = all;
      if (box.checked) { query.push('course=' + encodeURIComponent(box.value)); }
    });
    fetch(totalUrl + '?' + query.join('&'), { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (data) { totalEl.textContent = data.total; })
      .catch(function () { totalEl.textContent = 'Could not work out the total. Reload the page.'; });
  };
  form.addEventListener('change', refresh);
  refresh();
})();
