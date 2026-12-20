// What app.py's _envelope_salt accepts as a BKV3 envelope: its magic and a
// whole salt at least. /upload refuses anything else (#577), so the protocol
// fake checks it and the stub crypto writes it.
import { ENVELOPE_MAGIC, SALT_LENGTH } from '../../../static/js/lib/crypto.js';

/** @typedef {import('../../../static/js/lib/crypto.js').Bytes} Bytes */

export const ENVELOPE_HEADER_LENGTH = ENVELOPE_MAGIC.length + SALT_LENGTH;

/** @param {Bytes} blob */
export function isEnvelope(blob) {
    return blob.length >= ENVELOPE_HEADER_LENGTH
        && ENVELOPE_MAGIC.every((b, i) => blob[i] === b);
}

/**
 * ``body`` behind a BKV3 magic and an all-zero salt.
 * @param {Bytes} body
 * @returns {Bytes}
 */
export function envelope(body) {
    const blob = new Uint8Array(ENVELOPE_HEADER_LENGTH + body.length);
    blob.set(ENVELOPE_MAGIC);
    blob.set(body, ENVELOPE_HEADER_LENGTH);
    return blob;
}
