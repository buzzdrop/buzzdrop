// Holds the protocol fake to the contract recorded from app.py
// (docs/frontend-test-strategy.md §6). Every scenario in
// tests/js/fixtures/protocol-contract.json is replayed against the fake's raw
// core, handle(), and each response must match the recorded one. When app.py
// changes a response, `pnpm fixtures` re-records the contract and this test
// stays red until the fake matches.
import { afterEach, describe, it, expect, vi } from 'vitest';
import * as shareCrypto from '../../../static/js/lib/crypto.js';
import { deriveCollectTicket } from '../../../static/js/lib/dropzone-crypto.js';
import { bytesToHex, hexToBytes } from '../../../static/js/lib/hex.js';
import {
    EMITS, isJsonContentType, loadContract, makeProtocolFake, routeOf,
} from '../support/protocol-fake.js';
import { envelope } from '../support/envelope.js';

/**
 * @typedef {import('../support/protocol-fake.js').RecordedRequest} RecordedRequest
 * @typedef {import('../support/protocol-fake.js').RecordedResponse} RecordedResponse
 * @typedef {import('../support/protocol-fake.js').RecordedStep} RecordedStep
 */

const contract = loadContract();

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g;
const HEX64 = /\b[0-9a-f]{64}\b/g;
// Stored timestamps differ between recording runs; only their shape is
// contractual. Covers the server's `+00:00` microseconds and the fake's
// `.sssZ` form.
const TIMESTAMP = /\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+(?:Z|[+-]\d{2}:\d{2})/g;

// normalise, resolve and toRecorded mirror _normalise, _resolve and _record in
// tests/fixtures/record_protocol_contract.py: change them together.

/**
 * The same normalisation record_protocol_contract.py applies.
 * @param {unknown} value
 * @returns {unknown}
 */
function normalise(value) {
    if (typeof value === 'string') {
        return value.replace(UUID, '<uuid>').replace(HEX64, '<hex64>')
            .replace(TIMESTAMP, '<timestamp>');
    }
    if (Array.isArray(value)) {
        return value.map(normalise);
    }
    if (value && typeof value === 'object') {
        return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, normalise(v)]));
    }
    return value;
}

/**
 * Replace `{"$ref": "<step>.<field>"}` with that step's response field, as the
 * fake answered it; `{"$ticket": "<step>"}` becomes the download ticket
 * derived from the H the fake released in that step.
 * @param {unknown} value
 * @param {Record<string, Record<string, unknown>>} responses
 * @returns {Promise<unknown>}
 */
async function resolve(value, responses) {
    if (Array.isArray(value)) {
        return Promise.all(value.map((item) => resolve(item, responses)));
    }
    if (value && typeof value === 'object') {
        if ('$ref' in value && typeof value.$ref === 'string') {
            // Split at the first dot only, as Python's split('.', 1).
            const dot = value.$ref.indexOf('.');
            return responses[value.$ref.slice(0, dot)][value.$ref.slice(dot + 1)];
        }
        if ('$ticket' in value && typeof value.$ticket === 'string') {
            return shareCrypto.downloadTicket(
                hexToBytes(/** @type {string} */ (responses[value.$ticket].h)));
        }
        if ('$collect_ticket' in value && typeof value.$collect_ticket === 'string') {
            return deriveCollectTicket(
                /** @type {string} */ (responses[value.$collect_ticket].ws));
        }
        return Object.fromEntries(
            await Promise.all(Object.entries(value).map(
                async ([k, v]) => [k, await resolve(v, responses)])));
    }
    return value;
}

/**
 * Build the request the browser would send for a recorded one.
 * @param {RecordedRequest} recorded - with every $ref already resolved
 * @returns {import('../support/protocol-fake.js').FakeRequest}
 */
