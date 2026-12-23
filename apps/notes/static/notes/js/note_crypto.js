/*
 * The encryption of encrypted notes (issue #468): `NoteCrypto`, everything done with the browser's own
 * WebCrypto and nothing sent anywhere. The server only ever stores what these functions return.
 *
 * How it fits together
 *
 *   note key     256 random bits, one per note. It encrypts the note's text and every earlier version.
 *   a password   -> PBKDF2 (slow on purpose, with a random salt) -> HKDF -> two independent values:
 *                  - the wrapping key, which encrypts ("wraps") the note key;
 *                  - the access token, which a share link's visitor sends so that the server can tell a
 *                    right password from a wrong one (and limit the guesses) without receiving it. It
 *                    reveals nothing about the wrapping key.
 *   The note key is stored only wrapped: once with the owner's password and once per share link with
 *   that link's. Changing a password wraps the same key again; the text isn't touched.
 *
 * What is stored (JSON; bytes are base64url without padding)
 *
 *   an encrypted text   {v: 1, alg: 'A256GCM', iv, ct}
 *   a password's
 *   parameters          {kdf: 'PBKDF2-SHA256', iterations, salt}
 *   a wrapped key       {v: 1, alg: 'A256GCM', kdf: {the parameters}, iv, ct}
 *
 * Rules worth not breaking
 *
 *   - A new random IV for every encryption (`encryptText` and `wrap` make it; there is no way to pass
 *     one in). Reusing an IV with the same key breaks AES-GCM.
 *   - What each ciphertext is for is authenticated with it (the `additionalData` labels), and so are the
 *     parameters of a wrapped key: a text can't be passed off as a key, nor the parameters changed.
 *   - The parameters come from the server, so they are not trusted: fewer than `ITERATIONS_MIN` rounds
 *     is refused (someone who can write to the database could otherwise weaken the password's
 *     protection the next time it is typed), and so is an absurd number (a frozen browser).
 *   - The text is padded to a multiple of `PAD_BLOCK` bytes before it is encrypted, because a
 *     ciphertext is exactly as long as its text and a note that holds one password would otherwise
 *     give its length away.
 *   - Changing any of this needs a new `v` that reads the old one. `apps/notes/tests/crypto_vectors.json`
 *     holds fixed vectors, checked here and by an independent implementation in Python.
 *
 * What it can't protect against:
 *
 *   - A weak password: whoever has the stored values can guess offline, without limits.
 *   - A server that sends a changed copy of this file.
 *   - Someone who once had the note key (from an old password or a share link) and later gets what is
 *     stored: the key is the same for the note's whole life.
 *   - Someone who can write to the database and puts an earlier version of the note back: which version
 *     a text is isn't authenticated, which is also what lets the owner restore one without a password.
 *
 * Errors: `NoteCrypto.WrongPassword`, `NoteCrypto.Damaged` (what is stored isn't what was written) and
 * `NoteCrypto.Unsupported` (no WebCrypto, as on a page without https; or a newer format).
 */
