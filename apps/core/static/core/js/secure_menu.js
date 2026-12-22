/*
 * Closes the menus of the secure layout (`<details data-menu>` in `core/secure.html`) the way the other
 * pages' menus close: on a click outside, on Escape (the focus goes back to the button) and when the
 * focus leaves them. Without this script they still open and close by their button.
 */
(function () {
    'use strict';
    document.querySelectorAll('details[data-menu]').forEach(function (menu) {
        document.addEventListener('click', function (event) {
            if (!menu.contains(event.target)) menu.open = false;
        });
        menu.addEventListener('keydown', function (event) {
            if (event.key !== 'Escape' || !menu.open) return;
            menu.open = false;
            menu.querySelector('summary').focus();
        });
        menu.addEventListener('focusout', function (event) {
            if (event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open = false;
        });
    });
})();
