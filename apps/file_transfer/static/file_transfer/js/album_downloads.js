/**
 * Selecting and downloading on the photo album page (issue #491): the part of `album.js`'s
 * component with the check boxes, the bar they open, "Download all", the zip being made and "Save to
 * Photos". Loaded before `album.js`, which puts the parts together (so no getters here).
 *
 * One photo downloads directly. Several are asked for as a zip (`album/zip/`), whose state is asked
 * again until it is ready; the zip counts as a download only when it is taken, and only in high res.
 *
 * "Save to Photos" shares the photo as a file, which is how a phone's own Photos app takes one. A
 * page may only open the share sheet right after a tap, and the photo has to be fetched first, so
 * when that took too long a "Ready" button asks for one more tap. An original counts as a download when it
 * is fetched: the phone is asked first whether it takes such a file, one is fetched at a time, and the
 * last one is kept, so trying again doesn't fetch it twice.
 */
window.albumDownloads = function () {
    const POLL_MS = 2000;
    // After about 5 minutes the page stops asking by itself.
    const MAX_POLLS = 150;

    let base = '';
    let csrf = '';
    // The photo last ticked: Shift selects from there.
    let last = null;
    let pollTimer = null;
    let polls = 0;

    function plural(count, one, many) { return count + ' ' + (count === 1 ? one : many); }

    // The same as Django's `filesizeformat`.
    function size(bytes) {
        const units = [['GB', 1024 ** 3], ['MB', 1024 ** 2], ['KB', 1024]];
        const unit = units.find((u) => bytes >= u[1]);
        return unit ? (bytes / unit[1]).toFixed(1) + ' ' + unit[0] : plural(bytes, 'byte', 'bytes');
    }

    // Phones only: a computer's share sheet has no photo library to offer.
    function canSave() {
        if (!navigator.canShare || !window.matchMedia('(pointer: coarse)').matches) return false;
        return navigator.canShare({ files: [new File([''], 'photo.jpg', { type: 'image/jpeg' })] });
    }

    // Every photo library takes a JPEG; not all take the WebP the low-res copies are.
    async function asJpeg(blob) {
        const bitmap = await createImageBitmap(blob);
        const canvas = document.createElement('canvas');
        canvas.width = bitmap.width;
        canvas.height = bitmap.height;
        const context = canvas.getContext('2d');
        context.fillStyle = '#fff';  // What was transparent.
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(bitmap, 0, 0);
        return new Promise((resolve, reject) => {
            canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('no JPEG'))), 'image/jpeg', 0.92);
        });
    }

    return {
        selected: [],
        downloadMenu: false,
        // The zip asked for: {state: building|slow|ready|failed, text, download, check, again}.
        job: null,
        photoMenu: false,
        canSaveToPhotos: canSave(),
        // The photo being fetched for "Save to Photos", and the last one that was: {id, quality, file}.
        saving: null,
        prepared: null,
        saveReady: false,

        startDownloads(pageAddress, token) {
            base = pageAddress;
            csrf = token;
        },

        // -- Selecting ------------------------------------------------------------------------

        pickable(photo) {
            return photo.state === 'ready' || (photo.state === 'none' && this.originals);
        },
        isSelected(photo) { return this.selected.includes(photo.id); },
        chosen() { return this.photos.filter((p) => this.isSelected(p)); },
        allSelected() {
            const all = this.photos.filter((p) => this.pickable(p));
            return all.length > 0 && all.every((p) => this.isSelected(p));
        },
        toggleAll() {
            this.selected = this.allSelected()
                ? [] : this.photos.filter((p) => this.pickable(p)).map((p) => p.id);
            last = null;
        },
        clearSelection() {
            const from = last;
            this.selected = [];
            last = null;
            this.leaveBar(from);
        },
        // Tick or untick a photo; with Shift, every one from the last ticked to this.
        pick(photo, on, range) {
            const from = range && last ? this.photos.findIndex((p) => p.id === last) : -1;
            const to = this.photos.indexOf(this.find(photo.id));
            const low = Math.min(from === -1 ? to : from, to);
            const high = Math.max(from, to);
            const ids = this.photos.slice(low, high + 1)
                .filter((p) => this.pickable(p)).map((p) => p.id);
            const kept = this.selected.filter((id) => !ids.includes(id));
            this.selected = on ? kept.concat(ids) : kept;
            last = photo.id;
        },
        // While photos are selected, a tap on one selects it instead of opening it.
        tapPhoto(photo, event) {
            if (this.selected.length) this.pick(photo, !this.isSelected(photo), event.shiftKey);
            else this.openFromGrid(photo);
        },

        // The bar's buttons come and go: a keyboard follows into the bar, and back to the photos.
        enterBar(tries = 20) {
            const bar = this.$refs.bar;
            bar.focus({ preventScroll: true });
            if (document.activeElement !== bar && tries) {
                window.setTimeout(() => this.enterBar(tries - 1), 30);  // Not shown yet.
            }
        },
        leaveBar(photoId) {
            if (this.open !== null) return;
            const back = document.getElementById('photo-' + photoId) || this.$refs.selectAll;
            back.focus({ preventScroll: true });
        },

        preparingText() {
            const waiting = this.photos.filter((p) => p.state === 'preparing').length;
            return waiting ? plural(waiting, 'photo is', 'photos are')
                + ' still being prepared, so low res downloads leave '
                + (waiting === 1 ? 'it' : 'them') + ' out for now.' : '';
        },
        withCopy(photos) { return photos.filter((p) => p.state === 'ready'); },
        lowSize(photos) {
            return size(this.withCopy(photos).reduce((sum, p) => sum + p.low_bytes, 0));
        },
        highSize(photos) { return size(photos.reduce((sum, p) => sum + p.high_bytes, 0)); },
        everythingSize() { return size(this.everythingBytes); },

        // -- Downloading ----------------------------------------------------------------------

        address(photo, quality) {
            const id = encodeURIComponent(photo.id);
            return quality === 'low' ? base + 'album/' + id + '/low/download/' : base + 'files/' + id + '/';
        },
        downloadPhoto(photo, quality) {
            this.closePhotoMenu();
            const link = document.createElement('a');
            link.href = this.address(photo, quality);
            link.click();
        },
        downloadSelected(quality) {
            const photos = quality === 'low' ? this.withCopy(this.chosen()) : this.chosen();
            if (photos.length === 1) {
                this.downloadPhoto(photos[0], quality);
                this.clearSelection();
                return;
            }
            this.askForZip(quality, this.chosen().map((p) => p.id));
        },
        downloadAll(quality) {
            this.downloadMenu = false;
            if (quality === 'high') this.askForZip('high', null);
            else this.askForZip('low', this.photos.map((p) => p.id));
        },

        async askForZip(quality, ids) {
            window.clearTimeout(pollTimer);
            polls = 0;
            const again = () => this.askForZip(quality, ids);
            this.job = { state: 'building', text: 'Preparing your zip...', again: again };
            const asked = this.job;
            this.enterBar();
            let response = null;
            try {
                response = await fetch(base + 'album/zip/', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf },
                    body: JSON.stringify({ quality: quality, file_ids: ids }),
                });
            } catch (e) { /* no connection */ }
            await this.zipAnswered(asked, response, again);
        },
        async checkZip() {
            const job = this.job;
            if (!job) return;
            let response = null;
            try {
                response = await fetch(job.check);
            } catch (e) { /* no connection: asked again */ }
            if (this.job !== job) return;
            if (!response) this.waitForZip();
            else await this.zipAnswered(job, response, job.again, job.missing);
        },
        // `asked` is the zip this answers: another may have been asked for since, or none.
        async zipAnswered(asked, response, again, known) {
            const data = response ? await response.json().catch(() => null) : null;
            if (this.job !== asked) return;
            if (!response || !response.ok || !data || data.status === 'failed') {
                const gone = response && (response.status === 403 || response.status === 404);
                this.job = {
                    state: 'failed', again: gone ? null : again,
                    text: gone ? 'This album has changed or is no longer available. Reload the page.'
                        : (data && data.error) || (response ? "The zip couldn't be made."
                            : 'No connection. Check your network and try again.'),
                };
                return;
            }
            const missing = known || { never: data.left_out, yet: data.preparing };
            const ready = data.status === 'ready';
            this.job = {
                state: ready ? 'ready' : 'building', again: again, missing: missing,
                check: data.check, download: data.download,
                text: ready
                    ? 'Your zip is ready: ' + [
                        data.photos === null ? 'everything' : plural(data.photos, 'photo', 'photos'),
                        data.size,
                    ].filter(Boolean).join(', ') + '.' + (missing.yet
                        ? ' ' + plural(missing.yet, 'photo is', 'photos are')
                            + ' still being prepared and not in it.' : '') + (missing.never
                        ? ' ' + plural(missing.never, 'photo has', 'photos have')
                            + ' no low res copy.' : '')
                    : 'Preparing ' + (data.photos === null ? 'everything'
                        : plural(data.photos, 'photo', 'photos')) + '...',
            };
            if (!ready) this.waitForZip();
        },
        waitForZip() {
            polls += 1;
            if (polls > MAX_POLLS) {
                this.job.state = 'slow';
                this.job.text = 'Still preparing the zip. This is taking longer than usual.';
                return;
            }
            pollTimer = window.setTimeout(() => this.checkZip(), POLL_MS);
        },
        closeZip() {
            window.clearTimeout(pollTimer);
            this.job = null;
            if (this.selected.length) this.enterBar();
            else this.leaveBar(last);
        },
        // The browser takes the zip from the link; the page is done with it.
        zipTaken() {
            window.setTimeout(() => {
                this.closeZip();
                this.clearSelection();
            }, 0);
        },

        // -- Save to Photos ---------------------------------------------------------------------

        openPhotoMenu() {
            this.photoMenu = true;
            this.pause();  // The slideshow would take the photo away.
        },
        closePhotoMenu() {
            const inside = this.$refs.photoMenu.contains(document.activeElement);
            this.photoMenu = false;
            if (inside) this.$refs.photoMenuButton.focus();
        },
        leavePhoto() {
            this.closePhotoMenu();
            this.saveReady = false;
        },
        // Whether this phone takes the original. Not every one takes HEIC from a page.
        canSaveOriginal(photo) {
            return !!photo && navigator.canShare({
                files: [new File([''], photo.name, { type: photo.type })],
            });
        },
        async saveToPhotos(quality) {
            const photo = this.current();
            this.closePhotoMenu();
            const kept = this.prepared;
            const again = !!kept && kept.id === photo.id && kept.quality === quality;
            if (!again) {
                if (this.saving) {
                    if (this.saving !== photo.id) this.say('Another photo is still being prepared.');
                    return;
                }
                this.saving = photo.id;
                let file;
                try {
                    const response = await fetch(this.address(photo, quality));
                    // A page is an answer too: the password again, say.
                    const kind = response.headers.get('Content-Type') || '';
                    if (!response.ok || kind.startsWith('text/html')) throw new Error('refused');
                    let blob = await response.blob();
                    let name = photo.name;
                    let type = photo.type;
                    if (quality === 'low') {
                        blob = await asJpeg(blob);
                        name = name.replace(/\.[^.]*$/, '') + '.jpg';
                        type = 'image/jpeg';
                    }
                    file = new File([blob], name, { type: type });
                } catch (e) {
                    if (this.open === photo.id) this.say("The photo couldn't be loaded. Try again.");
                    return;
                } finally {
                    this.saving = null;
                }
                if (!navigator.canShare({ files: [file] })) {
                    this.say("This phone can't save this kind of file to Photos. Download it instead.");
                    return;
                }
                this.prepared = { id: photo.id, quality: quality, file: file };
                if (this.open !== photo.id) return;
            }
            await this.share(again);
        },
        // `tapped`: straight from a tap, so a refusal isn't about the time that went by.
        async share(tapped) {
            this.toast = '';
            try {
                await navigator.share({ files: [this.prepared.file] });
                this.saveReady = false;
            } catch (e) {
                // Too long since the tap: one more is needed. Closing the sheet is no error.
                this.saveReady = e.name === 'NotAllowedError' && !tapped;
                if (!this.saveReady && e.name !== 'AbortError') {
                    this.say("The photo couldn't be saved to Photos. Download it instead.");
                }
            }
        },
    };
};
