/*
 * The pages of encrypted notes (issue #468), over `NoteCrypto` (note_crypto.js) and `NotePassphrase`:
 *
 *   data-page="new"      write a note and encrypt it          (encrypted/new.html)
 *   data-page="convert"  encrypt a note that is readable now   (encrypted/convert.html)
 *   data-page="note"     open, read, edit, change the password (encrypted/note.html, version.html)
 *
 * What must stay true here:
 *
 *   - A password or a readable text is never put in a request, a log, a URL or the browser's storage.
 *     Requests carry only what `NoteCrypto` returned, plus the title and tags, which are not secret.
 *   - Before anything replaces what is stored, it is decrypted again and compared: a mistake here would
 *     lose the note for good, and nobody could tell until it is opened.
 *   - Text is shown with `textContent` only (the page's policy makes `innerHTML` throw).
 *   - The note is forgotten on "Close note", on leaving the page and when the browser brings the page
 *     back from its cache.
 */
(function () {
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
        constructor(lines, answer) { super(lines[0]); this.lines = lines; this.answer = answer || {}; }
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
        throw new Refused(answer.errors || [answer.error || MESSAGES.failed], answer);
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
        input.addEventListener('input', () => { input.form.querySelector('[data-saved]').checked = false; });
    });

    /** The new password of a form, once it is long enough and said to be saved. */
    function newPassword(input) {
        const saved = input.form.querySelector('[data-saved]');
        if (input.value.trim().length < PASSWORD_MIN) {
            refuseField(input, `Use at least ${PASSWORD_MIN} characters for the password, or generate one.`);
        }
        if (!saved.checked) refuseField(saved, 'Save the password somewhere safe first, then tick the box: without it the note is lost.');
        return input.value;
    }

    function forget(root) {
        all(root, 'input, textarea').forEach((field) => {
            if (field.readOnly || field.type === 'hidden') return;
            if (field.type === 'checkbox') { if (!field.name) field.checked = false; return; }
            if (!field.name) field.value = '';
        });
        all(root, '[data-password-box]').forEach((box) => setShown(box, false));
        all(root, '[data-errors]').forEach((slot) => { slot.replaceChildren(); slot.hidden = true; });
    }

    // -- Encrypting -------------------------------------------------------------------------------

    /** A new key wrapped with `password` and the text encrypted with it, both checked by opening them. */
    async function encryptAll(text, password) {
        const key = await Crypto.newNoteKey();
        const encrypted = await Crypto.encryptText(key, text);
        const { wrapped } = await Crypto.protect(key, password);
        await verify(await Crypto.open(wrapped, password), encrypted, text);
        return { encrypted, key: wrapped };
    }

    async function verify(key, encrypted, text) {
        let again = null;
        try { again = await Crypto.decryptText(key, encrypted); } catch (_) { /* told below */ }
        if (again !== text) throw new Refused([MESSAGES.check]);
    }

    /** Warn before leaving with something typed and not saved. */
    let unsaved = () => false;
    window.addEventListener('beforeunload', (event) => { if (unsaved()) event.preventDefault(); });

    // -- A new note -------------------------------------------------------------------------------

    function startNew(form) {
        const title = byId('new-title');
        const text = byId('new-text');
        const password = byId('new-password');
        const panel = byId('cost-panel');
        let left = false;
        unsaved = () => !left && Boolean(title.value || text.value);
        form.querySelector('[data-generate]').click(); // suggested, and shown

        onSubmit(form, async (event) => {
            const confirmed = event.submitter && event.submitter.hasAttribute('data-confirm-cost');
            panel.hidden = true;
            if (!title.value.trim()) refuseField(title, 'Give the note a title.');
            const secret = newPassword(password);
            const data = {
                title: title.value,
                tags: all(form, '[data-tag]:checked').map((box) => box.value),
                ...(await encryptAll(text.value, secret)),
            };
            if (confirmed) data.confirm_cost = Number(panel.dataset.cost);
            let answer;
            try {
                answer = await post(form.dataset.url, data);
            } catch (error) {
                if (!(error instanceof Refused) || !error.answer.cost) throw error;
                showCost(panel, error.answer.cost);
                return;
            }
            left = true;
            forget(form);
            window.location.replace(answer.url);
        });
        window.addEventListener('pagehide', () => { left = true; forget(form); });
    }

    function showCost(panel, cost) {
        const credits = (count) => `${count} credit${count === 1 ? '' : 's'}`;
        panel.dataset.cost = cost.credits;
        panel.querySelector('[data-cost-text]').textContent =
            `Your free notes are all in use, so this one costs ${credits(cost.credits)} to create, then ` +
            `${credits(cost.renewal_price)} every ${cost.renewal_days} days. Your balance is ${credits(cost.balance)}.`;
        const button = panel.querySelector('[data-confirm-cost]');
        button.textContent = `Create the note for ${credits(cost.credits)}`;
        panel.hidden = false;
        button.focus();
    }

    // -- Encrypting an existing note --------------------------------------------------------------

    function startConvert(form) {
        form.querySelector('[data-generate]').click();
        onSubmit(form, async () => {
            const secret = newPassword(byId('new-password'));
            const data = await encryptAll(form.dataset.text, secret);
            const answer = await post(form.dataset.url, { ...data, base_version: Number(form.dataset.version) });
            forget(form);
            form.removeAttribute('data-text');
            window.location.replace(answer.url);
        });
        window.addEventListener('pagehide', () => forget(form));
    }

    // -- An encrypted note ------------------------------------------------------------------------

    function startNote() {
        const state = {
            stored: JSON.parse(page.dataset.content),
            wrapped: JSON.parse(page.dataset.key),
            version: Number(page.dataset.version || 0),
            title: page.dataset.title,
            key: null, // while the note is open
            text: '',
            opening: 0, // which attempt to open is the current one: an earlier one that ends late is dropped
            overwrite: false,
        };
        const openForm = byId('open-form');
        const openPassword = byId('open-password');
        const editForm = byId('edit-form');
        const passwordForm = byId('password-form');
        const status = byId('note-status');
        const shown = byId('note-text');

        function show(name) {
            all(page, '[data-state]').forEach((part) => { part.hidden = part.dataset.state !== name; });
        }

        function showText() {
            shown.textContent = state.text;
            shown.hidden = !state.text;
            byId('note-empty').hidden = Boolean(state.text);
            show('open');
        }

        function close() {
            state.opening += 1;
            state.key = null;
            state.text = '';
            state.overwrite = false;
            shown.textContent = '';
            [openForm, editForm, passwordForm].forEach((form) => { if (form) forget(form); });
            if (editForm) {
                byId('conflict').hidden = true;
                byId('conflict-text').textContent = '';
            }
            status.textContent = '';
            show('closed');
        }

        const changed = () => Boolean(state.key) && editForm && !editForm.hidden &&
            (byId('edit-text').value !== state.text || byId('edit-title').value !== state.title);
        unsaved = changed;

        onSubmit(openForm, async () => {
            const attempt = ++state.opening;
            if (!openPassword.value) refuseField(openPassword, 'Enter your password for this note.');
            let key;
            try {
                key = await Crypto.open(state.wrapped, openPassword.value);
            } catch (error) {
                if (error instanceof Crypto.WrongPassword && attempt === state.opening) {
                    openPassword.setAttribute('aria-invalid', 'true');
                    openPassword.select();
                }
                throw error;
            }
            const text = await Crypto.decryptText(key, state.stored);
            if (attempt !== state.opening) return; // closed, or left, meanwhile
            state.key = key;
            state.text = text;
            forget(openForm);
            openPassword.removeAttribute('aria-invalid');
            showText();
            shown.focus();
        });

        const actions = {
            close() { close(); openPassword.focus(); },
            copy(button) { copy(state.text, button); },
            edit() {
                byId('edit-title').value = state.title;
                byId('edit-text').value = state.text;
                editForm.querySelector('[data-cancel-label]').textContent = 'Cancel';
                status.textContent = '';
                show('edit');
                byId('edit-text').focus();
            },
            'cancel-edit'() {
                if (state.overwrite) { // what is stored now is newer than what this page holds
                    editForm.hidden = true;
                    window.location.reload();
                    return;
                }
                if (changed() && !window.confirm('Discard your changes?')) return;
                forget(editForm);
                showText();
            },
            password() { status.textContent = ''; show('password'); byId('old-password').focus(); },
            'cancel-password'() { forget(passwordForm); showText(); },
        };
        all(page, '[data-action]').forEach((button) => {
            button.addEventListener('click', () => actions[button.dataset.action](button));
        });

        if (editForm) onSubmit(editForm, async () => {
            const title = byId('edit-title').value.trim();
            const text = byId('edit-text').value;
            const key = state.key;
            if (!title) refuseField(byId('edit-title'), 'Give the note a title.');
            if (!state.overwrite && title === state.title && text === state.text) { showText(); return; }
            const data = { title, base_version: state.version, overwrite: state.overwrite };
            if (state.overwrite || text !== state.text) {
                data.encrypted = await Crypto.encryptText(key, text);
                await verify(key, data.encrypted, text);
            }
            let answer;
            try {
                answer = await post(page.dataset.saveUrl, data);
            } catch (error) {
                if (!(error instanceof Refused) || !error.answer.conflict) throw error;
                await showConflict(error.answer.conflict, key);
                return;
            }
            if (!state.key) return; // closed meanwhile
            if (data.encrypted) state.stored = data.encrypted;
            Object.assign(state, { version: answer.version, title: answer.title, text, overwrite: false });
            byId('conflict').hidden = true;
            byId('conflict-text').textContent = '';
            byId('note-title').textContent = answer.title;
            byId('note-updated').textContent = 'Updated just now';
            document.title = `${answer.title} - Notes - ZipTrigo`;
            forget(editForm);
            showText();
            status.textContent = 'Encrypted and saved.';
        });

        async function showConflict(conflict, key) {
            // From here a save replaces what someone else saved, which stays in the history.
            const text = await Crypto.decryptText(key, conflict.encrypted);
            state.version = conflict.version;
            state.overwrite = true;
            byId('conflict-title').textContent = conflict.title === byId('edit-title').value.trim() ? '' : ` (title: ${conflict.title})`;
            byId('conflict-text').textContent = text;
            byId('conflict').hidden = false;
            editForm.querySelector('[data-cancel-label]').textContent = 'Discard my changes';
        }

        if (passwordForm) onSubmit(passwordForm, async () => {
            const old = byId('old-password');
            // Asked again although the note is open: it could be someone at an unattended screen.
            let key;
            try {
                key = await Crypto.open(state.wrapped, old.value);
            } catch (error) {
                if (error instanceof Crypto.WrongPassword) refuseField(old, 'The current password is not right.');
                throw error;
            }
            const secret = newPassword(byId('changed-password'));
            const { wrapped } = await Crypto.protect(key, secret);
            await verify(await Crypto.open(wrapped, secret), state.stored, state.text);
            await post(page.dataset.passwordUrl, { key: wrapped });
            state.wrapped = wrapped;
            if (!state.key) return; // closed meanwhile
            forget(passwordForm);
            showText();
            status.textContent = 'Password changed. Use the new one from now on.';
        });

        window.addEventListener('pagehide', close);
        window.addEventListener('pageshow', (event) => { if (event.persisted) close(); });
    }

    if (page.dataset.page === 'new') startNew(page);
    else if (page.dataset.page === 'convert') startConvert(page);
    else startNote();
})();