function toFakeRequest(recorded) {
    /** @type {FormData | string | null} */
    let body = null;
    if (recorded.json != null) {
        body = JSON.stringify(recorded.json);
    }
    if (recorded.form || recorded.files) {
        const formData = new FormData();
        for (const [field, value] of Object.entries(recorded.form ?? {})) {
            formData.append(field, String(value));
        }
        for (const [field, upload] of Object.entries(recorded.files ?? {})) {
            formData.append(field, new File([upload.content], upload.filename));
        }
        body = formData;
    }
    return {
        method: recorded.method,
        url: `http://localhost${recorded.path.join('')}`,
        // $ticket/$collect_ticket placeholders are strings once resolved.
        headers: /** @type {Record<string, string>} */ (recorded.headers ?? {}),
        body,
    };
}

/**
 * The fake's response in the contract's shape, as _record() builds it.
 * @param {string} path
 * @param {import('../support/protocol-fake.js').FakeResponse} response
 * @returns {RecordedResponse}
 */
function toRecorded(path, response) {
    /** @type {RecordedResponse} */
    const recorded = {
        status: response.status,
        headers: { 'Content-Type': response.headers['Content-Type'] },
    };
    if ('Location' in response.headers) {
        recorded.headers.Location = response.headers.Location;
    }
    if (path.startsWith('/release/')) {
        recorded.headers['Cache-Control'] = response.headers['Cache-Control'];
    }
    const bytes = typeof response.body === 'string'
        ? new TextEncoder().encode(response.body) : response.body;
    if (isJsonContentType(response.headers['Content-Type'])) {
        recorded.json = JSON.parse(new TextDecoder().decode(bytes));
    } else if (response.status < 300 || response.status >= 400) {
        recorded.bodyBase64 = Buffer.from(bytes).toString('base64');
    }
    return /** @type {RecordedResponse} */ (normalise(recorded));
}

/**
 * Whether the fake answers a step from its state or by injection.
 * @param {RecordedStep} step
 * @returns {'state' | 'injected'}
 */
function source(step) {
    return step.injected ? 'injected' : 'state';
}

describe('protocol fake replays the recorded contract', () => {
    afterEach(() => { vi.useRealTimers(); });

    for (const scenario of contract.scenarios) {
        it(scenario.name, async () => {
            const fake = makeProtocolFake({
                maxAttempts: scenario.config.KEY_RELEASE_MAX_ATTEMPTS,
                burnOnLockout: scenario.config.KEY_RELEASE_BURN_ON_LOCKOUT,
                downloadTtlSeconds: scenario.config.KEY_RELEASE_DOWNLOAD_TTL_SECONDS,
                dropzoneMaxAttempts: scenario.config.DROPZONE_MAX_ATTEMPTS,
                dropzoneBurnOnLockout: scenario.config.DROPZONE_BURN_ON_LOCKOUT,
                collectTtlSeconds: scenario.config.DROPZONE_COLLECT_TTL_SECONDS,
                owner: contract.defaultUser,
                csrfToken: contract.csrfToken,
                notificationsConfigured: scenario.config.NOTIFICATIONS_CONFIGURED,
                accountEmails: contract.accountEmails,
            });
            /** @type {Record<string, Record<string, unknown>>} */
            const responses = {};
            for (const step of scenario.steps) {
                const request = /** @type {RecordedRequest} */ (await resolve(step.request, responses));
                const path = request.path.join('');
                fake.state.user = step.as;
                if (step.injected) {
                    fake.failNext(routeOf(path), step.response.status);
                }
                // The recorder stood the app's clock at sentAt for this one
                // request; the fake reads Date.now().
                if (step.sentAt) {
                    vi.useFakeTimers({ toFake: ['Date'], now: new Date(step.sentAt) });
                }
                const response = await fake.handle(toFakeRequest(request));
                vi.useRealTimers();
                const recorded = toRecorded(path, response);

                expect(recorded, `${scenario.name}/${step.name}`).toEqual(step.response);
                expect(EMITS, `${scenario.name}/${step.name}: undeclared response`)
                    .toContainEqual([routeOf(path), response.status, source(step)]);
                if (isJsonContentType(response.headers['Content-Type'])) {
                    responses[step.name] = JSON.parse(String(response.body));
                }
            }
        });
    }
});

