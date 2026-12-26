/**
 * The edit page of a sent transfer (`edit.html`): adding files (`resumable_upload.js`, whose own list
 * stays hidden), removing them, and saying what is saved. The photos of an album are `album_editor.js`;
 * the list here is every file of an ordinary transfer, or an album's files that aren't photos.
 *
 * Leaving would cut short what is on its way, so **Done** first waits for removals and saves, saves a
 * title or message still being written, and stays if any of it fails. Leaving another way asks.
 *
 * Names come from users: they only ever reach the page as text or attribute values.
 */
(function () {
    const script = document.currentScript;
    const base = script.dataset.base;
    const hasPassword = 'hasPassword' in script.dataset;

    const ICONS = [
        [/\.pdf$/i, 'fa-file-pdf'], [/\.(docx?|odt|rtf)$/i, 'fa-file-word'],
        [/\.(xlsx?|ods|csv)$/i, 'fa-file-excel'], [/\.(pptx?|odp)$/i, 'fa-file-powerpoint'],
        [/\.(jpe?g|png|gif|webp|hei[cf]|svg|tiff?|bmp)$/i, 'fa-file-image'],
        [/\.(mp4|mov|avi|mkv|webm)$/i, 'fa-file-video'], [/\.(mp3|wav|m4a|flac|ogg)$/i, 'fa-file-audio'],
        [/\.(zip|rar|7z|t?gz|tar)$/i, 'fa-file-zipper'], [/\.(txt|md|log)$/i, 'fa-file-lines'],
    ];

    function byId(id) { return document.getElementById(id); }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function icon(className) {
        const node = element('i', className);
        node.setAttribute('aria-hidden', 'true');
        return node;
    }

    document.addEventListener('DOMContentLoaded', function () {
        const list = byId('edit-files');
        const state = byId('edit-state');
        const albumData = byId('album-state-data');
        const csrftoken = getCookie('csrftoken');
        const rows = new Map();
        let files = [];
        let removalFailed = false;
        const doneLink = byId('edit-done');
        let shownState = '';
        let upload = null;

        const album = albumData ? initAlbumEditor({
            base: base + '/album/',
            csrftoken: csrftoken,
            state: JSON.parse(albumData.textContent),
            active: true,
            sent: true,
            showUploads: true,
            title: function () { return byId('edit-title').textContent; },
            hasPassword: function () { return hasPassword; },
            removeFiles: removeFiles,
            retry: function (id) { upload.retry(id); },
            onSaving: function () { drawState(); },
            onDraw: function (photos, cover) {
                const count = photos.length + (photos.length === 1 ? ' photo' : ' photos');
                const busy = album ? album.preparingCount(photos) : 0;
                byId('album-count').textContent = count;
                byId('album-cover-count').textContent = count;
                byId('album-busy').hidden = !busy;
                byId('album-busy-text').textContent = 'Preparing ' + busy;
                if (album) album.showCopy(byId('album-cover-image'), cover);
            },
        }) : null;

        function drawState() {
            const uploading = files.filter(function (f) { return f.active; }).length;
            const removing = files.filter(function (f) { return f.removing; }).length;
            const text = uploading ? 'Uploading ' + uploading : removing ? 'Removing ' + removing
                : album && album.saving() ? 'Saving'
                    : removalFailed || (album && album.unsaved()) ? 'Not saved'
                        : unsavedText() ? 'Not saved yet' : 'Saved';
            if (text === shownState) return;
            shownState = text;
            state.replaceChildren(icon('fas mr-1 ' + ({
                'Saved': 'fa-check text-green-700 dark:text-green-400',
                'Not saved': 'fa-triangle-exclamation text-red-600 dark:text-red-400',
                'Not saved yet': 'fa-pen',
            }[text] || 'fa-circle-notch fa-spin')), text);
        }

        // The title or message differs from what is saved (the form is swapped for a new one by a save).
        function unsavedText() {
            const form = document.querySelector('#edit-details form');
            return Array.from(form.querySelectorAll('input[name="title"], textarea[name="message"]')).some(
                function (field) { return field.value !== field.defaultValue; }
            );
        }

        // Saves the title and message; whether that worked.
        function saveText() {
            const form = document.querySelector('#edit-details form');
            return new Promise(function (resolve) {
                document.addEventListener('htmx:afterRequest', function answered(event) {
                    // `detail.elt` is the form's parent once the answer has replaced the form.
                    if (event.detail.requestConfig.elt !== form) return;
                    document.removeEventListener('htmx:afterRequest', answered);
                    // A refusal is a 422, swapped in like an answer.
                    resolve(event.detail.xhr.status === 200);
                });
                form.requestSubmit();
            });
        }

        async function removeFiles(ids) {
            const removed = await upload.removeFiles(ids);
            removalFailed = !removed;
            if (removed) byId('upload-error').textContent = '';
            drawState();
            return removed;
        }

        async function removals() {
            while (files.some(function (f) { return f.removing; })) {
                await new Promise(function (resolve) { window.setTimeout(resolve, 50); });
            }
        }

        doneLink.addEventListener('click', async function (event) {
            // A new tab leaves this page as it is.
            if (event.ctrlKey || event.metaKey || event.shiftKey) return;
            event.preventDefault();
            if (doneLink.getAttribute('aria-disabled') === 'true') return;
            doneLink.setAttribute('aria-disabled', 'true');
            doneLink.classList.add('opacity-50');
            try {
                removalFailed = false;
                const failures = album ? album.failures() : 0;
                await removals();
                if (album) await album.settled();
                if (removalFailed || (album && album.failures() > failures)) return;
                if (unsavedText() && !await saveText()) {
                    byId('edit-details').scrollIntoView({ block: 'center' });
                    return;
                }
                window.location.assign(doneLink.href);
            } finally {
                doneLink.removeAttribute('aria-disabled');
                doneLink.classList.remove('opacity-50');
                drawState();
            }
        });
        // Uploads and removals ask for themselves (`resumable_upload.js`).
        window.addEventListener('beforeunload', function (event) {
            if ((album && album.saving()) || unsavedText()) event.preventDefault();
        });
        ['input', 'reset', 'htmx:afterSwap'].forEach(function (name) {
            // After the form has been reset or swapped.
            document.addEventListener(name, function () { window.setTimeout(drawState, 0); });
        });

        // -- The list of files -----------------------------------------------------------------

        function listed() {
            const shown = files.filter(function (f) {
                return !album || (f.uploaded ? !f.isPhoto : !looksLikePhoto(f));
            });
            // As on the page people see: by name; the ones on their way last.
            return shown.sort(function (a, b) {
                return b.uploaded - a.uploaded || (a.uploaded ? a.name.localeCompare(b.name) : 0);
            });
        }

        function drawRow(row, file) {
            const stopped = !!(file.error || file.action);
            const signature = JSON.stringify([file.name, file.uploaded, stopped, file.error, file.action]);
            if (row.dataset.shown !== signature) {
                row.dataset.shown = signature;
                const focused = row.contains(document.activeElement);
                row.replaceChildren.apply(row, rowParts(file, stopped));
                if (focused) row.querySelector('button').focus();
            }
            // In place: a button redrawn under the pointer would swallow the click.
            const fill = row.querySelector('[data-fill]');
            if (fill) {
                fill.style.width = file.progress + '%';
                row.querySelector('[data-status]').textContent = file.status;
            }
        }

        function rowParts(file, stopped) {
            const box = element('span', 'h-9 w-9 shrink-0 rounded-lg flex items-center justify-center bg-gray-100 dark:bg-gray-700 text-gray-500 dark:text-gray-300');
            const known = ICONS.find(function (pair) { return pair[0].test(file.name); });
            box.appendChild(icon('fas ' + (known ? known[1] : 'fa-file')));
            const text = element('div', 'min-w-0 flex-1');
            const line = element('p', 'flex items-center gap-2 text-sm font-medium text-gray-900 dark:text-gray-100');
            line.appendChild(element('span', 'truncate', file.name));
            if (file.isNew && file.uploaded) {
                line.appendChild(element('span', 'shrink-0 rounded-full bg-sage-100 px-2 py-0.5 text-xs font-medium text-sage-800', 'New'));
            }
            text.appendChild(line);
            if (file.uploaded) {
                text.appendChild(element('p', 'text-xs text-gray-500 dark:text-gray-400', file.sizeText));
            } else if (stopped) {
                const problem = element('p', 'text-xs text-red-600 dark:text-red-400');
                problem.setAttribute('role', 'alert');
                const again = element('button', 'underline font-medium', file.action === 'retry' ? 'Retry' : 'Choose the file');
                again.type = 'button';
                again.addEventListener('click', function () { upload.retry(file.id); });
                problem.append((file.error || 'Not finished. Choose the same file again to go on.') + ' ', again);
                text.appendChild(problem);
            } else {
                const progress = element('div', 'mt-1.5 flex items-center gap-2 text-xs text-gray-500 dark:text-gray-400');
                const track = element('span', 'h-1.5 flex-1 rounded-full bg-gray-200 dark:bg-gray-600');
                const fill = element('span', 'block h-full rounded-full bg-sage-400');
                fill.setAttribute('data-fill', '');
                track.appendChild(fill);
                const status = element('span', 'tabular-nums');
                status.setAttribute('data-status', '');
                progress.append(track, status);
                text.appendChild(progress);
            }
            const bin = element('button', 'btn h-9 w-9 shrink-0 rounded-full text-gray-500 dark:text-gray-400 hover:bg-gray-200 dark:hover:bg-gray-600');
            bin.type = 'button';
            bin.title = 'Remove';
            bin.setAttribute('aria-label', 'Remove ' + file.name);
            bin.appendChild(icon('fas fa-trash'));
            bin.addEventListener('click', function () { remove(file.id); });
            return [box, text, bin];
        }

        function drawList() {
            const shown = listed();
            const wanted = new Set(shown.map(function (f) { return f.id; }));
            rows.forEach(function (row, id) {
                if (!wanted.has(id)) {
                    row.remove();
                    rows.delete(id);
                }
            });
            shown.forEach(function (file, index) {
                let row = rows.get(file.id);
                if (!row) {
                    row = element('li', 'flex items-center gap-3 py-3');
                    rows.set(file.id, row);
                }
                drawRow(row, file);
                if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
            });
            if (album) {
                byId('edit-others').hidden = !shown.length;
                byId('edit-others-title').textContent = shown.length + (shown.length === 1 ? ' other file' : ' other files');
            }
        }

        async function remove(id) {
            const file = files.find(function (f) { return f.id === id; });
            if (!file) return;
            if (file.uploaded) {
                // An album's last photo is what keeps it, not these.
                if (!album && files.filter(function (f) { return f.uploaded; }).length === 1) {
                    await askToRemove({
                        title: 'This is the only file',
                        body: 'A transfer needs at least one file. Add another one first, or delete the whole transfer from Your transfers.',
                        blocked: true,
                    });
                    return;
                }
                const ok = await askToRemove({
                    title: 'Remove file',
                    body: file.name + ' is deleted for good. Anyone who already downloaded it keeps it.',
                });
                if (!ok) return;
            }
            const place = listed().findIndex(function (f) { return f.id === id; });
            if (!await removeFiles([id])) {
                byId('upload-error').scrollIntoView({ block: 'center' });
                return;
            }
            const next = list.children[Math.min(place, list.children.length - 1)];
            const target = next ? next.querySelector('button[title="Remove"]') : byId('pick-files-btn');
            target.focus();
        }

        // -- Uploading -------------------------------------------------------------------------

        upload = initFileTransferUpload({
            base: base,
            fileListEl: byId('file-list'),
            submitBtn: null,
            csrftoken: csrftoken,
            existingFiles: JSON.parse(byId('existing-files-data').textContent),
            onChange: function (now) {
                files = now;
                drawList();
                drawState();
                if (album) album.filesChanged(now);
            },
        });
        drawState();

        [['pick-files-btn', 'file-input'], ['pick-folder-btn', 'folder-input']].forEach(function (pair) {
            const input = byId(pair[1]);
            byId(pair[0]).addEventListener('click', function () { input.click(); });
            input.addEventListener('change', function () {
                upload.handleFileSelection(input.files);
                input.value = '';
            });
        });
        initDropZone(byId('drop-zone'), upload.handleFileSelection);
        initClipboardPaste(function (pasted) {
            upload.handleFileSelection(pasted, { retain: true });
        }, { hint: byId('paste-hint'), skipEditable: true });
    });
})();
