// features/dropzone: the requester side of the reversed flow — create
// registers the derived material, collect proves V → gets wS once →
// fetches the blob → unwraps and reports the receipt; and the responder's
// side, submit. The fetch and XMLHttpRequest seams are stubbed; the crypto
// is real.
import assert from 'node:assert/strict';
import test from 'node:test';
import { createDropzone, collectDropzone, deleteDropzone, FORM_BYTES, maxFileBytes, maxNoteBytes, submitToDropzone } from '../../static/js/features/dropzone/index.js';
import { MAX_NAME_BYTES } from '../../static/js/lib/bkp.js';
import { createDropzoneSecrets, openDropzone, sealSubmission } from '../../static/js/lib/dropzone-crypto.js';
import { bytesToHex, hexToBytes } from '../../static/js/lib/hex.js';

const encoder = new TextEncoder();
const PASSWORD = 'alamakota123#$';

/**
 * A fetch stand-in that routes by URL suffix and records every call.
 * @param {Record<string, (url: string, init: RequestInit) => Promise<Response>>} handlers
 */
function stubFetch(handlers) {
    /** @type {Array<{ url: string, init: RequestInit }>} */
    const calls = [];
    const fetch = /** @type {typeof globalThis.fetch} */ (/** @type {unknown} */ (
        async (/** @type {string} */ url, /** @type {RequestInit} */ init = {}) => {
            calls.push({ url: String(url), init });
            for (const [suffix, handler] of Object.entries(handlers)) {
                if (String(url).endsWith(suffix)) return handler(String(url), init);
            }
            throw new Error(`stub fetch: nothing handles ${url}`);
        }));
    return { fetch, calls };
}

/**
 * @param {unknown} body
 * @param {number} [status]
 * @returns {Promise<Response>}
 */
function jsonResponse(body, status = 200) {
    return Promise.resolve(new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
    }));
}

/** The endpoints a page's dropzones-json island carries. */
const ENDPOINTS = {
    createUrl: '/api/dropzones',
    zoneUrl: '/api/dropzones/dz-1',
    releaseUrl: '/dropzones/dz-1/release',
    submissionUrl: '/dropzones/dz-1/submission',
    reportUrl: '/dropzones/dz-1/report',
};

test('createDropzone registers derived material and returns the link secret', async () => {
    const { fetch, calls } = stubFetch({
        '/api/dropzones': (_url, init) => jsonResponse({ dropzone_id: 'dz-1' }),
    });

    const { dropzoneId, s } = await createDropzone(
        { createUrl: ENDPOINTS.createUrl }, fetch, { createDropzoneSecrets }, PASSWORD,
        {
            expiry: '2099-01-01T00:00:00.000Z', memo: 'for bob',
            notifyOnSubmission: true, csrfToken: 'csrf-fixture',
        });

    assert.equal(dropzoneId, 'dz-1');
    assert.ok(s instanceof Uint8Array);
    assert.equal(s.length, 32);

    assert.equal(calls.length, 1);
    const { init } = calls[0];
    assert.equal(init.method, 'POST');
    const headers = /** @type {Record<string, string>} */ (init.headers);
    assert.equal(headers['X-CSRF-Token'], 'csrf-fixture');
    const sent = JSON.parse(/** @type {string} */ (init.body));
    // s and the password never leave: only salt/wS/V/SV plus options
    assert.match(sent.salt, /^[0-9a-f]{32}$/);
    assert.match(sent.ws, /^[0-9a-f]{120}$/);
    assert.match(sent.v, /^[0-9a-f]{64}$/);
    assert.match(sent.sv, /^[0-9a-f]{64}$/);
    assert.equal(sent.expiry, '2099-01-01T00:00:00.000Z');
    assert.equal(sent.memo, 'for bob');
    assert.equal(sent.notify_on_submission, true);
    assert.ok(!('s' in sent) && !('password' in sent));
});

