/**
 * Arranging a photo album: the grid of photos with their order, the photos ticked in it, and the cover
 * with its dialog. Used by the send page (`album_send.js`) and the edit page of a sent album
 * (`transfer_edit.js`), over the markup of `album_arrange.html` and `album_overlays.html`.
 *
 * The choices live on the server. Each is saved as it is made (`<base><choice>/`, JSON), shown at once
 * and then drawn again from the answer, which is the album as the server has it. Saves go one after the
 * other; a read runs beside them, and its answer is dropped if a save was made since it was asked.
 * Every call gives up after `TIMEOUT_MS`. While photos are being prepared the album is read again, less
 * and less often, and not at all while the tab is hidden. A failed save keeps its message until that
 * choice is saved.
 *
 * `initAlbumEditor(options)`:
 *   base, csrftoken, state    where to save, and the album as the page was rendered (`views.album`)
 *   active                    whether there is an album to show (the send page's box); `setActive(on)`
 *   sent                      it was sent: people may have what is removed
 *   title(), hasPassword()    for the cover dialog's previews
 *   removeFiles(ids), retry(id)   the upload script's
 *   showUploads               show files on their way as tiles, too (the send page lists them)
 *   onDraw(photos, cover)     after a change, to draw the rest of the page
 *   onSaving(busy)            whether anything is still to be saved, a move just made by key included
 *   onSaved(choice)           a choice was saved
 *   onFailed(choice)          true when the page says so itself
 * The upload script's list goes to `filesChanged(files)`.
 *
 * Names come from users: they only ever reach the page as text or attribute values.
 */
