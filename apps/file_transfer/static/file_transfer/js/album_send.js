/**
 * The photo album of the send page (issue #491, `send.html`): the "Photo album" box and its
 * suggestion, the warnings and what recipients can download. The photos, their order and the cover are
 * `album_editor.js`, which also saves every choice on the draft as it is made.
 *
 * Where recipients' downloads are concerned, a failed save also holds the send back until the sender
 * has chosen again.
 *
 * `initAlbumSend({base, draftId, csrftoken, state, removeFiles})` returns the three hooks the
 * upload script takes: `filesChanged(files)`, `beforeSubmit()`, which waits for what is still
 * being saved and answers false if any of it failed, and `waiting(on)`.
 */
function initAlbumSend(options) {
    function byId(id) { return document.getElementById(id); }
    const box = byId('album-on');
    const section = byId('album-section');
    const errorLine = byId('album-error');
    const qualityError = byId('album-quality-error');
    const fileBox = byId('file-list-box');
    const maxDownloads = byId('id_max_downloads');
    const titleField = byId('id_title');
    const dismissedKey = 'zt-album-dismissed-' + options.draftId;

    let ticked = options.state.album;
    let files = [];
    let filesSignature = '';
    // The file list was opened here for an upload, so it closes again when that is done.
    let listOpened = false;
    // What recipients can download failed to save, and hasn't been chosen since.
    let qualityUnsaved = false;
    let holding = false;
    let dismissed = false;
    try { dismissed = window.localStorage.getItem(dismissedKey) === '1'; } catch (e) { /* no storage */ }

    const editor = window.initAlbumEditor({
        base: options.base,
        csrftoken: options.csrftoken,
        state: options.state,
        active: ticked,
        sent: false,
        title: function () { return titleField.value.trim(); },
        hasPassword: function () { return !!byId('id_password').value; },
        removeFiles: options.removeFiles,
        onState: function (data) {
            ticked = data.album;
            editor.setActive(ticked);
        },
        onDraw: draw,
        onSaved: function (choice) {
            if (choice !== 'quality') return;
            qualityUnsaved = false;
            showQuality();
        },
        onFailed: function (choice) {
            if (choice !== 'quality') return false;
            qualityUnsaved = true;
            showQuality();
            return true;
        },
    });

    function showQuality() {
        qualityError.textContent = qualityUnsaved
            ? "Your choice of what recipients can download wasn't saved. Choose again before sending."
            : '';
    }

    function plural(count, one, many) { return count === 1 ? one : many; }

    // -- Drawing ------------------------------------------------------------------------------

    function otherFiles() {
        return files.filter(function (f) { return f.uploaded && !f.isPhoto; });
    }

    function fillList(list, items, iconClass) {
        list.textContent = '';
        items.forEach(function (item) {
            const li = document.createElement('li');
            const icon = document.createElement('i');
            icon.className = 'fas mr-1 ' + iconClass;
            icon.setAttribute('aria-hidden', 'true');
            li.append(icon, item.name);
            list.appendChild(li);
        });
    }

    // Rewritten only when it changes, so the alert isn't announced again at every read.
    function drawWarning(id, items, lead, detail, iconClass) {
        const warning = byId(id);
        const signature = items.length
            ? JSON.stringify([items.map(function (i) { return [i.id, i.name]; }), lead, detail])
            : '';
        warning.hidden = !items.length;
        if (warning.dataset.signature === signature) return;
        warning.dataset.signature = signature;
        if (!items.length) return;
        byId(id + '-lead').textContent = lead;
        byId(id + '-detail').textContent = detail;
        fillList(byId(id + '-list'), items, iconClass);
    }

    function drawWarnings(photos) {
        const low = editor.state().quality === 'low';
        const others = otherFiles();
        const n = others.length;
        drawWarning(
            'album-others', others,
            n + plural(n, " file is not a photo and won't be shown in the album.",
                " files are not photos and won't be shown in the album."),
            low
                ? 'With low res only, ' + plural(n, 'it', 'they') + " won't be sent to recipients."
                : plural(n, 'It is', 'They are') + ' only included when someone downloads all the originals.',
            'fa-file'
        );
        const none = photos.filter(function (p) { return p.state === 'none'; });
        const m = none.length;
        drawWarning(
            'album-no-preview', none,
            m + plural(m, ' photo has no preview.', ' photos have no preview.'),
            low
                ? "With low res only, recipients can't download " + plural(m, 'it', 'them') + ' at all.'
                : 'Only the original can be downloaded.',
            'fa-file-image'
        );
    }

    function drawFiles() {
        const uploaded = files.filter(function (f) { return f.uploaded; });
        const photos = uploaded.filter(function (f) { return f.isPhoto; }).length;
        const others = uploaded.length - photos;
        fileBox.hidden = !files.length;
        byId('file-summary').textContent = ticked && others
            ? uploaded.length + plural(uploaded.length, ' file: ', ' files: ')
                + photos + plural(photos, ' photo', ' photos') + ' and '
                + others + plural(others, ' other', ' others')
            : files.length + plural(files.length, ' file', ' files');
        // Not before every upload is done: the ones to come may not be photos.
        const suggest = !ticked && !dismissed && photos >= 2 && photos === files.length;
        byId('album-suggestion').hidden = !suggest;
        if (suggest) {
            byId('album-suggestion-text').textContent =
                'All ' + photos + ' files are photos. Send them as a photo album?';
        }
    }

    function drawForm() {
        const low = ticked && editor.state().quality === 'low';
        byId('send-album').value = ticked ? '1' : '';
        byId('send-album-quality').value = editor.state().quality;
        byId('send-label').textContent = holding ? 'Saving...' : ticked ? 'Send album' : 'Send';
        maxDownloads.disabled = low;
        maxDownloads.classList.toggle('opacity-50', low);
        maxDownloads.placeholder = low ? 'No limit' : '';
        maxDownloads.setAttribute('aria-describedby', 'max-downloads-help');
        byId('max-downloads-help').textContent = !ticked ? '' : low
            ? 'Low res downloads are not counted, so there is nothing to limit.'
            : 'Only high res downloads count. A zip counts as one.';
    }

    // The rest of the page, whenever the album or the files change.
    function draw(photos, cover) {
        box.checked = ticked;
        section.hidden = !ticked;
        drawFiles();
        drawForm();
        if (!ticked) return;

        const state = editor.state();
        drawWarnings(photos);
        const busy = editor.preparingCount(photos);
        const uploading = files.some(function (f) { return f.active; });
        const unfinished = files.some(function (f) { return !f.uploaded; });
        const count = photos.length + plural(photos.length, ' photo', ' photos');
        byId('album-count').textContent = photos.length
            ? count
            : files.length && !uploading
                ? 'There are no photos to show. Add some, or untick Photo album.'
                : 'Add photos to see them here.';
        // "You can send now" only once every file has uploaded: the others would be left out.
        const preparingText = busy ? 'Preparing ' + busy + '. ' : '';
        byId('album-busy').hidden = !busy && !unfinished;
        byId('album-busy-text').textContent = preparingText + (uploading
            ? 'Files are still uploading.'
            : unfinished ? "Some files haven't finished uploading." : 'You can send now.');
        byId('album-cover-block').hidden = !photos.length;
        byId('album-cover-count').textContent = count;
        byId('album-cover-auto').hidden = state.cover_chosen;
        editor.showCopy(byId('album-cover-image'), cover);
        drawTitle();
        section.querySelectorAll('input[name="album_quality_choice"]').forEach(function (radio) {
            radio.checked = radio.value === state.quality;
        });
        const located = state.location_count;
        const found = located ? located + plural(located, ' photo contains the place where it was taken.',
            ' photos contain the place where they were taken.') : '';
        // A photo's place is only known once it has been prepared.
        const checking = busy ? (located ? 'Others are' : 'Photos are')
            + ' still being checked for the place where they were taken.' : '';
        byId('album-location').hidden = state.quality !== 'both' || (!located && !busy);
        byId('album-location-text').textContent = [found, checking,
            'Anyone who downloads the originals can see it.'].filter(Boolean).join(' ');
    }

    function drawTitle() { byId('album-cover-title').textContent = titleField.value.trim() || 'Photo album'; }
    titleField.addEventListener('input', drawTitle);

    // -- What the sender does -----------------------------------------------------------------

    function closeFinishedList() {
        if (files.length && files.every(function (f) { return f.uploaded; })) fileBox.open = false;
    }

    function tick(on) {
        ticked = on;
        editor.state().album = on;
        editor.setActive(on);
        if (on) closeFinishedList();
        editor.draw();
        editor.save('The Photo album box', 'toggle/', { on: on });
    }

    box.disabled = false;
    box.addEventListener('change', function () { tick(box.checked); });
    byId('album-suggestion-accept').addEventListener('click', function () {
        tick(true);
        box.focus();
    });
    byId('album-suggestion-dismiss').addEventListener('click', function () {
        dismissed = true;
        try { window.localStorage.setItem(dismissedKey, '1'); } catch (e) { /* no storage */ }
        drawFiles();
        box.focus();
    });
    // `click`, not `change`: choosing the one already shown is a choice too.
    section.querySelectorAll('input[name="album_quality_choice"]').forEach(function (radio) {
        radio.addEventListener('click', function () {
            editor.state().quality = radio.value;
            qualityUnsaved = false;
            showQuality();
            editor.draw();
            editor.save('quality', 'quality/', { quality: radio.value });
        });
    });
    byId('album-others-remove').addEventListener('click', async function () {
        const button = byId('album-others-remove');
        button.disabled = true;
        try {
            await options.removeFiles(otherFiles().map(function (f) { return f.id; }));
        } finally {
            button.disabled = false;
        }
        // The warning goes with the files, and the button that had the focus with it.
        (byId('album-others').hidden ? box : button).focus();
    });

    // -- The hooks ----------------------------------------------------------------------------

    function filesChanged(list) {
        files = list;
        const signature = JSON.stringify(list.map(function (f) {
            return [f.id, f.name, f.uploaded, f.active];
        }));
        if (signature !== filesSignature) {
            filesSignature = signature;
            if (list.some(function (f) { return !f.uploaded; })) {
                if (!fileBox.open) listOpened = true;
                fileBox.open = true;
            } else if (listOpened && ticked) {
                listOpened = false;
                fileBox.open = false;
            }
        }
        editor.filesChanged(list);
    }

    async function beforeSubmit() {
        editor.setError('send', '');
        const before = editor.failures();
        await editor.settled();
        if (editor.outOfSync()) await editor.read();
        if (ticked && qualityUnsaved) {
            qualityError.scrollIntoView({ block: 'center' });
            return false;
        }
        if (editor.failures() > before || editor.outOfSync()) {
            editor.setError('send', "Your last change to the album wasn't saved, so nothing was sent. "
                + 'Check the album and send again.');
            errorLine.scrollIntoView({ block: 'center' });
            return false;
        }
        return true;
    }

    function waiting(on) {
        holding = on;
        drawForm();
    }

    window.setTimeout(function () { if (ticked) closeFinishedList(); }, 0);

    return { filesChanged: filesChanged, beforeSubmit: beforeSubmit, waiting: waiting };
}
