// Which "acting as" state a page was rendered under (issue #422). The server renders
// <html data-acting-as="<grant id>"> (empty when the signed-in person is not acting as anyone).
// Every same-origin request the page makes -- htmx, fetch and XMLHttpRequest, so the JSON calls of
// the upload and reorder scripts too -- carries it as the X-Acting-As header, and every POST form
// as a hidden `acting_as` field, so the server can tell a write from a page left open in another
// tab after the person stopped acting, or switched, and refuse it instead of doing it as the wrong
// account. A request to another origin (a presigned S3 URL) never gets the header: it would change
// what the signature and the CORS rules allow. Nothing is sent without JavaScript, and a request
// without it is allowed.
(function () {
  var HEADER = 'X-Acting-As';

  function current() {
    return document.documentElement.getAttribute('data-acting-as') || '';
  }

  function sameOrigin(url) {
    try {
      return new URL(String(url), window.location.href).origin === window.location.origin;
    } catch (e) {
      return false;
    }
  }

  // fetch
  var nativeFetch = window.fetch;
  if (typeof nativeFetch === 'function') {
    window.fetch = function (input, init) {
      var url = typeof input === 'string' ? input : input && input.url ? input.url : String(input);
      if (!sameOrigin(url)) return nativeFetch.apply(this, arguments);
      var options = Object.assign({}, init || {});
      var source = options.headers || (typeof Request !== 'undefined' && input instanceof Request ? input.headers : undefined);
      var headers = new Headers(source || undefined);
      if (!headers.has(HEADER)) headers.set(HEADER, current());
      options.headers = headers;
      return nativeFetch.call(this, input, options);
    };
  }

  // XMLHttpRequest (htmx and the upload scripts use it)
  var proto = window.XMLHttpRequest && window.XMLHttpRequest.prototype;
  if (proto) {
    var nativeOpen = proto.open;
    var nativeSet = proto.setRequestHeader;
    var nativeSend = proto.send;
    proto.open = function (method, url) {
      this.__actingUrl = url;
      this.__actingSet = false;
      return nativeOpen.apply(this, arguments);
    };
    proto.setRequestHeader = function (name) {
      if (String(name).toLowerCase() === HEADER.toLowerCase()) this.__actingSet = true;
      return nativeSet.apply(this, arguments);
    };
    proto.send = function () {
      if (!this.__actingSet && this.__actingUrl !== undefined && sameOrigin(this.__actingUrl)) {
        try {
          nativeSet.call(this, HEADER, current());
          this.__actingSet = true;
        } catch (e) {
          // Not opened yet (send without open throws below anyway).
        }
      }
      return nativeSend.apply(this, arguments);
    };
  }

  // htmx: its own header hook, same-origin only; the XHR wrapper above skips a request that has it.
  document.addEventListener('htmx:configRequest', function (event) {
    var path = event.detail && event.detail.path;
    if (path && sameOrigin(path)) event.detail.headers[HEADER] = current();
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