function initAlbumEditor(options) {
    const TIMEOUT_MS = 15000;
    const POLL_FIRST_MS = 2000;
    const POLL_MOST_MS = 30000;
    // Polling gives up after this long with no photo finished; any change starts it again.
    const POLL_GIVE_UP_MS = 30 * 60 * 1000;
    // Longer than `initSortableList` waits after the last arrow key before it reports the move.
    const KEY_MOVE_MS = 1500;
    const THUMB_RETRY_MS = 3000;
    const MOST_ERRORS = 5;
    const TILE_MESSAGE = 'absolute inset-0 flex flex-col items-center justify-center px-1 pt-8 pb-6 text-center text-xs text-gray-600 dark:text-gray-300';
    const CORNER = 'arrange-corner absolute z-10 flex h-8 w-8 sm:h-7 sm:w-7 items-center justify-center rounded-md bg-black/60 text-xs text-white hover:bg-black/80';
    const FOOT = 'absolute inset-x-0 bottom-0 z-10 flex items-center bg-black/70 px-1 py-0.5 text-xs text-white';

    function byId(id) { return document.getElementById(id); }
    const grid = byId('album-grid');
    const status = byId('album-status');
    const errorLine = byId('album-error');
    const bar = byId('album-bar');
    const dialog = byId('cover-dialog');
    // Dragging a whole photo would stop a finger scrolling the grid: there, only the handle drags.
    const dragByPicture = window.matchMedia('(pointer: fine)').matches;

    let state = options.state;
    let active = options.active;
    let files = [];
    let filesSignature = '';
    let started = false;
    const tiles = new Map();
    const selected = new Set();
    let candidate = null;

    let saves = Promise.resolve();
    let saving = 0;
    // Counts the saves made, so a read can tell that one was made while it was on its way.
    let saveCount = 0;
    let failures = 0;
    // A save failed and the album has not been read since: what is shown may not be what is saved.
    let outOfSync = false;
    const errors = new Map();
    let reading = null;
    let readWanted = false;
    let readTimer = null;
    let uploadedSignature = '';
    let pollTimer = null;
    let pollDelay = POLL_FIRST_MS;
    let progressAt = Date.now();
    let preparing = -1;
    let keyMoveUntil = 0;
    let keyMoveTimer = null;
    let dragging = false;
    // The next move reported is one a later choice of order has overtaken.
    let dropMove = false;
    let drawTimer = null;

    function showErrors() { errorLine.textContent = Array.from(errors.values()).join(' '); }

    function plural(count, one, many) { return count === 1 ? one : many; }

    function preparingCount(photos) {
        return photos.filter(function (p) { return p.state === 'preparing'; }).length;
    }

    function address(id, size) { return options.base + size + '/' + encodeURIComponent(id) + '/'; }

    // -- Talking to the server ----------------------------------------------------------------

    async function call(path, body) {
        const request = body === undefined ? {} : {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': options.csrftoken },
            body: JSON.stringify(body),
        };
        request.signal = AbortSignal.timeout(TIMEOUT_MS);
        const failed = 'Something went wrong. Reload the page and try again.';
        let response;
        try {
            response = await fetch(options.base + path, request);
        } catch (e) {
            return {
                ok: false,
                error: e.name === 'TimeoutError'
                    ? 'The server took too long to answer.'
                    : 'No connection. Check your network and try again.',
            };
        }
        // A session that ended is answered by the login page.
        if (response.redirected) return { ok: false, error: 'Your session has ended. Sign in again.' };
        const data = await response.json().catch(function () { return null; });
        if (response.ok && data) return { ok: true, data: data };
        return {
            ok: false,
            error: (data && data.error) || failed,
            retryAfter: Number(response.headers.get('Retry-After')) || 0,
        };
    }

    // A move made with the arrow keys is reported, and saved, a moment after the last press.
    function moving() { return Date.now() < keyMoveUntil; }

    function tellSaving() { if (options.onSaving) options.onSaving(saving > 0 || moving()); }

    // `choice` names what is being saved, for its message.
    function save(choice, path, body) {
        saving += 1;
        tellSaving();
        saveCount += 1;
        saves = saves.then(async function () {
            const result = await call(path, body);
            saving -= 1;
            if (result.ok) {
                outOfSync = false;
                errors.delete(choice);
                if (options.onSaved) options.onSaved(choice);
                if (!saving) apply(result.data);
            } else {
                failures += 1;
                outOfSync = true;
                if (!(options.onFailed && options.onFailed(choice))) errors.set(choice, choice + " wasn't saved. " + result.error);
                read();  // Back to what is saved.
            }
            showErrors();
            tellSaving();
        }).catch(function () {});
    }

    async function readOnce() {
        if (saving) return;  // The save's answer is the album.
        const before = saveCount;
        const result = await call('');
        if (before !== saveCount) return;
        if (result.ok) {
            outOfSync = false;
            apply(result.data);
        } else {
            // Asked again later, never sooner than the server says.
            pollDelay = Math.max(result.retryAfter * 1000, Math.min(pollDelay * 2, POLL_MOST_MS));
            schedulePoll(true);
        }
    }

    // One read at a time; one asked for meanwhile follows it.
    function read() {
        readWanted = true;
        if (!reading) {
            reading = (async function () {
                while (readWanted) {
                    readWanted = false;
                    await readOnce();
                }
                reading = null;
            })();
        }
        return reading;
    }

    function apply(data) {
        state = data;
        if (options.onState) options.onState(data);
        const busy = preparingCount(data.photos);
        if (busy !== preparing) {
            pollDelay = POLL_FIRST_MS;
            progressAt = Date.now();
        } else {
            pollDelay = Math.min(pollDelay * 1.5, POLL_MOST_MS);
        }
        preparing = busy;
        draw();
        schedulePoll(false);
    }

    function schedulePoll(retry) {
        window.clearTimeout(pollTimer);
        if (!active || document.hidden || Date.now() - progressAt > POLL_GIVE_UP_MS) return;
        if (retry || preparingCount(state.photos)) pollTimer = window.setTimeout(read, pollDelay);
    }

    document.addEventListener('visibilitychange', function () {
        if (document.hidden) window.clearTimeout(pollTimer);
        else if (active) read();
    });

    // -- Drawing ------------------------------------------------------------------------------

    // The photos as last read, without the files removed since, then those uploaded since.
    function currentPhotos() {
        const present = new Set(files.map(function (f) { return f.id; }));
        const photos = state.photos.filter(function (p) { return present.has(p.id); });
        const read = new Set(photos.map(function (p) { return p.id; }));
        files.forEach(function (f) {
            if (f.uploaded && f.isPhoto && !read.has(f.id)) {
                photos.push({ id: f.id, name: f.name, state: 'preparing' });
            }
        });
        return photos;
    }

    function uploads() {
        if (!options.showUploads) return [];
        return files.filter(function (f) { return !f.uploaded && looksLikePhoto(f); });
    }

    // The cover chosen, while it is still here, else the first photo that can be shown.
    function currentCover(photos) {
        return photos.find(function (p) { return p.id === state.cover; })
            || photos.find(function (p) { return p.state !== 'none'; }) || photos[0] || null;
    }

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

    function button(className, onClick) {
        const node = element('button', className);
        node.type = 'button';
        node.addEventListener('click', onClick);
        return node;
    }

    function makeTile(id) {
        const li = element('li', 'arrange-tile bg-gray-100 dark:bg-gray-700');
        li.dataset.photo = id;
        const picture = element('div', 'absolute inset-0 cursor-pointer');
        if (dragByPicture) picture.setAttribute('data-drag', '');
        picture.addEventListener('click', function () { tick(id, !selected.has(id)); });
        const pick = element('label', CORNER + ' left-1 top-1 cursor-pointer');
        const check = element('input', 'h-4 w-4 rounded');
        check.type = 'checkbox';
        check.addEventListener('change', function () { tick(id, check.checked); });
        pick.appendChild(check);
        const handle = element('span', CORNER + ' right-1 top-1 cursor-move');
        handle.setAttribute('role', 'button');
        handle.setAttribute('tabindex', '0');
        handle.setAttribute('data-drag', '');
        handle.setAttribute('data-handle', '');
        handle.title = 'Drag to move';
        handle.appendChild(icon('fas fa-grip-vertical'));
        const added = element('span', 'arrange-new pointer-events-none absolute left-1.5 bottom-1.5 rounded-full bg-sage-100 px-2 py-0.5 text-xs font-medium text-sage-800', 'New');
        const label = element('span', FOOT + ' justify-center py-1 pointer-events-none');
        label.append(icon('fas fa-star mr-1.5'), 'Cover');
        const actions = element('span', FOOT + ' arrange-actions');
        const star = button('min-w-0 flex-1 truncate rounded px-1 py-1 text-left hover:underline', function () {
            setCover(id);
            focusTile(id);  // The button goes: this is the cover now.
        });
        star.append(icon('far fa-star mr-1'), 'Set as cover');
        const isCover = element('span', 'min-w-0 flex-1 truncate px-1 py-1');
        isCover.append(icon('fas fa-star mr-1'), 'Cover');
        const bin = button('shrink-0 rounded px-2 py-1 hover:bg-white/20', function () { askRemove([id]); });
        bin.title = 'Remove';
        bin.appendChild(icon('fas fa-trash'));
        actions.append(star, isCover, bin);
        li.append(picture, pick, handle, added, label, actions);
        return {
            li: li, picture: picture, check: check, handle: handle, added: added, label: label,
            star: star, isCover: isCover, bin: bin, shown: '',
        };
    }

    // A photo that can't be shown: its name, and why.
    function namedMessage(photoName, why) {
        const message = element('span', TILE_MESSAGE);
        message.append(element('span', 'w-full truncate', photoName), element('span', 'font-medium', why));
        return message;
    }

    function drawPicture(tile, photo) {
        const signature = JSON.stringify([photo.state, photo.name]);
        if (tile.shown === signature) return;
        tile.shown = signature;
        tile.picture.textContent = '';
        if (photo.state === 'ready') {
            const img = element('img', 'h-full w-full object-cover');
            const url = address(photo.id, 'thumb');
            let tries = 0;
            // Asked for once more after a while, then named instead of left as a broken image.
            img.addEventListener('error', function () {
                tries += 1;
                if (tries > 1) {
                    if (img.isConnected) img.replaceWith(namedMessage(photo.name, 'Not loaded'));
                    return;
                }
                window.setTimeout(function () { img.src = url + '?again=1'; }, THUMB_RETRY_MS);
            });
            img.src = url;
            img.alt = photo.name;
            img.loading = 'lazy';
            img.draggable = false;
            tile.picture.appendChild(img);
            return;
        }
        if (photo.state === 'preparing') {
            const message = element('span', TILE_MESSAGE);
            message.append(icon('fas fa-circle-notch fa-spin'), element('span', 'sr-only', 'Preparing ' + photo.name));
            tile.picture.appendChild(message);
        } else {
            tile.picture.appendChild(namedMessage(photo.name, 'No preview'));
        }
    }

    function drawTile(tile, photo, cover, isNew) {
        drawPicture(tile, photo);
        const isCover = !!cover && photo.id === cover.id;
        tile.li.classList.toggle('is-cover', isCover);
        tile.li.classList.toggle('is-selected', selected.has(photo.id));
        tile.check.checked = selected.has(photo.id);
        tile.check.setAttribute('aria-label', 'Select ' + photo.name);
        tile.label.hidden = !isCover;
        tile.isCover.hidden = !isCover;
        tile.star.hidden = isCover;
        tile.added.hidden = !isNew || isCover;
        tile.handle.dataset.name = photo.name;
        tile.handle.setAttribute('aria-label', 'Move ' + photo.name + '. Use the arrow keys.');
        tile.star.setAttribute('aria-label', 'Set ' + photo.name + ' as the cover');
        tile.bin.setAttribute('aria-label', 'Remove ' + photo.name);
    }

    // A file on its way, after the photos. It can't be moved or ticked yet.
    function makeUploadTile() {
        const li = element('li', 'arrange-tile bg-gray-100 dark:bg-gray-700');
        li.setAttribute('data-upload', '');
        return { li: li, shown: '' };
    }

    function drawUploadTile(tile, file) {
        const stopped = !!(file.error || file.action);
        const signature = JSON.stringify([file.name, stopped, file.action, stopped && file.status]);
        if (tile.shown !== signature) {
            tile.shown = signature;
            const hadFocus = tile.li.contains(document.activeElement);
            const message = element('span', TILE_MESSAGE.replace('pt-8 pb-6', 'p-2'));
            message.appendChild(element('span', 'w-full truncate', file.name));
            tile.status = element('span', 'my-1 tabular-nums' + (file.error ? ' text-red-700 dark:text-red-300' : ''));
            message.appendChild(tile.status);
            tile.fill = null;
            if (stopped) {
                const again = button('underline', function () { options.retry(file.id); });
                again.textContent = file.action === 'retry' ? 'Retry' : 'Choose the file';
                again.setAttribute('aria-label', again.textContent + ': ' + file.name);
                message.appendChild(again);
            } else {
                const track = element('span', 'h-1.5 w-full max-w-[8rem] rounded-full bg-gray-200 dark:bg-gray-600');
                tile.fill = element('span', 'block h-full rounded-full bg-sage-400');
                track.appendChild(tile.fill);
                message.appendChild(track);
            }
            const discard = button('mt-1 underline', function () {
                options.removeFiles([file.id]);
                grid.focus();
            });
            discard.textContent = stopped ? 'Discard' : 'Cancel';
            discard.setAttribute('aria-label', discard.textContent + ': ' + file.name);
            message.appendChild(discard);
            tile.li.replaceChildren(message);
            if (hadFocus) message.querySelector('button').focus();
        }
        // In place: a button redrawn under the pointer would swallow the click.
        tile.status.textContent = file.status;
        if (tile.fill) tile.fill.style.width = file.progress + '%';
    }

    // Which uploads stopped and why, in words: a tile has no room for it.
    function drawUploadErrors(pending) {
        const list = byId('album-upload-errors');
        const stopped = pending.filter(function (file) { return file.error; });
        const lines = stopped.slice(0, MOST_ERRORS).map(function (file) {
            return file.error.includes(file.name) ? file.error : file.name + ': ' + file.error;
        });
        if (stopped.length > MOST_ERRORS) lines.push('And ' + (stopped.length - MOST_ERRORS) + ' more.');
        if (list.dataset.shown === lines.join('\n')) return;
        list.dataset.shown = lines.join('\n');
        list.replaceChildren.apply(list, lines.map(function (line) { return element('li', 'break-words', line); }));
    }

    function drawGrid(photos, cover) {
        // Not under a move that hasn't been reported yet: it would put the photo back.
        window.clearTimeout(drawTimer);
        if (dragging || moving()) {
            drawTimer = window.setTimeout(draw, 300);
            return;
        }
        const focused = grid.contains(document.activeElement) ? document.activeElement : null;
        const pending = uploads();
        drawUploadErrors(pending);
        const wanted = new Set(photos.concat(pending).map(function (p) { return p.id; }));
        tiles.forEach(function (tile, id) {
            // An upload that finished gets a photo's tile.
            if (!wanted.has(id) || (tile.li.hasAttribute('data-upload') && photos.some(function (p) { return p.id === id; }))) {
                tile.li.remove();
                tiles.delete(id);
            }
        });
        const isNew = new Set(files.filter(function (f) { return f.isNew; }).map(function (f) { return f.id; }));
        photos.concat(pending).forEach(function (item, index) {
            const upload = index >= photos.length;
            let tile = tiles.get(item.id);
            if (!tile) {
                tile = upload ? makeUploadTile() : makeTile(item.id);
                tiles.set(item.id, tile);
            }
            if (upload) drawUploadTile(tile, item);
            else drawTile(tile, item, cover, isNew.has(item.id) && options.showUploads);
            if (grid.children[index] !== tile.li) grid.insertBefore(tile.li, grid.children[index] || null);
        });
        // Moving a node drops the focus it holds.
        if (focused && focused.isConnected && document.activeElement !== focused) focused.focus();
        if (typeof window.initSortableList === 'function' && photos.length) {
            window.initSortableList(grid, {
                handle: '[data-drag]',
                item: 'li[data-photo]',
                horizontalKeys: true,
                label: function (handle, item) { return item.querySelector('[data-handle]').dataset.name || 'Photo'; },
                liveRegion: status,
                onReorder: moved,
            });
        }
    }

    function moved(container, items, info) {
        keyMoveUntil = 0;
        dragging = false;
        if (dropMove) {
            dropMove = false;
            tellSaving();
            draw();  // Back to the order chosen since.
            return;
        }
        const wasManual = state.sort === 'manual';
        if (!wasManual) {
            // After the move's own announcement, which a key press has already made.
            status.textContent = (info.viaKeyboard ? status.textContent + ' ' : '')
                + 'The order is now manual.';
        }
        saveOrder(items.map(function (li) { return li.dataset.photo; }));
    }

    function saveOrder(ids) {
        state.sort = 'manual';
        state.photos.sort(function (a, b) { return ids.indexOf(a.id) - ids.indexOf(b.id); });
        draw();
        save('The order', 'order/', { file_ids: ids });
    }

    function drawBar() {
        const count = selected.size;
        bar.hidden = !active || !count;
        byId('album-bar-space').hidden = bar.hidden;
        byId('album-bar-count').textContent = count + ' selected';
        bar.querySelector('[data-bar="cover"]').hidden = count !== 1;
    }

    function draw() {
        const photos = active ? currentPhotos() : [];
        const here = new Set(photos.map(function (p) { return p.id; }));
        selected.forEach(function (id) { if (!here.has(id)) selected.delete(id); });
        const cover = currentCover(photos);
        drawBar();
        options.onDraw(photos, cover);
        if (!active) return;
        byId('album-order').hidden = !photos.length;
        grid.hidden = !photos.length && !uploads().length;
        byId('album-grid-help').hidden = !photos.length;
        document.querySelectorAll('[data-change-cover]').forEach(function (opener) {
            opener.disabled = !photos.some(function (p) { return p.state === 'ready'; });
            opener.classList.toggle('opacity-50', opener.disabled);
        });
        document.querySelectorAll('[data-sort]').forEach(function (choice) {
            choice.setAttribute('aria-pressed', choice.dataset.sort === state.sort ? 'true' : 'false');
        });
        drawGrid(photos, cover);
    }

    // Shows a photo's low-res copy in `img`, or nothing while it has none.
    function showCopy(img, photo) {
        const url = photo && photo.state === 'ready' ? address(photo.id, 'low') : '';
        img.hidden = !url;
        if (url && img.getAttribute('src') !== url) img.src = url;
    }

    // -- Ticked photos -------------------------------------------------------------------------

    function tick(id, on) {
        if (on) selected.add(id);
        else selected.delete(id);
        // Not `draw()`, which waits while a press may still become a drag.
        const tile = tiles.get(id);
        tile.li.classList.toggle('is-selected', on);
        tile.check.checked = on;
        drawBar();
    }

    async function moveReported() {
        while (moving()) {
            await new Promise(function (resolve) { window.setTimeout(resolve, 50); });
        }
    }

    async function moveSelected(toStart) {
        await moveReported();  // Else it would be saved after this one, and undo it.
        const ids = currentPhotos().map(function (p) { return p.id; });
        const picked = ids.filter(function (id) { return selected.has(id); });
        const rest = ids.filter(function (id) { return !selected.has(id); });
        selected.clear();
        saveOrder(toStart ? picked.concat(rest) : rest.concat(picked));
        status.textContent = picked.length + plural(picked.length, ' photo', ' photos') + ' moved to the '
            + (toStart ? 'start' : 'end') + '. The order is now manual.';
        focusTile(picked[0]);
    }

    function focusTile(id) {
        const tile = tiles.get(id);
        (tile && tile.check ? tile.check : grid).focus();
    }

    async function askRemove(ids) {
        const photos = currentPhotos();
        const names = photos.filter(function (p) { return ids.includes(p.id); }).map(function (p) { return p.name; });
        const n = names.length;
        if (!n) return;
        const place = photos.findIndex(function (p) { return p.id === ids[0]; });
        if (n >= photos.length) {
            await window.askToRemove({
                title: plural(n, 'This is the only photo', 'These are all the photos'),
                body: 'An album needs at least one photo. ' + (options.sent
                    ? 'Add another one first, or delete the whole transfer from Your transfers.'
                    : 'Add another one first, or untick Photo album.'),
                blocked: true,
            });
            return;
        }
        const cover = currentCover(photos);
        const ok = await window.askToRemove({
            title: plural(n, 'Remove photo', 'Remove ' + n + ' photos'),
            body: plural(n, names[0] + ' is', 'These ' + n + ' photos are') + ' deleted for good.'
                + (options.sent ? ' Anyone who already downloaded ' + plural(n, 'it keeps it.', 'them keeps them.') : '')
                + (cover && ids.includes(cover.id) ? ' The cover goes too, so the first photo becomes the cover.' : ''),
        });
        if (!ok) return;
        if (!await options.removeFiles(ids)) {
            byId('upload-error').scrollIntoView({ block: 'center' });
            return;
        }
        status.textContent = 'Removed ' + n + plural(n, ' photo.', ' photos.');
        const left = currentPhotos();
        const next = left[Math.min(place, left.length - 1)];
        focusTile(next && next.id);
    }

    bar.addEventListener('click', function (event) {
        const pressed = event.target.closest('[data-bar]');
        if (!pressed) return;
        const ids = Array.from(selected);
        const what = pressed.dataset.bar;
        if (what === 'remove') {
            askRemove(ids);
            return;
        }
        if (what === 'start' || what === 'end') {
            moveSelected(what === 'start');
            return;
        }
        selected.clear();
        if (what === 'cover') setCover(ids[0]);
        else draw();
        focusTile(ids[0]);
    });

    // -- The cover -----------------------------------------------------------------------------

    function setCover(id) {
        const photo = currentPhotos().find(function (p) { return p.id === id; });
        if (!photo) return;
        state.cover = id;
        state.cover_chosen = true;
        draw();
        status.textContent = photo.name + ' is now the cover.';
        save('The cover', 'cover/', { file_id: id });
    }

    function drawCandidate() {
        byId('cover-grid').querySelectorAll('button').forEach(function (choice) {
            const on = choice.dataset.id === candidate;
            choice.setAttribute('aria-pressed', on ? 'true' : 'false');
            choice.classList.toggle('ring-2', on);
            choice.lastElementChild.hidden = !on;
        });
        const photo = currentPhotos().find(function (p) { return p.id === candidate; });
        showCopy(byId('cover-page-image'), photo);
        showCopy(byId('cover-email-image'), photo);
    }

    function openCover() {
        const photos = currentPhotos().filter(function (p) { return p.state === 'ready'; });
        const cover = currentCover(photos);
        if (!cover) return;
        candidate = cover.id;
        byId('cover-grid').replaceChildren.apply(byId('cover-grid'), photos.map(function (photo) {
            const li = element('li');
            const choice = button('relative block aspect-square w-full overflow-hidden rounded-lg bg-gray-100 dark:bg-gray-700 ring-sage-400 ring-offset-2 ring-offset-white dark:ring-offset-gray-800', function () {
                candidate = photo.id;
                drawCandidate();
            });
            choice.dataset.id = photo.id;
            choice.setAttribute('aria-label', photo.name);
            const img = element('img', 'h-full w-full object-cover');
            img.src = address(photo.id, 'thumb');
            img.alt = '';
            img.loading = 'lazy';
            const mark = element('span', 'absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-full bg-primary text-xs text-primary-on');
            mark.appendChild(icon('fas fa-check'));
            choice.append(img, mark);
            li.appendChild(choice);
            return li;
        }));
        document.querySelectorAll('[data-cover-title]').forEach(function (node) {
            node.textContent = options.title() || 'Photo album';
        });
        byId('cover-email').hidden = options.hasPassword();
        byId('cover-no-email').hidden = !options.hasPassword();
        drawCandidate();
        dialog.showModal();
        const chosen = byId('cover-grid').querySelector('[aria-pressed="true"]');
        chosen.focus();
    }

    // As `album_cover` cuts it: a photo taller than 4:3 loses its top and bottom.
    byId('cover-email-image').addEventListener('load', function (event) {
        const img = event.target;
        img.style.aspectRatio = String(Math.max(img.naturalWidth / img.naturalHeight, 4 / 3));
    });
    document.querySelectorAll('[data-change-cover]').forEach(function (opener) {
        opener.addEventListener('click', openCover);
    });
    byId('cover-cancel').addEventListener('click', function () { dialog.close(); });
    byId('cover-save').addEventListener('click', function () {
        dialog.close();
        setCover(candidate);
    });
    dialog.addEventListener('click', function (event) {
        if (event.target === dialog) dialog.close();
    });

    // -- The order -----------------------------------------------------------------------------

    document.querySelectorAll('[data-sort]').forEach(function (choice) {
        choice.addEventListener('click', function () {
            const chosen = choice.dataset.sort;
            // An arrow-key move is reported a moment after the key: an order chosen since wins.
            // Manual keeps the move, which is saved after it.
            if (moving() && chosen !== 'manual') {
                dropMove = true;
                keyMoveUntil = 0;
            }
            if (state.sort === chosen) {
                draw();
                return;
            }
            state.sort = chosen;
            draw();
            save('The order', 'sort/', { sort: chosen });
        });
    });
    grid.addEventListener('keydown', function (event) {
        if (event.key.indexOf('Arrow') === 0 && event.target.closest('[data-handle]')) {
            keyMoveUntil = Date.now() + KEY_MOVE_MS;
            dropMove = false;
            tellSaving();
            // A key that moved nothing (already first) is never reported.
            window.clearTimeout(keyMoveTimer);
            keyMoveTimer = window.setTimeout(tellSaving, KEY_MOVE_MS + 50);
        }
    });
    grid.addEventListener('pointerdown', function (event) {
        if (!event.target.closest('[data-drag]')) return;
        dragging = true;
        dropMove = false;
    });
    ['pointerup', 'dragend', 'drop', 'touchend', 'touchcancel'].forEach(function (name) {
        document.addEventListener(name, function () {
            // After SortableJS has reported the move.
            window.setTimeout(function () { dragging = false; }, 0);
        }, true);
    });

    // -- For the page --------------------------------------------------------------------------

    function filesChanged(list) {
        files = list;
        const signature = JSON.stringify(list.map(function (f) {
            return [f.id, f.name, f.uploaded, f.active].concat(
                options.showUploads ? [f.status, f.progress, f.error, f.action] : []
            );
        }));
        if (signature === filesSignature) return;
        filesSignature = signature;
        draw();
        // Only a finished file, its name or a removal changes the album; several uploads finishing
        // together are one read.
        const uploaded = JSON.stringify(list.filter(function (f) { return f.uploaded; }).map(function (f) {
            return [f.id, f.name];
        }));
        if (uploaded === uploadedSignature) return;
        uploadedSignature = uploaded;
        if (started && active && !readTimer) {
            readTimer = window.setTimeout(function () {
                readTimer = null;
                progressAt = Date.now();
                read();
            }, 600);
        }
    }

    async function settled() {
        await moveReported();
        let last;
        do {
            last = saves;
            await last;
        } while (last !== saves);
    }

    // The upload script reports the files as it starts, after this returns.
    window.setTimeout(function () {
        started = true;
        draw();
        if (active) schedulePoll(false);
    }, 0);

    return {
        state: function () { return state; },
        setActive: function (on) {
            // Every answer says so again; only switching it on starts the wait for the photos anew.
            if (on && !active) progressAt = Date.now();
            if (!on) window.clearTimeout(pollTimer);
            active = on;
        },
        filesChanged: filesChanged,
        draw: draw,
        save: save,
        read: read,
        settled: settled,
        showCopy: showCopy,
        preparingCount: preparingCount,
        failures: function () { return failures; },
        outOfSync: function () { return outOfSync; },
        // A choice wasn't saved, and its message is still up.
        unsaved: function () { return errors.size > 0; },
        saving: function () { return saving > 0 || moving(); },
        setError: function (choice, text) {
            if (text) errors.set(choice, text);
            else errors.delete(choice);
            showErrors();
        },
    };
}

// Before the server has read the file: what the browser or its name says.
function looksLikePhoto(file) {
    return (file.type || '').indexOf('image/') === 0 || /\.(jpe?g|png|webp|gif|hei[cf])$/i.test(file.name);
}