test('createDropzone sends no CSRF header without a token and surfaces codes', async () => {
    const { fetch, calls } = stubFetch({
        '/api/dropzones': () => jsonResponse(
            { error: 'Invalid dropzone', code: 'invalid_dropzone' }, 400),
    });

    await assert.rejects(
        createDropzone({ createUrl: ENDPOINTS.createUrl }, fetch, { createDropzoneSecrets }, 'pw'),
        (/** @type {any} */ err) => {
            assert.equal(err.code, 'invalid_dropzone');
            assert.equal(err.status, 400);
            return true;
        });
    const headers = /** @type {Record<string, string>} */ (calls[0].init.headers);
    assert.ok(!('X-CSRF-Token' in headers));
    // options default off
    const sent = JSON.parse(/** @type {string} */ (calls[0].init.body));
    assert.equal(sent.notify_on_submission, false);
    assert.equal(sent.expiry, null);
});

test('deleteDropzone posts with the CSRF token and says it is deleted', async () => {
    const { fetch, calls } = stubFetch({ '/delete': () => jsonResponse({}) });

    assert.deepEqual(await deleteDropzone('/dropzones/dz-1/delete', fetch, 'csrf-1'), { kind: 'deleted' });

    assert.equal(calls[0].url, '/dropzones/dz-1/delete');
    assert.equal(calls[0].init.method, 'POST');
    assert.deepEqual(calls[0].init.headers, { 'X-CSRF-Token': 'csrf-1' });
});

test('a dropzone the server no longer has counts as deleted', async () => {
    const { fetch } = stubFetch({ '/delete': () => jsonResponse({ error: 'Not found' }, 404) });

    assert.deepEqual(await deleteDropzone('/d/delete', fetch, 't'), { kind: 'deleted' });
});

test('a refused delete carries the server code, when the answer has one', async () => {
    const refused = stubFetch({ '/delete': () => jsonResponse({ code: 'login_required' }, 401) });
    const notJson = stubFetch({ '/delete': () => Promise.resolve(new Response('Bad Gateway', { status: 502 })) });

    assert.deepEqual(await deleteDropzone('/d/delete', refused.fetch, 't'), { kind: 'refused', code: 'login_required' });
    assert.deepEqual(await deleteDropzone('/d/delete', notJson.fetch, 't'), { kind: 'refused', code: undefined });
});

test('collectDropzone runs the whole collection: release, fetch, unwrap, report', async () => {
    const secrets = await createDropzoneSecrets(PASSWORD);
    const data = encoder.encode('the collected secret');
    const sealed = await sealSubmission(data, 'creds.txt', secrets.s);

    /** @type {string | null} */
    let reported = null;
    const { fetch, calls } = stubFetch({
        '/dropzones/dz-1/release': (_url, init) => {
            const { v } = JSON.parse(/** @type {string} */ (init.body));
            return v === secrets.v
                ? jsonResponse({ ws: secrets.ws })
                : jsonResponse({ error: 'Incorrect password', attempts_remaining: 2 }, 403);
        },
        '/api/dropzones/dz-1': () => jsonResponse({
            id: 'dz-1', salt: secrets.salt,
            submission: { type: 'file', wk: sealed.wk },
        }),
        '/dropzones/dz-1/submission': () => Promise.resolve(new Response(sealed.blob)),
        '/dropzones/dz-1/report': (_url, init) => {
            reported = /** @type {string} */ (init.body);
            return jsonResponse({ status: 'recorded' });
        },
    });

    const opened = await collectDropzone(
        ENDPOINTS, fetch, openDropzone(hexToBytes(secrets.salt)), PASSWORD, 'csrf-fixture');

    assert.deepEqual(opened.data, data);
    assert.equal(opened.name, 'creds.txt');
    // the receipt hashes to what the responder submitted
    const digest = await crypto.subtle.digest('SHA-256', opened.receipt);
    assert.equal(bytesToHex(new Uint8Array(digest)), sealed.receiptHash);

    // V went to the release with the CSRF header; the receipt went to report
    const releaseCall = calls.find((call) => call.url.endsWith('/release'));
    const releaseHeaders = /** @type {Record<string, string>} */ (releaseCall?.init.headers);
    assert.equal(releaseHeaders['X-CSRF-Token'], 'csrf-fixture');
    assert.equal(JSON.parse(/** @type {string} */ (releaseCall?.init.body)).v, secrets.v);

    assert.ok(reported !== null);
    const report = JSON.parse(/** @type {string} */ (reported));
    assert.equal(report.success, true);
    assert.equal(report.receipt, bytesToHex(/** @type {Uint8Array} */ (opened.receipt)));
});

