/*
 * The dark class of a page of the secure layout (`core/secure.html`), before its first paint: what the
 * inline script of `core/base.html` does there (this layout allows no inline script). The server renders
 * the saved theme in <html data-theme>; "system" follows the browser, live.
 */
(function () {
    'use strict';
    const html = document.documentElement;
    const dark = window.matchMedia('(prefers-color-scheme: dark)');
    function apply() {
        const theme = html.getAttribute('data-theme');
        html.classList.toggle('dark', theme === 'dark' || (theme !== 'light' && dark.matches));
    }
    apply();
    dark.addEventListener('change', apply);
})();
