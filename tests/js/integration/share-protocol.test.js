// The share-protocol feature on its own, against the protocol fake: what the
// pages can't show through their screens (docs/frontend-test-strategy.md §7,
// JS integration).
import { describe, expect, it, vi } from 'vitest';
import { BASE64_CHUNK_BYTES, claimShare, createShare, DROP_FORM_BYTES, maxDropFileBytes, maxDropNoteBytes } from '../../../static/js/features/share-protocol/index.js';
import { BASE64_GROUP_BYTES, BASE64_GROUP_CHARS } from '../../../static/js/lib/base64.js';
import { MAX_NAME_BYTES } from '../../../static/js/lib/bkp.js';
import * as shareCrypto from '../../../static/js/lib/crypto.js';
import { brokenOff, makeProtocolFake } from '../support/protocol-fake.js';

const PASSWORD = 'abacus-abdomen-abdominal-abide-abiding-ability';
const CSRF_TOKEN = 'fixture-csrf-token';
const NO_OPTIONS = { expiry: '', privateNote: '', notifyOnOpen: false, notificationEmail: '' };
// Each case seals and unlocks with real 600k-iteration PBKDF2.
const TEST_TIMEOUT = 30_000;

/** @param {ReturnType<typeof makeProtocolFake>} fake */
const createDeps = (fake) => ({
    fetch: fake.fetch,
    XMLHttpRequest: fake.XMLHttpRequest,
    crypto: shareCrypto,
    urls: { begin: '/upload/begin', upload: '/upload' },
    csrfToken: CSRF_TOKEN,
});

/**
 * The salt-only share the view page builds from the server-rendered config:
 * the fake seeded the blob, so its envelope salt sits at bytes 4..20.
 * @param {ReturnType<typeof makeProtocolFake>} fake
 * @param {string} fileId
 */
const saltedShare = (fake, fileId) =>
    shareCrypto.openSalted(fake.state.files.get(fileId)?.blob?.slice(4, 20) ?? new Uint8Array(16));

/**
 * @param {ReturnType<typeof makeProtocolFake>} fake
 * @param {string} fileId
 */
