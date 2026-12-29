// What app.py's /upload accepts as a BKV3 envelope: its magic, and at least
// MIN_BLOB_LENGTH bytes, the shortest blob anyone could open (#577, #590).
// The protocol fake checks it and the stub crypto writes it.
import { ENVELOPE_MAGIC, MIN_BLOB_LENGTH } from '../../../static/js/lib/crypto.js';

/** @typedef {import('../../../static/js/lib/crypto.js').Bytes} Bytes */

// The stub's envelope puts its body after a whole shortest blob's worth of
// header (the magic, then zeros where the salt, IV, tag and shortest
// plaintext go), so any body, even an empty one, makes an envelope the
// server would store.
export const STUB_BODY_OFFSET = MIN_BLOB_LENGTH;

/** @param {Bytes} blob */
export function isEnvelope(blob) {
    return blob.length >= MIN_BLOB_LENGTH
        && ENVELOPE_MAGIC.every((b, i) => blob[i] === b);
}

/**
 * ``body`` at STUB_BODY_OFFSET, behind a BKV3 magic and zeros.
 * @param {Bytes} body
 * @returns {Bytes}
 */
export function envelope(body) {
    const blob = new Uint8Array(STUB_BODY_OFFSET + body.length);
    blob.set(ENVELOPE_MAGIC);
    blob.set(body, STUB_BODY_OFFSET);
    return blob;
}
