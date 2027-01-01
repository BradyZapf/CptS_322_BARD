// #132: the Connect page. Point the "Get my token" link at the Canvas address typed above it,
// so it opens that school's token page. Only an https address (or a computer's own name over
// http) becomes a link; anything else leaves the link pointing at the address box.
(function () {
  var form = document.getElementById('connect-form');
  if (!form) { return; }
  var input = document.getElementById('canvas-url');
  var link = document.getElementById('token-link');
  var page = form.getAttribute('data-token-page');

  function address(text) {
    text = text.trim();
    if (!text) { return null; }
    if (text.indexOf('://') < 0) { text = 'https://' + text; }
    var url;
    try { url = new URL(text); } catch (e) { return null; }
    var local = url.hostname === 'localhost' || url.hostname === '127.0.0.1';
    if (url.protocol !== 'https:' && !(url.protocol === 'http:' && local)) { return null; }
    return url.protocol + '//' + url.host;
  }

  function update() {
    var where = address(input.value);
    link.href = where ? where + page : '#canvas-url';
  }
  input.addEventListener('input', update);
  update();
})();