const claimDeps = (fake, fileId) => ({
    fetch: fake.fetch,
    urls: {
        release: `/release/${fileId}`,
        download: `/download/${fileId}`,
        report: `/report_decryption/${fileId}`,
    },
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
    expect(boundary && body.includes(boundary)).toBeTruthy();
    return body.replaceAll(boundary, '-'.repeat(LONGEST_BOUNDARY)).length;
}

/**
 * The bytes the memo and the email take in `form`'s multipart body: their
 * parts' contents, as the browser sends them. Throws when either part is
 * missing, so a renamed field is named rather than counted as empty.
 * @param {FormData} form
 */
async function optionBodyBytes(form) {
    const body = new TextDecoder('latin1').decode(await new Response(form).arrayBuffer());
    const content = (/** @type {string} */ name) => {
        const part = new RegExp(String.raw`name="${name}"\r\n\r\n([\s\S]*?)\r\n--`).exec(body);
        if (!part) throw new Error(`no ${name} part in the request`);
        return part[1].length;
    };
    return content('private_note') + content('notification_email');
}

/**
 * Every option at its widest: an expiry, notifications, and a memo and an
 * email with letters of more than one byte. The memo's line breaks go out as
 * CRLF, a byte more each.
 */
const WIDEST_OPTIONS = {
    expiry: '2099-12-31T23:59:59.999Z',
    privateNote: 'zażółć\ngęślą\njaźń 🐝',
    notifyOnOpen: true,
    notificationEmail: 'żółw@example.test',
};

/**
 * Create a drop and give back the form it was uploaded with.
 * @param {import('../../../static/js/features/share-protocol/index.js').Payload} payload
 * @param {import('../../../static/js/features/share-protocol/index.js').ShareOptions} options
 */
async function uploadedForm(payload, options) {
    const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
    await createShare(payload, PASSWORD, options, createDeps(fake));
    const upload = fake.log.find((request) => new URL(request.url, 'http://localhost').pathname === '/upload');
    return /** @type {FormData} */ (upload?.body);
}

/** @param {FormData} form */
const sealedFile = (form) => /** @type {File} */ (form.get('file'));

describe('share protocol', { timeout: TEST_TIMEOUT }, () => {
    it('a successful open runs PBKDF2 once', async () => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const deriveBits = vi.spyOn(globalThis.crypto.subtle, 'deriveBits');

        const result = await claimShare(saltedShare(fake, fileId), PASSWORD, claimDeps(fake, fileId));

        expect(result.kind).toBe('opened');
        const pbkdf2 = deriveBits.mock.calls.filter(([algorithm]) => /** @type {Algorithm} */ (algorithm).name === 'PBKDF2');
        expect(pbkdf2).toHaveLength(1);
    });

    it('a failed download retries with the already-released ticket', async () => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const sealed = saltedShare(fake, fileId);
        fake.failNext('/download', 'network');

        const first = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));
        expect(first.kind).toBe('unreachable');

        const second = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

        expect(second.kind).toBe('opened');
        // The retry must not spend another release — H is released once.
        expect(fake.log.filter((request) => request.url.includes('/release/'))).toHaveLength(1);
    });

    // The rate limit's 429 carries a code; the lockout's doesn't. A
    // rate-limited try is not a lock, and reports nothing to the server.
    it.each([['/release'], ['/download']])('a rate-limited %s can be tried again', async (route) => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const sealed = saltedShare(fake, fileId);
        fake.failNext(/** @type {'/release' | '/download'} */ (route), 429);

        const first = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));
        expect(first).toEqual({ kind: 'throttled' });
        expect(fake.log.filter((request) => request.url.includes('/report_decryption/'))).toEqual([]);

        const second = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));
        expect(second.kind).toBe('opened');
    });

    it('an expired share is gone, not already opened', async () => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const file = fake.state.files.get(fileId);
        if (file) file.expiryAt = new Date(0);

        const result = await claimShare(saltedShare(fake, fileId), PASSWORD, claimDeps(fake, fileId));

        expect(result).toEqual({ kind: 'gone', reason: 'missing' });
    });

    it('a download after the window closed is gone, not already opened', async () => {
        const fake = makeProtocolFake({ downloadTtlSeconds: 0 });
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });

        const result = await claimShare(saltedShare(fake, fileId), PASSWORD, claimDeps(fake, fileId));

        expect(result).toEqual({ kind: 'gone', reason: 'missing' });
    });

    it('a retry after a complete download is already opened', async () => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const sealed = saltedShare(fake, fileId);
        await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

        const again = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

        expect(again).toEqual({ kind: 'gone', reason: 'claimed' });
        expect(fake.log.at(-1)?.url).toContain('/download/');
    });

    it.each([
        // The sweep of releases nobody downloaded in time (#240).
        ['expired', (/** @type {ReturnType<typeof makeProtocolFake>} */ fake, /** @type {string} */ fileId) => {
            fake.state.keys.delete(fileId);
            const file = fake.state.files.get(fileId);
            if (file) file.status = 'expired';
        }],
        ['was deleted', (/** @type {ReturnType<typeof makeProtocolFake>} */ fake, /** @type {string} */ fileId) => {
            fake.state.keys.delete(fileId);
            fake.state.files.delete(fileId);
        }],
    ])('a retry of a download that never arrived, once the drop %s, finds no drop', async (_, lose) => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const sealed = saltedShare(fake, fileId);
        fake.failNext('/download', 'network');
        await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));
        lose(fake, fileId);

        const again = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

        expect(again).toEqual({ kind: 'gone', reason: 'missing' });
        expect(fake.state.files.get(fileId)?.decryptionSuccess ?? null).toBeNull();
    });

    describe('reports a failure', () => {
        /**
         * What the server recorded, once every request so far is answered.
         * @param {ReturnType<typeof makeProtocolFake>} fake
         * @param {string} fileId
         */
        const recorded = (fake, fileId) => vi.waitFor(() => {
            const outcome = fake.state.files.get(fileId)?.decryptionSuccess;
            expect(outcome).not.toBeNull();
            return outcome;
        });
        /** @param {ReturnType<typeof makeProtocolFake>} fake */
        const reports = (fake) => fake.log.filter((request) => request.url.includes('/report_decryption/'));

        /**
         * Claim deps whose first download reaches the server, which spends the
         * ticket, and is then lost as `lose` says.
         * @param {ReturnType<typeof makeProtocolFake>} fake
         * @param {string} fileId
         * @param {(response: Response) => Promise<Response>} lose
         */
        const losingDownload = (fake, fileId, lose) => {
            const deps = claimDeps(fake, fileId);
            let lost = false;
            /** @type {typeof globalThis.fetch} */
            const fetch = async (input, init) => {
                const response = await fake.fetch(input, init);
                if (lost || !String(input).startsWith('/download/')) return response;
                lost = true;
                return lose(response);
            };
            return { ...deps, fetch };
        };

        it('of a drop that arrived damaged', async () => {
            const fake = makeProtocolFake();
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            const sealed = saltedShare(fake, fileId);
            const blob = fake.state.files.get(fileId)?.blob;
            if (blob) blob[blob.length - 1] ^= 1;

            const result = await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

            expect(result).toEqual({ kind: 'gone', reason: 'corrupted' });
            expect(await recorded(fake, fileId)).toBe(false);
        });

        it('of a download that broke off, which can\'t be made again', async () => {
            const fake = makeProtocolFake();
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            const deps = losingDownload(fake, fileId, async () => brokenOff());

            const result = await claimShare(saltedShare(fake, fileId), PASSWORD, deps);

            expect(result).toEqual({ kind: 'gone', reason: 'interrupted' });
            expect(await recorded(fake, fileId)).toBe(false);
        });

        it('of a download that a failing server answered after it spent the ticket', async () => {
            const fake = makeProtocolFake();
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            const deps = losingDownload(fake, fileId, async () => new Response('Bad gateway', { status: 502 }));

            const result = await claimShare(saltedShare(fake, fileId), PASSWORD, deps);

            expect(result).toEqual({ kind: 'gone', reason: 'interrupted' });
            expect(await recorded(fake, fileId)).toBe(false);
        });

        it('of a download whose answer never came, once a retry finds the ticket spent', async () => {
            const fake = makeProtocolFake();
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            const sealed = saltedShare(fake, fileId);
            const deps = losingDownload(fake, fileId, async () => { throw new TypeError('Failed to fetch'); });

            // It may never have reached the server, so nothing is final yet.
            expect(await claimShare(sealed, PASSWORD, deps)).toEqual({ kind: 'unreachable' });
            expect(reports(fake)).toEqual([]);

            expect(await claimShare(sealed, PASSWORD, deps)).toEqual({ kind: 'gone', reason: 'interrupted' });
            expect(await recorded(fake, fileId)).toBe(false);
        });

        it('of a lost download, and says so even when the report gets no answer', async () => {
            const fake = makeProtocolFake();
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            const sealed = saltedShare(fake, fileId);
            const deps = losingDownload(fake, fileId, async () => { throw new TypeError('Failed to fetch'); });
            await claimShare(sealed, PASSWORD, deps);
            fake.failNext('/report_decryption', 'network');

            expect(await claimShare(sealed, PASSWORD, deps)).toEqual({ kind: 'gone', reason: 'interrupted' });
        });

        it('never after it opened', async () => {
            const fake = makeProtocolFake();
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            const sealed = saltedShare(fake, fileId);
            await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

            await claimShare(sealed, PASSWORD, claimDeps(fake, fileId));

            expect(reports(fake)).toHaveLength(1);
            expect(await recorded(fake, fileId)).toBe(true);
        });

        // Someone else may be opening the drop right now, or this try can
        // still be made again.
        it.each([
            ['a wrong password that locks the drop', undefined, 'wrong'],
            ['a release already spent', { status: 410, body: { error: 'Already released', code: 'released' } }, PASSWORD],
            ['a drop that is gone', { status: 404, body: { error: 'Not found', code: 'not_found' } }, PASSWORD],
            ['a failing server', { status: 500, body: { error: 'Internal error' } }, PASSWORD],
            ['no answer', /** @type {const} */ ('network'), PASSWORD],
        ])('never for a release that ended in %s', async (_, failure, password) => {
            const fake = makeProtocolFake({ maxAttempts: 1 });
            const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
            if (failure) fake.failNext('/release', failure);

            const result = await claimShare(saltedShare(fake, fileId), password, claimDeps(fake, fileId));

            expect(['gone', 'unreachable']).toContain(result.kind);
            expect(reports(fake)).toEqual([]);
        });
    });

    it('names each step of a claim as it starts; a retry skips to the download', async () => {
        const fake = makeProtocolFake();
        const fileId = await fake.seedShare({ password: PASSWORD, plaintext: 'hello' });
        const sealed = saltedShare(fake, fileId);
        fake.failNext('/download', 'network');
        /** @type {import('../../../static/js/features/share-protocol/index.js').ClaimStep[]} */
        const steps = [];
        /** @type {import('../../../static/js/features/share-protocol/index.js').ClaimDeps} */
        const deps = { ...claimDeps(fake, fileId), onStep: (step) => { steps.push(step); } };

        await claimShare(sealed, PASSWORD, deps);
        expect(steps).toEqual(['unlocking', 'releasing', 'downloading']);
        steps.length = 0;

        await claimShare(sealed, PASSWORD, deps);
        expect(steps).toEqual(['downloading', 'decrypting']);
    });

    // Spreading a blob this size into String.fromCharCode overruns the
    // engine's argument limit.
    it('a large note uploads and arrives whole', async () => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        const bytes = new Uint8Array(2 * 1024 * 1024).fill(97);

        const result = await createShare({ kind: 'text', bytes }, PASSWORD, NO_OPTIONS, createDeps(fake));

        if (result.kind !== 'created') throw new Error(`the note was not created: ${JSON.stringify(result)}`);
        const opened = await claimShare(saltedShare(fake, result.fileId), PASSWORD, claimDeps(fake, result.fileId));
        expect(opened.kind === 'opened' && opened.data).toEqual(bytes);
    });

    // A note's sealed blob is its bytes and MIN_BLOB_LENGTH of envelope.
    it.each([
        ['empty', 0],
        ['a byte short of a chunk', BASE64_CHUNK_BYTES - 1],
        ['exactly a chunk', BASE64_CHUNK_BYTES],
        ['a byte over a chunk', BASE64_CHUNK_BYTES + 1],
        ['exactly two chunks', 2 * BASE64_CHUNK_BYTES],
    ])('a note sealed into %s arrives whole', async (_what, blobLength) => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        const bytes = new Uint8Array(Math.max(blobLength - shareCrypto.MIN_BLOB_LENGTH, 0)).fill(97);

        const result = await createShare({ kind: 'text', bytes }, PASSWORD, NO_OPTIONS, createDeps(fake));

        if (result.kind !== 'created') throw new Error(`the note was not created: ${JSON.stringify(result)}`);
        expect(fake.state.files.get(result.fileId)?.blob?.length).toBe(Math.max(blobLength, shareCrypto.MIN_BLOB_LENGTH));
        const opened = await claimShare(saltedShare(fake, result.fileId), PASSWORD, claimDeps(fake, result.fileId));
        expect(opened.kind === 'opened' && opened.data).toEqual(bytes);
    });

    it.each([shareCrypto.SHARE_LENGTH - 1, shareCrypto.SHARE_LENGTH + 1])('a server share of %i bytes is a refused handshake', async (length) => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        fake.failNext('/upload/begin', { status: 200, body: { file_id: crypto.randomUUID(), h: 'ab'.repeat(length) } });

        const result = await createShare({ kind: 'text', bytes: new Uint8Array([1]) }, PASSWORD, NO_OPTIONS, createDeps(fake));

        expect(result).toEqual({ kind: 'refused', reason: 'handshake_refused' });
    });

    // The refusal carries the server's code for the page to put into words;
    // `error` is English for API clients and never reaches the screen (#285).
    // A code the page can't explain is a generic failure.
    it.each([
        ['a known code', { error: 'File type not allowed', code: 'type_not_allowed' }, 'type_not_allowed'],
        ['an unknown code', { error: 'Something new went wrong', code: 'something_new' }, 'send_failed'],
        ['no code', { error: 'Something old went wrong' }, 'send_failed'],
    ])('an upload refused with %s carries its reason', async (_, body, reason) => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        fake.failNext('/upload', { status: 400, body });

        const result = await createShare({ kind: 'text', bytes: new Uint8Array([1]) }, PASSWORD, NO_OPTIONS, createDeps(fake));

        expect(result).toEqual({ kind: 'refused', reason });
    });

    it.each([
        [299, { kind: 'created', fileId: 'file-1' }],
        [300, { kind: 'refused', reason: 'send_failed' }],
    ])('an upload answered %i, at the edge of the successes', async (status, expected) => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        fake.failNext('/upload', { status, body: { file_id: 'file-1' } });

        const result = await createShare({ kind: 'text', bytes: new Uint8Array([1]) }, PASSWORD, NO_OPTIONS, createDeps(fake));

        expect(result).toEqual(expected);
    });

    // The refusal is mapped like /upload's: a rate limit or an expired
    // session shows up at begin first, since begin is the first gated call.
    it.each([
        ['a known code', 429, 'rate_limited'],
        ['an unknown code', { status: 400, body: { error: 'Something new went wrong', code: 'something_new' } }, 'handshake_refused'],
        ['no JSON body', { status: 502, body: '<html>Bad gateway</html>' }, 'handshake_refused'],
    ])('a handshake refused with %s carries its reason', async (_, failure, reason) => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        fake.failNext('/upload/begin', failure);

        const result = await createShare({ kind: 'text', bytes: new Uint8Array([1]) }, PASSWORD, NO_OPTIONS, createDeps(fake));

        expect(result).toEqual({ kind: 'refused', reason });
    });

    it('a handshake refused for an expired session says so', async () => {
        const fake = makeProtocolFake({ csrfToken: CSRF_TOKEN });
        const deps = { ...createDeps(fake), csrfToken: 'stale' };

        const result = await createShare({ kind: 'text', bytes: new Uint8Array([1]) }, PASSWORD, NO_OPTIONS, deps);

        expect(result).toEqual({ kind: 'refused', reason: 'csrf_failed' });
    });

    describe('the largest drop a request holds', () => {
        // Base64 grows in steps of three bytes, so the caps cover each remainder.
        it.each([4096, 4097, 4098, 4099])('the longest note for a %i-byte request fits in it, with every option, and one byte more does not', async (maxBytes) => {
            const longest = maxDropNoteBytes(maxBytes, WIDEST_OPTIONS);
            const note = (/** @type {number} */ length) => uploadedForm({ kind: 'text', bytes: new Uint8Array(length) }, WIDEST_OPTIONS);

            const fits = await note(longest);
            expect(await longestBody(fits)).toBeLessThanOrEqual(maxBytes);
            // The room the memo and the email leave the note, as they are sent.
            const room = maxBytes - DROP_FORM_BYTES - await optionBodyBytes(fits);
            expect(String(fits.get('note_text')).length).toBeLessThanOrEqual(room);
            expect(String((await note(longest + 1)).get('note_text')).length).toBeGreaterThan(room);
            // The memo and the email take their own room, not DROP_FORM_BYTES'.
            expect(maxDropNoteBytes(maxBytes, WIDEST_OPTIONS)).toBeLessThan(maxDropNoteBytes(maxBytes, NO_OPTIONS));
        });

        // Without a memo or an email, the sealed note or file fills all the
        // room DROP_FORM_BYTES leaves, and one byte more is over it.
        it.each([4096, 4097, 4098, 4099])('the longest note for a %i-byte request fills its room, and one byte more is over it', async (maxBytes) => {
            const room = maxBytes - DROP_FORM_BYTES;
            const noteChars = async (/** @type {number} */ length) => String(
                (await uploadedForm({ kind: 'text', bytes: new Uint8Array(length) }, NO_OPTIONS)).get('note_text')).length;
            const longest = maxDropNoteBytes(maxBytes, NO_OPTIONS);

            expect(await noteChars(longest)).toBeLessThanOrEqual(room);
            expect(room - await noteChars(longest)).toBeLessThan(BASE64_GROUP_CHARS);
            expect(await noteChars(longest + 1)).toBeGreaterThan(room);
        });

        it('the longest file fills its room to the byte, and one byte more is over it', async () => {
            const maxBytes = 8192;
            const sent = async (/** @type {number} */ length) => {
                const file = sealedFile(await uploadedForm({ kind: 'file', name: 'plan.txt', bytes: new Uint8Array(length) }, NO_OPTIONS));
                return file.size + file.name.length;
            };
            const longest = maxDropFileBytes(maxBytes, 'plan.txt', NO_OPTIONS);

            expect(await sent(longest)).toBe(maxBytes - DROP_FORM_BYTES);
            expect(await sent(longest + 1)).toBe(maxBytes - DROP_FORM_BYTES + 1);
        });

        it('the shortest note that fills its base64 needs room for its envelope', async () => {
            const length = BASE64_GROUP_BYTES - (shareCrypto.MIN_BLOB_LENGTH % BASE64_GROUP_BYTES);
            const form = await uploadedForm({ kind: 'text', bytes: new Uint8Array(length) }, NO_OPTIONS);
            const smallest = DROP_FORM_BYTES + String(form.get('note_text')).length;

            expect(maxDropNoteBytes(smallest, NO_OPTIONS)).toBe(length);
            expect(maxDropNoteBytes(smallest - 1, NO_OPTIONS)).toBe(Math.max(0, length - BASE64_GROUP_BYTES));
            // Never negative, however small the cap.
            expect(maxDropNoteBytes(0, NO_OPTIONS)).toBe(0);
        });

        // The name travels inside the ciphertext, in UTF-8 and cut at
        // MAX_NAME_BYTES; its extension goes out as the part's file name too.
        it.each([
            ['a short name', 'plan.txt'],
            ['a name of two-byte letters', 'żółć.żółć'],
            ['a name with no dot, all extension', 'readme'],
            ['the longest name sent whole', `${'n'.repeat(MAX_NAME_BYTES - '.txt'.length)}.txt`],
            ['a name one byte too long to be sent whole', `${'n'.repeat(MAX_NAME_BYTES - '.txt'.length + 1)}.txt`],
            ['a name cut in the middle of a two-byte letter', `${'ż'.repeat(Math.ceil(MAX_NAME_BYTES / 2))}.txt`],
        ])('the longest file under %s fits in the request, with every option', async (_, name) => {
            // Room for the longest name, the form, the options and the envelope, and some data.
            const maxBytes = MAX_NAME_BYTES + 4096;
            const longest = maxDropFileBytes(maxBytes, name, WIDEST_OPTIONS);
            const file = (/** @type {number} */ length) => uploadedForm({ kind: 'file', name, bytes: new Uint8Array(length) }, WIDEST_OPTIONS);

            expect(await longestBody(await file(longest))).toBeLessThanOrEqual(maxBytes);
        });

        it('an empty file needs room for its envelope, its name and its extension', async () => {
            const form = await uploadedForm({ kind: 'file', name: 'plan.txt', bytes: new Uint8Array(0) }, NO_OPTIONS);
            const smallest = DROP_FORM_BYTES + sealedFile(form).size + sealedFile(form).name.length;

            expect(maxDropFileBytes(smallest, 'plan.txt', NO_OPTIONS)).toBe(0);
            // Below zero, so that even an empty file is over it.
            expect(maxDropFileBytes(smallest - 1, 'plan.txt', NO_OPTIONS)).toBe(-1);
        });

        // Counted to the byte: a longer memo or email leaves the longest
        // file's request exactly as long as before.
        it.each([
            ['memo', { privateNote: 'a' }, { privateNote: 'żółw 🐝\nand a second line\r\nand a third\r' }],
            ['email', { notificationEmail: 'a@b.test' }, { notificationEmail: 'żółw.and.a.longer.name@example.test' }],
        ])('the %s takes its own room, to the byte', async (_, short, long) => {
            const maxBytes = 8192;
            const longestBodyWith = async (/** @type {Partial<typeof NO_OPTIONS>} */ options) => {
                const all = { ...NO_OPTIONS, ...options };
                return longestBody(await uploadedForm(
                    { kind: 'file', name: 'plan.txt', bytes: new Uint8Array(maxDropFileBytes(maxBytes, 'plan.txt', all)) }, all));
            };

            expect(await longestBodyWith(long)).toBe(await longestBodyWith(short));
        });
    });
});
