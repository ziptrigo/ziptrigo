/*
 * The owner's pages of encrypted notes (issue #468), over `NoteCrypto` (note_crypto.js), `NotePassphrase` and
 * `EncryptedPage` (encrypted_common.js):
 *
 *   data-page="new"      write a note and encrypt it          (encrypted/new.html)
 *   data-page="convert"  encrypt a note that is readable now   (encrypted/convert.html)
 *   data-page="note"     open, read, edit, share, new password (encrypted/note.html, version.html)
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

    if (!globalThis.EncryptedPage) return; // no `data-page` here
    const Crypto = globalThis.NoteCrypto;
    const {
        page, Refused, byId, all, post, refuseField, onSubmit, copy, newPassword, forget, verify,
    } = globalThis.EncryptedPage;

    /** A new key wrapped with `password` and the text encrypted with it, both checked by opening them. */
    async function encryptAll(text, password) {
        const key = await Crypto.newNoteKey();
        const encrypted = await Crypto.encryptText(key, text);
        const { wrapped } = await Crypto.protect(key, password);
        await verify(await Crypto.open(wrapped, password), encrypted, text);
        return { encrypted, key: wrapped };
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
        const shareForm = byId('share-form');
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
            [openForm, editForm, passwordForm, shareForm].forEach((form) => { if (form) forget(form); });
            if (shareForm) byId('shared-password').textContent = '';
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
            share() {
                status.textContent = '';
                // Nothing chosen for the last link carries over, "Delete the note too" least of all.
                shareForm.reset();
                byId('share-views').dispatchEvent(new Event('change'));
                forget(shareForm);
                shareForm.querySelector('[data-generate]').click();
                show('share');
                byId('share-label').focus();
            },
            'cancel-share'() { forget(shareForm); showText(); },
            'copy-link'(button) { copy(byId('shared-link').textContent, button); },
            'copy-link-password'(button) { copy(byId('shared-password').textContent, button); },
            'shared-done'() { byId('shared-password').textContent = ''; showText(); },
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

        if (shareForm) startShare();

        function startShare() {
            const views = byId('share-views');
            const after = byId('share-after');
            const updateAfter = () => {
                after.hidden = !views.value;
                if (!views.value) byId('share-after-link').checked = true;
            };
            views.addEventListener('change', updateAfter);
            updateAfter();

            onSubmit(shareForm, async () => {
                const secret = newPassword(byId('share-password'), { saved: false });
                const { wrapped, accessToken } = await Crypto.protect(state.key, secret);
                await verify(await Crypto.open(wrapped, secret), state.stored, state.text);
                const label = byId('share-label').value.trim();
                const answer = await post(page.dataset.shareUrl, {
                    label,
                    key: wrapped,
                    access_token: accessToken,
                    max_views: views.value ? Number(views.value) : null,
                    deletes_note: byId('share-after-note').checked,
                    expiry_days: byId('share-expiry').value ? Number(byId('share-expiry').value) : null,
                });
                const terms = [answer.expires ? `Expires ${answer.expires}` : 'No expiry', openings(views, byId('share-after-note').checked)].join(' \u00b7 ');
                addToList(label, answer, terms);
                forget(shareForm);
                if (!state.key) return; // closed meanwhile
                byId('shared-heading').textContent = label ? `Link created for ${label}` : 'Link created';
                byId('shared-link').textContent = answer.url;
                byId('shared-password').textContent = secret;
                byId('shared-terms').textContent = terms;
                show('shared');
                byId('shared-heading').focus();
            });

            function openings(select, deletesNote) {
                if (!select.value) return 'Can be opened any number of times';
                const times = select.value === '1' ? 'once' : `${select.value} times`;
                return `Can be opened ${times}, then ${deletesNote ? 'the link and the note are deleted' : 'the link stops working'}`;
            }

            /** The new link at the top of the list below, without reloading (which would close the note). */
            function addToList(label, answer, terms) {
                const item = byId('link-template').content.cloneNode(true);
                item.querySelector('[data-link-label]').textContent = label || 'No label';
                item.querySelector('[data-link-url]').textContent = answer.url;
                item.querySelector('[data-link-terms]').textContent = terms;
                const form = item.querySelector('form');
                form.action = answer.revoke_url;
                byId('links').prepend(item);
                byId('no-links').hidden = true;
            }
        }

        window.addEventListener('pagehide', close);
        window.addEventListener('pageshow', (event) => { if (event.persisted) close(); });
    }

    if (page.dataset.page === 'new') startNew(page);
    else if (page.dataset.page === 'convert') startConvert(page);
    else startNote();
})();
