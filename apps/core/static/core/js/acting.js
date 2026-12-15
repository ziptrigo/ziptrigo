// Which "acting as" state a page was rendered under (issue #422). The server renders
// <html data-acting-as="<grant id>"> (empty when the signed-in person is not acting as anyone).
// Every htmx request carries it as the X-Acting-As header and every POST form as a hidden
// `acting_as` field, so the server can tell a request from a page left open in another tab after the
// person stopped acting, or switched, and refuse it instead of doing it as the wrong account.
// Nothing is sent without JavaScript, and a request without it is allowed.
(function () {
  function current() {
    return document.documentElement.getAttribute('data-acting-as') || '';
  }

  document.addEventListener('htmx:configRequest', function (event) {
    event.detail.headers['X-Acting-As'] = current();
  });

  // Capture phase on the document: runs before htmx's own submit listener reads the form's values.
  document.addEventListener(
    'submit',
    function (event) {
      var form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      if ((form.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
      var field = form.querySelector('input[name="acting_as"]');
      if (!field) {
        field = document.createElement('input');
        field.type = 'hidden';
        field.name = 'acting_as';
        form.appendChild(field);
      }
      field.value = current();
    },
    true
  );
})();