test('a wrong password is refused at release and fetches nothing', async () => {
    const secrets = await createDropzoneSecrets(PASSWORD);
    const sealed = await sealSubmission(encoder.encode('x'), 'n.txt', secrets.s);
    const { fetch, calls } = stubFetch({
        '/dropzones/dz-1/release': (_url, init) => {
            const { v } = JSON.parse(/** @type {string} */ (init.body));
            return v === secrets.v
                ? jsonResponse({ ws: secrets.ws })
                : jsonResponse({ error: 'Incorrect password', attempts_remaining: 2 }, 403);
        },
    });

    await assert.rejects(
        collectDropzone(ENDPOINTS, fetch, openDropzone(hexToBytes(secrets.salt)), 'wrong'),
        (/** @type {any} */ err) => {
            assert.equal(err.status, 403);
            assert.equal(err.attemptsRemaining, 2);
            return true;
        });
    // the ciphertext was never fetched and no receipt was sent
    assert.equal(calls.length, 1);
});

test('a refused release carries the server code through', async () => {
    const secrets = await createDropzoneSecrets(PASSWORD);
    const { fetch } = stubFetch({
        '/dropzones/dz-1/release': () => jsonResponse(
            { error: 'No submission yet', code: 'no_submission' }, 409),
    });

    await assert.rejects(
        collectDropzone(ENDPOINTS, fetch, openDropzone(hexToBytes(secrets.salt)), PASSWORD),
        (/** @type {any} */ err) => {
            assert.equal(err.code, 'no_submission');
            assert.equal(err.status, 409);
            return true;
        });
});

test('a failed submission download surfaces as download_failed', async () => {
    const secrets = await createDropzoneSecrets(PASSWORD);
    const sealed = await sealSubmission(encoder.encode('x'), 'n.txt', secrets.s);
    const { fetch } = stubFetch({
        '/dropzones/dz-1/release': () => jsonResponse({ ws: secrets.ws }),
        '/api/dropzones/dz-1': () => jsonResponse({ id: 'dz-1', submission: { wk: sealed.wk } }),
        '/dropzones/dz-1/submission': () => jsonResponse(
            { error: 'Submission already collected', code: 'collected' }, 410),
    });

    await assert.rejects(
        collectDropzone(ENDPOINTS, fetch, openDropzone(hexToBytes(secrets.salt)), PASSWORD),
        (/** @type {any} */ err) => {
            assert.equal(err.code, 'download_failed');
            assert.equal(err.status, 410);
            return true;
        });
});

test('a malformed zone salt is refused before any request', async () => {
    const { calls } = stubFetch({});
    // 'abcd' decodes to 2 bytes — not the 16-byte salt openDropzone takes.
    // The page opens the zone itself, so a bad salt throws before
    // collectDropzone can send anything.
    assert.throws(() => openDropzone(hexToBytes('abcd')), /Unsupported dropzone format/);
    assert.equal(calls.length, 0);
});

/**
 * An XMLHttpRequest stand-in that reports half the upload, then answers
 * with `reply`, or fails when there is none; `sent` is what reached it.
 * @param {{ status: number, body: string } | null} reply
 */
function stubXhr(reply) {
    /** @type {{ method?: string, url?: string, headers: Record<string, string>, form?: FormData }} */
    const sent = { headers: {} };
    class StubXhr {
        upload = { onprogress: (/** @type {unknown} */ _event) => {} };
        onload = () => {};
        onerror = () => {};
        status = 0;
        responseText = '';
        /** @param {string} method @param {string} url */
        open(method, url) { Object.assign(sent, { method, url }); }
        /** @param {string} name @param {string} value */
        setRequestHeader(name, value) { sent.headers[name] = value; }
        /** @param {FormData} form */
        send(form) {
            sent.form = form;
            this.upload.onprogress({ lengthComputable: true, loaded: 1, total: 2 });
            this.upload.onprogress({ lengthComputable: false, loaded: 1, total: 0 });
            if (!reply) { this.onerror(); return; }
            this.status = reply.status;
            this.responseText = reply.body;
            this.onload();
        }
    }
    return { XMLHttpRequest: /** @type {typeof XMLHttpRequest} */ (/** @type {unknown} */ (StubXhr)), sent };
}

