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
    var parts = Math.max(1, Math.ceil(total / limit));
    var text = 'Selected: ' + total + ' of ' + limit + ' characters';
    if (total > limit) { text += ' (' + parts + ' parts)'; }
    totalEl.textContent = text;
    if (total > limit) { totalEl.classList.add('over'); }
    else { totalEl.classList.remove('over'); }
  }

  function query() {
    return checked()
      .map(function (b) { return 'item=' + encodeURIComponent(b.value); })
      .join('&');
  }

  form.addEventListener('change', updateTotal);

  var copyBtn = document.getElementById('copy-btn');
  if (copyBtn) {
    copyBtn.addEventListener('click', function () {
      var url = base + '/export/course/' + encodeURIComponent(code) + '/document?' + query();
      status.textContent = 'Preparing...';
      fetch(url)
        .then(function (r) { return r.text(); })
        .then(function (text) {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            return navigator.clipboard.writeText(text).then(function () {
              status.textContent = 'Copied ' + text.length + ' characters.';
            });
          }
          status.textContent = 'Clipboard not available; use Download.';
        })
        .catch(function () { status.textContent = 'Could not copy; use Download.'; });
    });
  }

  updateTotal();
})();
