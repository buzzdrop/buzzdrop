// What app.py's /upload accepts as a BKV3 envelope: its magic, and at least
// MIN_BLOB_LENGTH bytes, the shortest blob anyone could open (#577, #590).
// The protocol fake checks it and the stub crypto writes it.
import { ENVELOPE_MAGIC, MIN_BLOB_LENGTH } from '../../../static/js/lib/crypto.js';

/** @typedef {import('../../../static/js/lib/crypto.js').Bytes} Bytes */

/** @param {Bytes} blob */
export function isEnvelope(blob) {
    return blob.length >= MIN_BLOB_LENGTH
        && ENVELOPE_MAGIC.every((b, i) => blob[i] === b);
}

/**
 * ``body`` after a whole shortest blob's worth of header: the BKV3 magic,
 * then zeros where the salt, IV, tag and shortest plaintext go. So any body,
 * even an empty one, makes an envelope the server would store.
 * @param {Bytes} body
 * @returns {Bytes}
 */
export function envelope(body) {
    const blob = new Uint8Array(MIN_BLOB_LENGTH + body.length);
    blob.set(ENVELOPE_MAGIC);
    blob.set(body, MIN_BLOB_LENGTH);
    return blob;
}