const SUBMIT_URL = '/dropzone/dz-1/submit';

/**
 * Submit into a fresh dropzone whose server answers `reply`.
 * @param {Parameters<typeof submitToDropzone>[0]} payload
 * @param {Parameters<typeof stubXhr>[0]} reply
 */
async function submitWith(payload, reply) {
    const secrets = await createDropzoneSecrets(PASSWORD);
    const { XMLHttpRequest, sent } = stubXhr(reply);
    /** @type {Array<number | 'sealed'>} */
    const progress = [];
    const result = await submitToDropzone(payload, secrets.s, {
        XMLHttpRequest,
        crypto: { sealSubmission },
        url: SUBMIT_URL,
        onSealed: () => progress.push('sealed'),
        onProgress: (percent) => progress.push(percent),
    });
    const form = /** @type {FormData} */ (sent.form);
    /** @param {Uint8Array<ArrayBuffer>} blob */
    const open = async (blob) => {
        const attempt = await openDropzone(hexToBytes(secrets.salt)).unlock(PASSWORD);
        return attempt.finish(secrets.ws, String(form.get('wk')), blob);
    };
    return { result, sent, form, progress, secrets, open };
}

test('submitToDropzone sends a file sealed, its name only inside the ciphertext', async () => {
    const { result, sent, form, progress, secrets, open } = await submitWith(
        { kind: 'file', name: 'plan.txt', bytes: encoder.encode('the plan') }, { status: 200, body: '{}' });

    assert.deepEqual(result, { kind: 'submitted' });
    assert.equal(sent.method, 'POST');
    assert.equal(sent.url, SUBMIT_URL);
    assert.equal(sent.headers['X-Requested-With'], 'XMLHttpRequest');
    assert.equal(form.get('type'), 'file');
    assert.equal(form.get('sv'), secrets.sv);
    assert.match(String(form.get('receipt_hash')), /^[0-9a-f]{64}$/);
    const file = /** @type {File} */ (form.get('file'));
    assert.equal(file.name, 'submission');
    const opened = await open(new Uint8Array(await file.arrayBuffer()));
    assert.equal(opened.name, 'plan.txt');
    assert.equal(new TextDecoder().decode(opened.data), 'the plan');
    assert.deepEqual(progress, ['sealed', 0, 50]);
});

test('submitToDropzone sends a note as base64, sealed with no name', async () => {
    const { form, open } = await submitWith(
        { kind: 'text', bytes: encoder.encode('zażółć') }, { status: 200, body: '{}' });

    assert.equal(form.get('type'), 'text');
    assert.equal(form.get('file'), null);
    const opened = await open(Uint8Array.from(atob(String(form.get('note_text'))), (c) => c.charCodeAt(0)));
    assert.equal(opened.name, '');
    assert.equal(new TextDecoder().decode(opened.data), 'zażółć');
});

// A multipart boundary is at most 70 characters (RFC 2046); which one a
// request gets is up to the browser.
const LONGEST_BOUNDARY = 70;

/**
 * The size of `form` as a multipart body, under the longest boundary.
 * @param {FormData} form
 */
async function longestBody(form) {
    const response = new Response(form);
    const boundary = /boundary=(.+)$/.exec(String(response.headers.get('Content-Type')))?.[1] ?? '';
    // One character per byte: a file's ciphertext isn't text.
    const body = new TextDecoder('latin1').decode(await response.arrayBuffer());
    assert.ok(boundary && body.includes(boundary));
    return body.replaceAll(boundary, '-'.repeat(LONGEST_BOUNDARY)).length;
}

// Base64 grows in steps of three bytes, so the caps cover each remainder.
for (const maxBytes of [4096, 4097, 4098, 4099]) {
    test(`the longest note for a ${maxBytes}-byte request fits in it, and fills its share`, async () => {
        const longest = maxNoteBytes(maxBytes);
        const noteText = async (/** @type {number} */ length) => {
            const { form } = await submitWith({ kind: 'text', bytes: new Uint8Array(length) }, { status: 200, body: '{}' });
            return { form, length: String(form.get('note_text')).length };
        };

        const fits = await noteText(longest);
        assert.ok(await longestBody(fits.form) <= maxBytes);
        assert.ok(fits.length <= maxBytes - FORM_BYTES);
        assert.ok((await noteText(longest + 1)).length > maxBytes - FORM_BYTES);
    });
}