(function (root) {
    'use strict';

    const VERSION = 1;
    const ALGORITHM = 'A256GCM';
    const KDF = 'PBKDF2-SHA256';
    const ITERATIONS = 600000;
    const ITERATIONS_MIN = 600000;
    const ITERATIONS_MAX = 10000000;
    const KEY_BYTES = 32;
    const SALT_BYTES = 16;
    const SALT_BYTES_MAX = 64;
    const IV_BYTES = 12;
    const TAG_BYTES = 16;
    const PAD_BLOCK = 256;

    const LABEL_TEXT = 'ziptrigo/notes/v1/text';
    const LABEL_KEY = 'ziptrigo/notes/v1/key';
    const LABEL_WRAPPING = 'ziptrigo/notes/v1/wrapping-key';
    const LABEL_ACCESS = 'ziptrigo/notes/v1/access-token';

    class WrongPassword extends Error {
        constructor() { super('That password does not open this note.'); this.name = 'WrongPassword'; }
    }
    class Damaged extends Error {
        constructor() { super('This note could not be decrypted: what is stored is damaged.'); this.name = 'Damaged'; }
    }
    class Unsupported extends Error {
        constructor(message) { super(message); this.name = 'Unsupported'; }
    }

    // -- Bytes ------------------------------------------------------------------------------------

    const utf8 = (text) => new TextEncoder().encode(text);

    function toBase64Url(bytes) {
        let binary = '';
        for (const byte of bytes) binary += String.fromCharCode(byte);
        return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    }

    function fromBase64Url(text) {
        if (typeof text !== 'string' || !/^[A-Za-z0-9_-]*$/.test(text)) throw new Damaged();
        let binary;
        try {
            binary = atob(text.replace(/-/g, '+').replace(/_/g, '/'));
        } catch (_) {
            throw new Damaged();
        }
        return Uint8Array.from(binary, (character) => character.charCodeAt(0));
    }

    /** The text as UTF-8, then 0x80, then zeros up to a multiple of `PAD_BLOCK` (ISO/IEC 7816-4). */
    function pad(text) {
        const bytes = utf8(text);
        const padded = new Uint8Array(Math.ceil((bytes.length + 1) / PAD_BLOCK) * PAD_BLOCK);
        padded.set(bytes);
        padded[bytes.length] = 0x80;
        return padded;
    }

    function unpad(padded) {
        let end = padded.length - 1;
        while (end >= 0 && padded[end] === 0) end -= 1;
        if (end < 0 || padded[end] !== 0x80) throw new Damaged();
        try {
            return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(padded.subarray(0, end));
        } catch (_) {
            throw new Damaged();
        }
    }

    // -- Checks on what the server sent -----------------------------------------------------------

    function subtle() {
        const available = root.crypto && root.crypto.subtle;
        if (!available) throw new Unsupported('This browser cannot decrypt notes here. Open the page over https.');
        return available;
    }

    function randomBytes(count) {
        subtle();
        return root.crypto.getRandomValues(new Uint8Array(count));
    }

    /** The IV and ciphertext of a stored value, after checking its version and shape. */
    function openEnvelope(stored) {
        if (!stored || typeof stored !== 'object') throw new Damaged();
        if (Number.isInteger(stored.v) && stored.v > VERSION) {
            throw new Unsupported('This note was encrypted by a newer version of the site. Reload the page.');
        }
        if (stored.v !== VERSION || stored.alg !== ALGORITHM) throw new Damaged();
        const iv = fromBase64Url(stored.iv);
        const ct = fromBase64Url(stored.ct);
        if (iv.length !== IV_BYTES || ct.length < TAG_BYTES) throw new Damaged();
        return { iv, ct };
    }

    /** The salt of a password's parameters, after checking them (see "Rules" above). */
    function checkedSalt(parameters) {
        if (!parameters || typeof parameters !== 'object' || parameters.kdf !== KDF) throw new Damaged();
        const { iterations } = parameters;
        if (!Number.isInteger(iterations) || iterations < ITERATIONS_MIN || iterations > ITERATIONS_MAX) {
            throw new Damaged();
        }
        const salt = fromBase64Url(parameters.salt);
        if (salt.length < SALT_BYTES || salt.length > SALT_BYTES_MAX) throw new Damaged();
        return salt;
    }

    const keyLabel = (parameters) =>
        utf8([LABEL_KEY, parameters.kdf, parameters.iterations, parameters.salt].join('|'));

    // -- The note key and the text ----------------------------------------------------------------

    /** A new note key. Extractable, so that it can be wrapped for each password. */
    function newNoteKey() {
        return subtle().generateKey({ name: 'AES-GCM', length: KEY_BYTES * 8 }, true, ['encrypt', 'decrypt']);
    }

    async function encryptText(noteKey, text) {
        const iv = randomBytes(IV_BYTES);
        const ct = await subtle().encrypt({ name: 'AES-GCM', iv, additionalData: utf8(LABEL_TEXT) }, noteKey, pad(text));
        return { v: VERSION, alg: ALGORITHM, iv: toBase64Url(iv), ct: toBase64Url(new Uint8Array(ct)) };
    }

    async function decryptText(noteKey, stored) {
        const { iv, ct } = openEnvelope(stored);
        let padded;
        try {
            padded = await subtle().decrypt({ name: 'AES-GCM', iv, additionalData: utf8(LABEL_TEXT) }, noteKey, ct);
        } catch (_) {
            throw new Damaged(); // the key is right (it was unwrapped), so the text is what changed
        }
        return unpad(new Uint8Array(padded));
    }

    // -- Passwords --------------------------------------------------------------------------------

    /** The parameters for a new password: a fresh random salt. Never reuse another password's. */
    function newParameters() {
        return { kdf: KDF, iterations: ITERATIONS, salt: toBase64Url(randomBytes(SALT_BYTES)) };
    }

    /**
     * What a password gives with these parameters: `{wrappingKey, accessToken}`. Slow on purpose (a
     * noticeable moment on a phone), so do it once and use the result for both. The password is normalised (NFKC), so
     * an accented letter typed on another system is the same letter.
     */
    async function derive(password, parameters) {
        const salt = checkedSalt(parameters);
        const typed = await subtle().importKey('raw', utf8(password.normalize('NFKC')), 'PBKDF2', false, ['deriveBits']);
        const stretched = await subtle().deriveBits(
            { name: 'PBKDF2', hash: 'SHA-256', salt, iterations: parameters.iterations }, typed, KEY_BYTES * 8,
        );
        const master = await subtle().importKey('raw', stretched, 'HKDF', false, ['deriveBits', 'deriveKey']);
        const hkdf = (label) => ({ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: utf8(label) });
        const [wrappingKey, token] = await Promise.all([
            subtle().deriveKey(hkdf(LABEL_WRAPPING), master, { name: 'AES-GCM', length: KEY_BYTES * 8 }, false, ['wrapKey', 'unwrapKey']),
            subtle().deriveBits(hkdf(LABEL_ACCESS), master, KEY_BYTES * 8),
        ]);
        return { wrappingKey, accessToken: toBase64Url(new Uint8Array(token)) };
    }

    /** The note key wrapped with what `derive(password, parameters)` gave. */
    async function wrap(noteKey, derived, parameters) {
        checkedSalt(parameters);
        const kdf = { kdf: parameters.kdf, iterations: parameters.iterations, salt: parameters.salt };
        const iv = randomBytes(IV_BYTES);
        const ct = await subtle().wrapKey('raw', noteKey, derived.wrappingKey, { name: 'AES-GCM', iv, additionalData: keyLabel(kdf) });
        return { v: VERSION, alg: ALGORITHM, kdf, iv: toBase64Url(iv), ct: toBase64Url(new Uint8Array(ct)) };
    }

    /** The note key back, or `WrongPassword`. */
    async function unwrap(wrapped, derived) {
        const { iv, ct } = openEnvelope(wrapped);
        checkedSalt(wrapped.kdf);
        if (ct.length !== KEY_BYTES + TAG_BYTES) throw new Damaged();
        try {
            return await subtle().unwrapKey(
                'raw', ct, derived.wrappingKey, { name: 'AES-GCM', iv, additionalData: keyLabel(wrapped.kdf) },
                { name: 'AES-GCM', length: KEY_BYTES * 8 }, true, ['encrypt', 'decrypt'],
            );
        } catch (_) {
            throw new WrongPassword();
        }
    }

    /** Protect a note key with a new password: `{wrapped, accessToken}`. */
    async function protect(noteKey, password) {
        const parameters = newParameters();
        const derived = await derive(password, parameters);
        return { wrapped: await wrap(noteKey, derived, parameters), accessToken: derived.accessToken };
    }

    /** The note key from a wrapped one and its password. */
    async function open(wrapped, password) {
        openEnvelope(wrapped); // before the slow part
        return unwrap(wrapped, await derive(password, wrapped.kdf));
    }

    root.NoteCrypto = Object.freeze({
        newNoteKey, encryptText, decryptText, newParameters, derive, wrap, unwrap, protect, open,
        WrongPassword, Damaged, Unsupported,
    });
})(globalThis);
