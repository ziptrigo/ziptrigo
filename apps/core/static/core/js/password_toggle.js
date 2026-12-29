/*
 * Show / hide for password fields: `core/components/password_toggle.html` is the eye button, and its
 * `aria-controls` names the input. Delegated, because htmx replaces and adds forms. Loaded by
 * `core/base.html` and `core/secure.html`, so no page or product wires it up itself.
 *
 * A script that has to reveal or hide a field (a generated password, a form being cleared) calls
 * `ZTPassword.setShown(input, shown)`, which keeps the button in step.
 */
(function () {
    'use strict';

    function setShown(input, shown) {
        if (shown) {
            // A revealed password is still a password: no spellchecker reading it, and no phone
            // keyboard capitalising or correcting what is typed.
            input.setAttribute('spellcheck', 'false');
            input.setAttribute('autocapitalize', 'none');
            input.setAttribute('autocorrect', 'off');
        }
        input.type = shown ? 'text' : 'password';
        const button = document.querySelector('[data-password-toggle][aria-controls="' + CSS.escape(input.id) + '"]');
        if (!button) return;
        const label = (shown ? 'Hide ' : 'Show ') + button.dataset.passwordToggle;
        button.setAttribute('aria-label', label);
        button.title = label;
        button.querySelector('i').className = shown ? 'fas fa-eye-slash' : 'fas fa-eye';
    }

    document.addEventListener('click', function (e) {
        const button = e.target instanceof Element ? e.target.closest('[data-password-toggle]') : null;
        if (!button) return;
        const input = document.getElementById(button.getAttribute('aria-controls'));
        if (input) setShown(input, input.type === 'password');
    });

    window.ZTPassword = Object.freeze({ setShown: setShown });
})();