test('a one-byte note needs room for its envelope, in base64', async () => {
    const { form } = await submitWith({ kind: 'text', bytes: new Uint8Array(1) }, { status: 200, body: '{}' });
    const smallest = FORM_BYTES + String(form.get('note_text')).length;

    assert.equal(maxNoteBytes(smallest), 1);
    assert.equal(maxNoteBytes(smallest - 1), 0);
    // Never negative, however small the cap.
    assert.equal(maxNoteBytes(0), 0);
});

// The name travels inside the ciphertext, in UTF-8 and cut at MAX_NAME_BYTES.
for (const [what, name] of [
    ['a short name', 'plan.txt'],
    ['a name of two-byte letters', 'żółć.txt'],
    ['the longest name sent whole', 'n'.repeat(MAX_NAME_BYTES)],
    ['a name one byte too long to be sent whole', 'n'.repeat(MAX_NAME_BYTES + 1)],
    ['a name cut in the middle of a two-byte letter', 'ż'.repeat(Math.ceil(MAX_NAME_BYTES / 2))],
]) {
    test(`the longest file under ${what} fits in the request, and fills its share`, async () => {
        // Room for the longest name, the form and the envelope, and some data.
        const maxBytes = MAX_NAME_BYTES + 4096;
        const longest = maxFileBytes(maxBytes, name);
        const submitFile = async (/** @type {number} */ length) => {
            const { form } = await submitWith({ kind: 'file', name, bytes: new Uint8Array(length) }, { status: 200, body: '{}' });
            return { form, length: /** @type {File} */ (form.get('file')).size };
        };

        const fits = await submitFile(longest);
        assert.ok(await longestBody(fits.form) <= maxBytes);
        assert.equal(fits.length, maxBytes - FORM_BYTES);
        assert.equal((await submitFile(longest + 1)).length, maxBytes - FORM_BYTES + 1);
    });
}

test('an empty file needs room for its envelope and its name', async () => {
    const { form } = await submitWith({ kind: 'file', name: 'plan.txt', bytes: new Uint8Array(0) }, { status: 200, body: '{}' });
    const smallest = FORM_BYTES + /** @type {File} */ (form.get('file')).size;

    assert.equal(maxFileBytes(smallest, 'plan.txt'), 0);
    // Below zero, so that even an empty file is over it.
    assert.equal(maxFileBytes(smallest - 1, 'plan.txt'), -1);
});

for (const [what, reply, expected] of /** @type {const} */ ([
    ['299 is the last status that lands it', { status: 299, body: '' }, { kind: 'submitted' }],
    ['300 is the first that does not', { status: 300, body: '' }, { kind: 'refused', code: undefined }],
    ['a refusal carries the server code', { status: 410, body: '{"code":"consumed"}' }, { kind: 'refused', code: 'consumed' }],
    ['a refusal that is not JSON has no code', { status: 502, body: 'Bad Gateway' }, { kind: 'refused', code: undefined }],
    ['the rate limit is told apart, with or without a code', { status: 429, body: 'Too Many Requests' }, { kind: 'throttled' }],
    ['no answer at all is unreachable', null, { kind: 'unreachable' }],
])) {
    test(`submitToDropzone: ${what}`, async () => {
        const { result } = await submitWith({ kind: 'text', bytes: encoder.encode('n') }, reply);
        assert.deepEqual(result, expected);
    });
}

test('submitToDropzone rejects, sending nothing, when sealing fails', async () => {
    const { XMLHttpRequest, sent } = stubXhr({ status: 200, body: '{}' });
    await assert.rejects(submitToDropzone({ kind: 'text', bytes: encoder.encode('n') }, new Uint8Array(32), {
        XMLHttpRequest,
        crypto: { sealSubmission: () => Promise.reject(new Error('no crypto.subtle')) },
        url: SUBMIT_URL,
    }), /no crypto\.subtle/);
    assert.equal(sent.url, undefined);
});
