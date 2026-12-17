// The responder side of a dropzone (docs/adr/0001): encrypt a file or note
// under a fresh random K, wrap K under the link's s (BKD1), and POST it with
// sv = HKDF(s,'submit'), the proof of link possession. s itself is never
// sent; everything the server stores is ciphertext or one-way material.

import { MAX_NAME_BYTES, MIN_PLAINTEXT_LENGTH } from '../../lib/bkp.js';
import { MIN_SUBMISSION_LENGTH } from '../../lib/dropzone-crypto.js';

/**
 * @typedef {import('../../lib/hex.js').Bytes} Bytes
 * @typedef {import('../../lib/dropzone-crypto.js').DropzoneCrypto} DropzoneCrypto
 */

/**
 * What is being submitted: a file under its name, or a text note.
 * @typedef {{ kind: 'file', name: string, bytes: Bytes } | { kind: 'text', bytes: Bytes }} Submission
 */

/**
 * @typedef {object} SubmitDeps
 * @property {typeof XMLHttpRequest} XMLHttpRequest - the upload goes by XHR for upload.onprogress
 * @property {Pick<DropzoneCrypto, 'sealSubmission'>} crypto
 * @property {string} url - the dropzone's submit route
 * @property {() => void} [onSealed] - the submission is encrypted and about to go
 * @property {(percent: number) => void} [onProgress] - 0 when the upload starts, then as it goes
 */

/**
 * How a submission ended. A refusal carries the server's `code`, when its
 * answer has one.
 * @typedef {{ kind: 'submitted' }
 *   | { kind: 'refused', code: string | undefined }
 *   | { kind: 'throttled' }
 *   | { kind: 'unreachable' }} SubmitResult
 */

// Room in a request for all but the sealed file or note: the other fields and
// the multipart headers and boundaries, up to 70 characters each.
export const FORM_BYTES = 1024;

/**
 * The longest note, in bytes, that fits in a request of `maxRequestBytes`: sealing
 * adds an envelope, and base64 turns every 3 bytes into 4.
 * @param {number} maxRequestBytes - the server's cap on the whole request
 * @returns {number}
 */
export function maxNoteBytes(maxRequestBytes) {
    const sealed = Math.floor((maxRequestBytes - FORM_BYTES) / 4) * 3;
    return Math.max(0, sealed - MIN_SUBMISSION_LENGTH - MIN_PLAINTEXT_LENGTH);
}

/**
 * The longest file called `name`, in bytes, that fits in a request of
 * `maxRequestBytes`: sealing adds an envelope and the name. Below zero when
 * not even an empty file fits.
 * @param {number} maxRequestBytes - the server's cap on the whole request
 * @param {string} name
 * @returns {number}
 */
export function maxFileBytes(maxRequestBytes, name) {
    const nameBytes = Math.min(new TextEncoder().encode(name).length, MAX_NAME_BYTES);
    return maxRequestBytes - FORM_BYTES - MIN_SUBMISSION_LENGTH - MIN_PLAINTEXT_LENGTH - nameBytes;
}

/**
 * Seal `submission` under the link's secret and upload it. Rejects when
 * sealing fails or the upload can't start; once it has started, every ending
 * is a SubmitResult.
 * @param {Submission} submission
 * @param {Bytes} s - the request link's secret
 * @param {SubmitDeps} deps
 * @returns {Promise<SubmitResult>}
 */
export async function submitToDropzone(submission, s, deps) {
    const { blob, wk, receiptHash, sv } = await deps.crypto.sealSubmission(
        submission.bytes, submission.kind === 'file' ? submission.name : '', s);

    const form = new FormData();
    form.append('sv', sv);
    form.append('wk', wk);
    form.append('receipt_hash', receiptHash);
    form.append('type', submission.kind);
    if (submission.kind === 'text') {
        let binary = '';
        for (const byte of blob) binary += String.fromCharCode(byte);
        form.append('note_text', btoa(binary));
    } else {
        form.append('file', new Blob([blob]), 'submission');
    }

    deps.onSealed?.();
    return send(deps, form);
}

/**
 * Upload the finished form by XHR, reporting progress.
 * @param {SubmitDeps} deps
 * @param {FormData} form
 * @returns {Promise<SubmitResult>}
 */
function send(deps, form) {
    return new Promise((resolve) => {
        const xhr = new deps.XMLHttpRequest();
        xhr.open('POST', deps.url, true);
        xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
        xhr.upload.onprogress = (e) => {
            if (e.lengthComputable) deps.onProgress?.(Math.round((e.loaded / e.total) * 100));
        };
        xhr.onload = () => {
            if (xhr.status >= 200 && xhr.status < 300) {
                resolve({ kind: 'submitted' });
            } else if (xhr.status === 429) {
                resolve({ kind: 'throttled' });
            } else {
                /** @type {{ code?: string } | null} */
                let body = null;
                try { body = JSON.parse(xhr.responseText); } catch { /* keep null */ }
                resolve({ kind: 'refused', code: body?.code });
            }
        };
        xhr.onerror = () => resolve({ kind: 'unreachable' });

        deps.onProgress?.(0);
        xhr.send(form);
    });
}
