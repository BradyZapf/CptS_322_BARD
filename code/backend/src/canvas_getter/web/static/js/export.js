(function () {
  var form = document.getElementById('export-form');
  if (!form) { return; }
  var totalEl = document.getElementById('export-total');
  var limit = parseInt(totalEl.getAttribute('data-limit'), 10);
  var base = form.getAttribute('data-base');
  var code = form.getAttribute('data-code');
  var status = document.getElementById('export-status');

  function checked() {
    return Array.prototype.slice
      .call(form.querySelectorAll('input[name="item"]:checked'));
  }

  function updateTotal() {
    var boxes = checked();
    var rows = boxes.length
      ? boxes
      : Array.prototype.slice.call(form.querySelectorAll('input[name="item"]'));
    var total = 0;
    rows.forEach(function (b) { total += parseInt(b.getAttribute('data-size'), 10) || 0; });
    var text = 'Selected: ' + total + ' of ' + limit + ' characters';
    if (parts.length > 1) { text += ' (' + parts.length + ' parts)'; }
    totalEl.textContent = text;
    if (total > limit) { totalEl.classList.add('over'); }
    else { totalEl.classList.remove('over'); }
  }

  function query() {
    return checked()
      .map(function (b) { return 'item=' + encodeURIComponent(b.value); })
      .join('&');
  }

  // The server splits the text, so there is one button for each part it really makes. The
  // parts are fetched when the ticks change, so a button copies at once.
  var copyBtn = document.getElementById('copy-btn');
  var partButtons = document.getElementById('part-buttons');
  var parts = [];
  var latest = 0;  // a slow answer for older ticks is ignored
  var broken = false;  // the last fetch of the parts failed

  function copy(index) {
    var text = parts[index];
    if (text === undefined) {
      if (broken) { failed(); } else { status.textContent = 'Still preparing. Press Copy again in a moment.'; }
      return;
    }
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      status.textContent = 'Clipboard not available; use Download.';
      return;
    }
    navigator.clipboard.writeText(text).then(function () {
      status.textContent = parts.length > 1
        ? 'Copied part ' + (index + 1) + ' of ' + parts.length + '.'
        : 'Copied ' + text.length + ' characters.';
    }).catch(failed);
  }

  function failed() {
    status.textContent = 'Could not copy. Your saved files are safe. Reload this page and try again.';
  }

  function showButtons() {
    copyBtn.hidden = parts.length > 1;
    var wanted = parts.length > 1 ? parts.length : 0;
    if (partButtons.children.length === wanted) { return; }
    partButtons.textContent = '';
    parts.slice(0, wanted).forEach(function (unused, index) {
      var button = document.createElement('button');
      button.type = 'button';
      button.textContent = 'Copy part ' + (index + 1) + ' of ' + wanted;
      button.addEventListener('click', function () { copy(index); });
      partButtons.appendChild(button);
    });
  }

  function refresh() {
    var asked = ++latest;
    parts = [];
    broken = false;
    status.textContent = '';
    updateTotal();
    var url = base + '/export/course/' + encodeURIComponent(code) + '/document?as=parts&' + query();
    fetch(url)
      .then(function (r) {
        // An error page must never land on the clipboard as if it were the coursework.
        if (!r.ok) { throw new Error('HTTP ' + r.status); }
        return r.json();
      })
      .then(function (data) {
        if (asked !== latest) { return; }
        parts = data.parts;
        updateTotal();
        showButtons();
      })
      .catch(function () {
        if (asked !== latest) { return; }
        broken = true;
        failed();
      });
  }

  form.addEventListener('change', refresh);
  copyBtn.addEventListener('click', function () { copy(0); });
  refresh();
})();
