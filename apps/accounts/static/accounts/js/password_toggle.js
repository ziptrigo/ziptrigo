/*
 * Show / hide for the password fields of the account pages: `partials/password_toggle.html` is the
 * eye button, and its `aria-controls` names the input. Delegated, because htmx replaces the forms
 * after a submit.
 */
document.addEventListener('click', function (e) {
    const button = e.target instanceof Element ? e.target.closest('[data-password-toggle]') : null;
    if (!button) return;
    const input = document.getElementById(button.getAttribute('aria-controls'));
    const icon = button.querySelector('i');
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    icon.classList.toggle('fa-eye', !show);
    icon.classList.toggle('fa-eye-slash', show);
    button.setAttribute('aria-pressed', show ? 'true' : 'false');
});
