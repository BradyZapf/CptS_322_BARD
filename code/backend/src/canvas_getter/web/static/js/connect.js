// #132: the Connect page. Point the "Get my access key" link at the Canvas address typed or
// pasted above it (any Canvas link is cut down to its first part, as the server does), so it
// opens that school's settings page, and say which address Canvas Getter will use. Only an https
// address (or a computer's own name over http) becomes a link. With no address yet, the link
// says so and puts the cursor in the address box instead of doing nothing. "Show the key"
// shows the pasted key, so the student can see it pasted whole.
(function () {
  var form = document.getElementById('connect-form');
  if (!form) { return; }
  var input = document.getElementById('canvas-url');
  var link = document.getElementById('token-link');
  var hint = document.getElementById('token-link-hint');
  var seen = document.getElementById('canvas-url-seen');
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
    if (where) { hint.hidden = true; }
    seen.textContent = where ? ' Canvas Getter will use: ' + where : '';
  }
  link.addEventListener('click', function (event) {
    if (address(input.value)) { return; }
    event.preventDefault();
    hint.hidden = false;
    input.focus();
  });
  input.addEventListener('input', update);
  update();

  var token = document.getElementById('canvas-token');
  var show = document.getElementById('show-token');
  if (token && show) {
    show.parentNode.hidden = false;
    show.addEventListener('change', function () {
      token.type = show.checked ? 'text' : 'password';
    });
  }
})();