describe('the contract covers the fake', () => {
    // The completeness rule: every response the fake can emit has a scenario.
    // The whole recorded path resolves the route — a mid-path $ref
    // stringifies to '[object Object]', which the route patterns still match.
    const recorded = contract.scenarios.flatMap((scenario) => scenario.steps.map(
        (step) => JSON.stringify(
            [routeOf(step.request.path.join('')), step.response.status, source(step)])));
    for (const [route, status, from] of EMITS) {
        it(`${route} ${status} (${from}) is recorded`, () => {
            expect(recorded).toContain(JSON.stringify([route, status, from]));
        });
    }
});

describe('fetch adapter', () => {
    it('answers every ticketless download with one uniform 403', async () => {
        const fake = makeProtocolFake();

        // Missing, live or dead — without a ticket the answer never names
        // which (#240).
        const missing = await fake.fetch('/download/nope');
        expect(missing.status).toBe(403);
        expect(missing.redirected).toBe(false);

        const fileId = await fake.seedShare({ password: 'pw', plaintext: 'hello' });

        const unreleased = await fake.fetch(`/download/${fileId}`);
        expect(unreleased.status).toBe(403);

        // A released share mints a ticket the winner recomputes from H.
        const { verifier } = await shareCrypto.open(
            /** @type {import('../../../static/js/lib/hex.js').Bytes} */ (
                fake.state.files.get(fileId)?.blob)).unlock('pw');
        const released = await fake.handle({
            method: 'POST',
            url: `/release/${fileId}`,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ v: bytesToHex(verifier) }),
        });
        const h = hexToBytes(/** @type {string} */ (JSON.parse(String(released.body)).h));
        const ticket = await shareCrypto.downloadTicket(h);

        // A released share without the winner's ticket is the same 403.
        const claimed = await fake.fetch(`/download/${fileId}`);
        expect(claimed.status).toBe(403);

        const served = await fake.fetch(`/download/${fileId}`, {
            headers: { 'X-Download-Ticket': ticket },
        });
        expect(served.status).toBe(200);
        expect(new Uint8Array(await served.arrayBuffer()).length).toBeGreaterThan(0);
    });

    it('rejects like a dropped connection on an injected network failure', async () => {
        const fake = makeProtocolFake();
        fake.failNext('/upload/begin', 'network');

        await expect(fake.fetch('/upload/begin', { method: 'POST' })).rejects.toThrow(TypeError);
        expect(fake.log).toHaveLength(1);
    });
});

describe('XMLHttpRequest adapter', () => {
    /**
     * Send one request through the fake's XHR class.
     * @param {ReturnType<typeof makeProtocolFake>} fake
     * @param {FormData} body
     */
    function send(fake, body) {
        const xhr = new fake.XMLHttpRequest();
        /** @type {number[]} */
        const progress = [];
        const done = new Promise((resolve) => {
            xhr.upload.onprogress = (e) => progress.push(e.loaded / e.total);
            xhr.onload = () => resolve('load');
            xhr.onerror = () => resolve('error');
        });
        xhr.open('POST', '/upload');
        xhr.setRequestHeader('X-Requested-With', 'XMLHttpRequest');
        xhr.setRequestHeader('X-CSRF-Token', contract.csrfToken);
        xhr.send(body);
        return { xhr, progress, done };
    }

    it('fires upload.onprogress before onload', async () => {
        const fake = makeProtocolFake();
        const body = new FormData();
        body.append('protocol', shareCrypto.SHARE_FORMAT);
        const { xhr, progress, done } = send(fake, body);

        expect(await done).toBe('load');
        expect(progress).toEqual([0.5, 1]);
        expect(xhr.status).toBe(400);
        expect(JSON.parse(xhr.responseText)).toEqual({ error: 'Invalid key-release upload', code: 'invalid_upload' });
    });

    it('calls onerror on an injected network failure', async () => {
        const fake = makeProtocolFake();
        fake.failNext('/upload', 'network');
        const { progress, done } = send(fake, new FormData());

        expect(await done).toBe('error');
        expect(progress).toEqual([]);
    });
});

