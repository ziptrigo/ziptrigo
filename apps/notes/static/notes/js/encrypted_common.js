/*
 * What the scripts of the encrypted notes' pages share (issue #468): `EncryptedPage`, with the requests,
 * the forms and the password boxes. `encrypted_note.js` is the owner's pages, `encrypted_shared.js` the page
 * of a share link's visitor. The rules both keep are at the top of the first.
 */
(function (root) {
    'use strict';

    const page = document.querySelector('[data-page]');
    if (!page) return;
    const Crypto = globalThis.NoteCrypto;

    const PASSWORD_MIN = 12;
    const MESSAGES = {
        offline: 'The site could not be reached, so nothing was saved. Check your connection and try again.',
        signedOut: 'Nothing was saved: your session has ended or the page is out of date. Copy your text, then sign in again.',
        failed: 'Something went wrong, so nothing was saved. Try again in a moment.',
        check: 'The encrypted copy could not be verified, so nothing was saved. Try again.',
        wrong: 'That password does not open this note. Check for typing mistakes and try again.',
        damaged: 'This note could not be decrypted: what is stored is damaged. If it has earlier versions, try one from its history.',
    };

    const byId = (id) => document.getElementById(id);
    const all = (root, selector) => Array.from(root.querySelectorAll(selector));

    /** A refusal to show: `lines`, and `answer` (what the server said) when there is one. */
    class Refused extends Error {
        constructor(lines, answer, status) {
            super(lines[0]);
            this.lines = lines;
            this.answer = answer || {};
            this.status = status || 0;
        }
    }

    // -- Requests ---------------------------------------------------------------------------------

    function csrfToken() {
        // The cookie first: it follows a sign-in made in another tab, the page's own copy does not.
        const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
        const field = document.querySelector('[name=csrfmiddlewaretoken]');
        return match ? decodeURIComponent(match[1]) : (field ? field.value : '');
    }

    async function post(url, data) {
        let response;
        try {
            response = await fetch(url, {
                method: 'POST',
                credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-CSRFToken': csrfToken() },
                body: JSON.stringify(data),
            });
        } catch (_) {
            throw new Refused([MESSAGES.offline]);
        }
        let answer = null;
        if (!response.redirected) answer = await response.json().catch(() => null);
        if (response.ok && answer) return answer;
        if (response.redirected || response.status === 403) {
            throw new Refused([(answer && answer.error) || MESSAGES.signedOut]);
        }
        if (!answer) throw new Refused([MESSAGES.failed]);
        throw new Refused(answer.errors || [answer.error || MESSAGES.failed], answer, response.status);
    }

    // -- Forms ------------------------------------------------------------------------------------

    function showErrors(form, lines) {
        const slot = form.querySelector('[data-errors]');
        slot.replaceChildren(...(lines || []).flatMap((line, index) => (index ? [document.createElement('br'), line] : [line])));
        slot.hidden = !lines || !lines.length;
    }

    /** Refuse because of one field: say why and go to it. */
    function refuseField(input, message) {
        input.setAttribute('aria-invalid', 'true');
        input.addEventListener('input', () => input.removeAttribute('aria-invalid'), { once: true });
        input.focus();
        throw new Refused([message]);
    }

    /** Run `work(event)` on submit, one at a time, with the button saying so and refusals shown. */
    function onSubmit(form, work) {
        let busy = false;
        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            if (busy) return;
            busy = true;
            const button = form.querySelector('[data-submit]');
            const label = button.textContent;
            showErrors(form, []);
            button.textContent = button.dataset.busy;
            form.setAttribute('aria-busy', 'true');
            try {
                // One frame first, so that the button is seen changing before the slow part.
                await new Promise((done) => setTimeout(done, 20));
                await work(event);
            } catch (error) {
                if (error instanceof Refused) showErrors(form, error.lines);
                else if (error instanceof Crypto.WrongPassword) showErrors(form, [MESSAGES.wrong]);
                else if (error instanceof Crypto.Damaged) showErrors(form, [MESSAGES.damaged]);
                else if (error instanceof Crypto.Unsupported) showErrors(form, [error.message]);
                else { showErrors(form, [MESSAGES.failed]); console.error(error.name); }
            } finally {
                busy = false;
                button.textContent = label;
                form.removeAttribute('aria-busy');
            }
        });
        form.querySelector('[data-submit]').disabled = false;
    }

    // -- Password boxes ---------------------------------------------------------------------------

    async function copy(text, button) {
        const label = button.querySelector('span');
        const before = button.dataset.label || (button.dataset.label = label.textContent);
        try {
            await navigator.clipboard.writeText(text);
            label.textContent = 'Copied';
        } catch (_) {
            label.textContent = 'Could not copy';
        }
        setTimeout(() => { label.textContent = before; }, 1500);
    }

    function setShown(box, shown) {
        const eye = box.querySelector('[data-eye]');
        box.querySelector('input').type = shown ? 'text' : 'password';
        eye.setAttribute('aria-label', shown ? 'Hide password' : 'Show password');
        eye.firstElementChild.className = shown ? 'fas fa-eye-slash' : 'fas fa-eye';
    }

    all(page, '[data-password-box]').forEach((box) => {
        const input = box.querySelector('input');
        box.querySelector('[data-eye]').addEventListener('click', () => setShown(box, input.type === 'password'));
        const generate = box.querySelector('[data-generate]');
        if (!generate) return;
        generate.addEventListener('click', () => {
            input.value = globalThis.NotePassphrase.generate();
            input.dispatchEvent(new Event('input', { bubbles: true }));
            setShown(box, true); // it has to be seen to be saved
        });
        box.querySelector('[data-copy-password]').addEventListener('click', (event) => {
            if (input.value) copy(input.value, event.currentTarget);
        });
        // "I saved this password" is about the password that was there when it was ticked.
        const saved = input.form.querySelector('[data-saved]');
        if (saved) input.addEventListener('input', () => { saved.checked = false; });
    });

    /** The new password of a form, once it is long enough and, unless `saved` is false, said to be saved. */
    function newPassword(input, { saved: ask = true } = {}) {
        const saved = input.form.querySelector('[data-saved]');
        if (input.value.trim().length < PASSWORD_MIN) {
            refuseField(input, `Use at least ${PASSWORD_MIN} characters for the password, or generate one.`);
        }
        if (ask && !saved.checked) refuseField(saved, 'Save the password somewhere safe first, then tick the box: without it the note is lost.');
        return input.value;
    }

    function forget(root) {
        all(root, 'input, textarea').forEach((field) => {
            if (field.readOnly || field.type === 'hidden') return;
            if (field.type === 'checkbox') { if (!field.name) field.checked = false; return; }
            if (field.type === 'radio') return;
            if (!field.name) field.value = '';
        });
        all(root, '[data-password-box]').forEach((box) => setShown(box, false));
        all(root, '[data-errors]').forEach((slot) => { slot.replaceChildren(); slot.hidden = true; });
    }

    // -- Checking what was encrypted -------------------------------------------------------------------------------

    async function verify(key, encrypted, text) {
        let again = null;
        try { again = await Crypto.decryptText(key, encrypted); } catch (_) { /* told below */ }
        if (again !== text) throw new Refused([MESSAGES.check]);
    }

    root.EncryptedPage = Object.freeze({
        page, MESSAGES, Refused, byId, all, post, showErrors, refuseField, onSubmit, copy, newPassword, forget, verify,
    });
})(globalThis);
