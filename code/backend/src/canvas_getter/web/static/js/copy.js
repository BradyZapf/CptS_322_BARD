// Copy buttons on "Use it with AI": data-copy names the block whose text is copied.
(function () {
  Array.prototype.forEach.call(document.querySelectorAll('button[data-copy]'), function (button) {
    var id = button.getAttribute('data-copy');
    var source = document.getElementById(id);
    var status = document.getElementById(id + '-status');
    function failed() {
      status.textContent = 'Could not copy. Select the text above and copy it yourself.';
    }
    button.addEventListener('click', function () {
      if (!navigator.clipboard || !navigator.clipboard.writeText) { failed(); return; }
      navigator.clipboard.writeText(source.textContent).then(function () {
        status.textContent = 'Copied.';
      }).catch(failed);
    });
  });
})();
