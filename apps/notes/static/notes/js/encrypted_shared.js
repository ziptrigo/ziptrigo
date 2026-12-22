/*
 * The page of someone who was given a link to an encrypted note and its password (issue #468,
 * encrypted/shared.html). The password becomes two things here (`NoteCrypto.derive`): a token, which is sent
 * so that the site hands over the encrypted note, and the key that opens it, which is not. A wrong password
 * uses up no opening. Once the note is open nothing more is asked of the site.
 */
(function () {
    'use strict';

    if (!globalThis.EncryptedPage) return;
    const Crypto = globalThis.NoteCrypto;
    const { page, Refused, byId, all, post, refuseField, onSubmit, copy, forget } = globalThis.EncryptedPage;

    const form = byId('open-form');
    const input = byId('open-password');
    const shown = byId('note-text');
    const parameters = JSON.parse(page.dataset.parameters);
    let text = null;
    let lastTime = false; // it can't be opened again: leaving loses it

    onSubmit(form, async () => {
        if (!input.value) refuseField(input, 'Enter the password you were given.');
        const derived = await Crypto.derive(input.value, parameters);
        let answer;
        try {
            answer = await post(page.dataset.openUrl, { token: derived.accessToken });
        } catch (error) {
            if (error instanceof Refused && error.status === 404) { window.location.reload(); return; }
            if (error instanceof Refused && error.status === 422) { input.setAttribute('aria-invalid', 'true'); input.select(); }
            throw error;
        }
        const key = await Crypto.unwrap(answer.key, derived);
        text = await Crypto.decryptText(key, answer.encrypted);
        lastTime = answer.views_left === 0;
        forget(form);
        byId('note-title').textContent = answer.title;
        document.title = `${answer.title} - ZipTrigo`;
        shown.textContent = text;
        shown.hidden = !text;
        byId('note-empty').hidden = Boolean(text);
        byId('used-up').hidden = !lastTime;
        byId('note-deleted').hidden = !answer.note_deleted;
        const left = byId('views-left');
        left.hidden = !answer.views_left;
        if (answer.views_left) left.textContent = `This link can be opened ${answer.views_left === 1 ? 'once' : `${answer.views_left} times`} more.`;
        all(page, '[data-state]').forEach((part) => { part.hidden = part.dataset.state !== 'open'; });
        byId('note-title').focus();
    });

    page.querySelector('[data-action="copy"]').addEventListener('click', (event) => copy(text, event.currentTarget));
    page.querySelector('[data-action="download"]').addEventListener('click', () => {
        const link = document.createElement('a');
        const name = byId('note-title').textContent.normalize('NFKD').replace(/[^\w -]+/g, '').trim().replace(/\s+/g, '-').toLowerCase();
        link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
        link.download = `${name || 'note'}.txt`;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    });

    window.addEventListener('beforeunload', (event) => { if (lastTime && text) event.preventDefault(); });
    window.addEventListener('pagehide', () => {
        text = null;
        shown.textContent = '';
        forget(form);
    });
    window.addEventListener('pageshow', (event) => { if (event.persisted) window.location.reload(); });
})();