// Write-once state behind identical responses: the contract records the same
// 200 / 429 either way, so these check the fake's state directly.
describe('decryption result', () => {
    const RECEIPT = '33'.repeat(32);
    const V = '11'.repeat(32);

    /**
     * Upload a share through handle() and return its file_id.
     * @param {ReturnType<typeof makeProtocolFake>} fake
     */
    async function uploadShare(fake) {
        const headers = { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-Token': contract.csrfToken };
        const beginBody = new FormData();
        beginBody.append('protocol', shareCrypto.SHARE_FORMAT);
        const begin = await fake.handle({ method: 'POST', url: '/upload/begin', headers, body: beginBody });
        const fileId = JSON.parse(String(begin.body)).file_id;
        const digest = await crypto.subtle.digest('SHA-256', Buffer.from(RECEIPT, 'hex'));
        const form = new FormData();
        form.append('protocol', shareCrypto.SHARE_FORMAT);
        form.append('file_id', fileId);
        form.append('key_verifier', V);
        form.append('receipt_hash', Buffer.from(digest).toString('hex'));
        form.append('file', new File([envelope(new TextEncoder().encode('dummy ciphertext'))], 'report.pdf'));
        const upload = await fake.handle({ method: 'POST', url: '/upload', headers, body: form });
        expect(upload.status).toBe(200);
        return fileId;
    }

    /**
     * @param {ReturnType<typeof makeProtocolFake>} fake
     * @param {string} fileId
     * @param {{ success: true, receipt: string } | { success: false, ticket: string }} outcome
     */
    function report(fake, fileId, outcome) {
        return fake.handle({
            method: 'POST',
            url: `/report_decryption/${fileId}`,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(outcome),
        });
    }

    it('keeps the first valid report', async () => {
        const fake = makeProtocolFake();
        const fileId = await uploadShare(fake);

        const release = await fake.handle({
            method: 'POST',
            url: `/release/${fileId}`,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ v: V }),
        });
        const ticket = await shareCrypto.downloadTicket(hexToBytes(JSON.parse(String(release.body)).h));
        await fake.handle({ method: 'GET', url: `/download/${fileId}`, headers: { 'X-Download-Ticket': ticket } });

        expect((await report(fake, fileId, { success: true, receipt: RECEIPT })).status).toBe(200);
        expect((await report(fake, fileId, { success: false, ticket })).status).toBe(200);
        expect(fake.state.files.get(fileId)?.decryptionSuccess).toBe(true);
    });

    it('records a lockout as a failure that a later report does not overwrite', async () => {
        const fake = makeProtocolFake({ maxAttempts: 1 });
        const fileId = await uploadShare(fake);

        const locked = await fake.handle({
            method: 'POST',
            url: `/release/${fileId}`,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ v: '22'.repeat(32) }),
        });
        expect(locked.status).toBe(429);
        expect(fake.state.files.get(fileId)?.decryptionSuccess).toBe(false);

        expect((await report(fake, fileId, { success: true, receipt: RECEIPT })).status).toBe(200);
        expect(fake.state.files.get(fileId)?.decryptionSuccess).toBe(false);
    });
});

describe('released key', () => {
    // The contract normalises every H to <hex64>, so it can't see which one
    // /release hands back; this pins it to the H /upload/begin minted.
    it('is the H the share was begun with', async () => {
        const fake = makeProtocolFake();
        const headers = { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-Token': contract.csrfToken };
        const beginBody = new FormData();
        beginBody.append('protocol', shareCrypto.SHARE_FORMAT);
        const begin = JSON.parse(String(
            (await fake.handle({ method: 'POST', url: '/upload/begin', headers, body: beginBody })).body));
        const form = new FormData();
        form.append('protocol', shareCrypto.SHARE_FORMAT);
        form.append('file_id', begin.file_id);
        form.append('key_verifier', '11'.repeat(32));
        form.append('receipt_hash', '33'.repeat(32));
        form.append('file', new File([envelope(new TextEncoder().encode('dummy ciphertext'))], 'report.pdf'));
        await fake.handle({ method: 'POST', url: '/upload', headers, body: form });

        const release = await fake.handle({
            method: 'POST',
            url: `/release/${begin.file_id}`,
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ v: '11'.repeat(32) }),
        });
        expect(release.status).toBe(200);
        expect(JSON.parse(String(release.body)).h).toBe(begin.h);
    });
});
