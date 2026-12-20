import assert from 'node:assert/strict';
import test from 'node:test';
import {
    downloadTicket, IV_LENGTH, MIN_BLOB_LENGTH, open, openSalted, receiptHash, SALT_LENGTH, seal, SHARE_LENGTH,
    TAG_LENGTH,
} from '../../static/js/lib/crypto.js';
import { bytesToHex, hexToBytes } from '../../static/js/lib/hex.js';

const encoder = new TextEncoder();

// Deterministic fixtures, byte-identical to tests/unit/test_cli_crypto.py:
// salt = 0x00..0x0f, iv = 0x10..0x1b, h = 0x20..0x3f, receipt = 0x40..0x5f,
// password 'fixture-password-123', name 'fixture.txt', plaintext payload
// 'fixture-data' (inside ct: 'BKP-FIL2' ‖ receipt ‖ name_len ‖ name ‖ data).
const FIXTURE_PASSWORD = 'fixture-password-123';
const FIXTURE_DATA = encoder.encode('fixture-data');
const FIXTURE_NAME = 'fixture.txt';
const V3_FIXTURE = Uint8Array.from(
    Buffer.from(
        '424b5633' +
        '000102030405060708090a0b0c0d0e0f' +
        '101112131415161718191a1b' +
        '9d9e3a85dc0667b82d932f2ff111e26d53863a05b353260ca7f44e971372b9' +
        '1bc0238a04ef05c5b181fd357cbea013ea3d0aea2827e2a9a028d27eca72df' +
        '74344c7ea12e03f2d5554b18f6b1a2eeda326a',
        'hex',
    ),
);
const V3_FIXTURE_H = hexToBytes(
    '202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f');
const V3_FIXTURE_V =
    '0ec3a6fe37dd4e652583c3dcde17bad20e019cbbf47d8f281bbf3f028ab482db';
const V3_FIXTURE_RECEIPT = hexToBytes(
    '404142434445464748494a4b4c4d4e4f505152535455565758595a5b5c5d5e5f');

const UNSUPPORTED = { message: 'Unsupported share format' };
const CORRUPT = { message: 'Invalid password or corrupted data' };
const BAD_SHARE = { message: `server share H must be ${SHARE_LENGTH} bytes` };

const randomShare = () => crypto.getRandomValues(new Uint8Array(SHARE_LENGTH));

/** @param {number} length */
const bkv3Blob = (length) => {
    const blob = new Uint8Array(length);
    blob.set(encoder.encode('BKV3'));
    return blob;
};

/**
 * A copy of the blob's salt, the 16 bytes after the 'BKV3' magic.
 * @param {Uint8Array} blob
 */
const saltOf = (blob) => blob.slice(4, 4 + 16);

// The sizes stored drops and the server rely on: with another one, what is
// already stored no longer opens. Every other test imports the constant.
test('a drop salt is 16 bytes', () => {
    assert.equal(SALT_LENGTH, 16);
});

test('the server share H is 32 bytes', () => {
    assert.equal(SHARE_LENGTH, 32);
});

test('an iv is 12 bytes', () => {
    assert.equal(IV_LENGTH, 12);
});

test('a GCM tag is 16 bytes', () => {
    assert.equal(TAG_LENGTH, 16);
});

// Passwords run through PBKDF2 as the UTF-8 bytes of their NFC form, as the
// CLI does (V3_FIXTURE's salt; each verifier from cli/buzz, in
// test_cli_crypto.py too). An accent written apart (NFD) is the same
// password as the precomposed letter (#574).
const PASSWORD_VECTORS = [
    ['zażółć 🔑', '3957f5ccd31a06da53da29ef492ff507c65616fb4f7fb2057fa33dcdb199934d'],
    ['\u017c', '98143e93f19d4cd022b74cf3cd157d6929a93e24dcc5d25e36471526cd31769e'],
    ['z\u0307', '98143e93f19d4cd022b74cf3cd157d6929a93e24dcc5d25e36471526cd31769e'],
    ['', '106d00799b601d44911b42ba01de8d9459e4e5ee826e8b97e20043c02e4cc4c8'],
    ['e\u0301', 'c1460c2d11f69323612c9603757ac50a204f27f52ceefd7588c9a978953c6161'],
    ['\u00e9', 'c1460c2d11f69323612c9603757ac50a204f27f52ceefd7588c9a978953c6161'],
];

for (const [password, verifier] of PASSWORD_VECTORS) {
    test(`the password ${JSON.stringify(password)} derives the verifier the CLI derives`, async () => {
        const attempt = await openSalted(saltOf(V3_FIXTURE)).unlock(password);
        assert.equal(bytesToHex(attempt.verifier), verifier);
    });
}

test('the shortest drop is 90 bytes: its envelope (48) around an empty plaintext (42)', () => {
    assert.equal(MIN_BLOB_LENGTH, 90);
});

test('seal produces a BKV3 envelope with a verifier and a receipt', async () => {
    const { blob, verifier, receipt } = await seal(encoder.encode('secret'), 'pw', randomShare());
    assert.deepEqual([...blob.slice(0, 4)], [...encoder.encode('BKV3')]);
    assert.equal(verifier.length, 32);
    assert.equal(receipt.length, 32);
});

test('a sealed share opens with its password and the server share', async () => {
    const h = randomShare();
    const data = encoder.encode('key-release payload \x00\x01');
    const sealed = await seal(data, 'pw', h, 'zażółć gęślą.txt');

    const attempt = await open(sealed.blob).unlock('pw');
    assert.deepEqual(attempt.verifier, sealed.verifier);
    const opened = await attempt.finish(h);
    assert.deepEqual(opened.data, data);
    assert.deepEqual(opened.receipt, sealed.receipt);
    assert.equal(opened.name, 'zażółć gęślą.txt');
});

test('a drop opens whether its password\'s accents are written apart or not (#574)', async () => {
    // NFD when sealing, NFC when opening: both clients derive from NFC
    const h = randomShare();
    const sealed = await seal(encoder.encode('x'), 'Ze\u0301ro zaz\u0307o\u0301\u0142c\u0301 1234', h);

    const attempt = await open(sealed.blob).unlock('Z\u00e9ro za\u017c\u00f3\u0142\u0107 1234');
    assert.deepEqual(attempt.verifier, sealed.verifier);
    assert.deepEqual((await attempt.finish(h)).data, encoder.encode('x'));
});

test('unlocking derives the master key once per attempt', async () => {
    const h = randomShare();
    const { blob } = await seal(encoder.encode('x'), 'pw', h);
    const deriveBits = crypto.subtle.deriveBits;
    let pbkdf2 = 0;
    crypto.subtle.deriveBits = function (algorithm, ...rest) {
        if (/** @type {Algorithm} */ (algorithm).name === 'PBKDF2') pbkdf2 += 1;
        return deriveBits.call(this, algorithm, ...rest);
    };
    try {
        const attempt = await open(blob).unlock('pw');
        await attempt.finish(h);
    } finally {
        crypto.subtle.deriveBits = deriveBits;
    }
    assert.equal(pbkdf2, 1);
});

test('receiptHash is the hex SHA-256 of the receipt', async () => {
    const { receipt } = await seal(encoder.encode('x'), 'pw', randomShare());
    const expected = bytesToHex(new Uint8Array(await crypto.subtle.digest('SHA-256', receipt)));
    assert.equal(await receiptHash(receipt), expected);
});

test('seal and finish reject a malformed server share', async () => {
    const h = randomShare();
    const { blob } = await seal(encoder.encode('x'), 'pw', h);
    await assert.rejects(seal(encoder.encode('x'), 'pw', h.slice(0, SHARE_LENGTH - 1)), BAD_SHARE);
    await assert.rejects(seal(encoder.encode('x'), 'pw', new Uint8Array(SHARE_LENGTH + 1)), BAD_SHARE);
    const attempt = await open(blob).unlock('pw');
    await assert.rejects(attempt.finish(h.slice(0, SHARE_LENGTH - 1)), BAD_SHARE);
    await assert.rejects(attempt.finish(new Uint8Array(SHARE_LENGTH + 1)), BAD_SHARE);
    // @ts-expect-error -- a non-bytes H must be rejected by the runtime guard
    await assert.rejects(attempt.finish('not-bytes'), BAD_SHARE);
});

test('python-generated v3 fixture opens in JS', async () => {
    const attempt = await open(V3_FIXTURE).unlock(FIXTURE_PASSWORD);
    assert.equal(bytesToHex(attempt.verifier), V3_FIXTURE_V);
    const { data, receipt, name } = await attempt.finish(V3_FIXTURE_H);
    assert.deepEqual(data, FIXTURE_DATA);
    assert.deepEqual(receipt, V3_FIXTURE_RECEIPT);
    assert.equal(name, FIXTURE_NAME);
});

test('a share cannot open without the server share or the password', async () => {
    const h = randomShare();
    const { blob } = await seal(encoder.encode('x'), 'pw', h);
    // Wrong H fails the GCM tag...
    await assert.rejects((await open(blob).unlock('pw')).finish(randomShare()));
    // ...and a wrong password fails even with the right H.
    await assert.rejects((await open(blob).unlock('wrong')).finish(h));
});

test('non-BKV3 payloads are rejected outright', async () => {
    const { blob } = await seal(encoder.encode('x'), 'pw', randomShare());
    const bkv2 = new Uint8Array(blob);
    bkv2[3] = '2'.charCodeAt(0); // 'BKV2'
    assert.throws(() => open(bkv2), UNSUPPORTED);
    assert.throws(() => open(crypto.getRandomValues(new Uint8Array(64))), UNSUPPORTED);
    assert.throws(() => open(new Uint8Array(4)), UNSUPPORTED);
});

test('a nameless seal opens with an empty name', async () => {
    const h = randomShare();
    const { blob } = await seal(encoder.encode('note'), 'pw', h);
    const opened = await (await open(blob).unlock('pw')).finish(h);
    assert.equal(opened.name, '');
});

test('a BKV3 blob of the minimum length parses, one byte less does not', () => {
    assert.doesNotThrow(() => open(bkv3Blob(MIN_BLOB_LENGTH)));
    assert.throws(() => open(bkv3Blob(MIN_BLOB_LENGTH - 1)), UNSUPPORTED);
});

test('openSalted rejects a salt of any other size', () => {
    // @ts-expect-error -- a non-bytes salt must be rejected by the runtime guard
    assert.throws(() => openSalted(undefined), UNSUPPORTED);
    // @ts-expect-error -- as above, an array is not bytes
    assert.throws(() => openSalted(Array(16).fill(0)), UNSUPPORTED);
    assert.throws(() => openSalted(new Uint8Array(SALT_LENGTH - 1)), UNSUPPORTED);
    assert.throws(() => openSalted(new Uint8Array(SALT_LENGTH + 1)), UNSUPPORTED);
});

test('a salt-only share opens the blob that carries its salt', async () => {
    const h = randomShare();
    const data = encoder.encode('salted');
    const sealed = await seal(data, 'pw', h, 'a.txt');
    const attempt = await openSalted(saltOf(sealed.blob)).unlock('pw');
    assert.deepEqual(attempt.verifier, sealed.verifier);
    const opened = await attempt.finish(h, sealed.blob);
    assert.deepEqual(opened.data, data);
    assert.equal(opened.name, 'a.txt');
});

test("a salt-only share rejects a blob whose salt differs from the page's", async () => {
    const h = randomShare();
    const { blob } = await seal(encoder.encode('x'), 'pw', h);
    for (const byteIndex of [0, 15]) {
        const salt = saltOf(blob);
        salt[byteIndex] ^= 0x01;
        const attempt = await openSalted(salt).unlock('pw');
        await assert.rejects(attempt.finish(h, blob), CORRUPT, `salt byte ${byteIndex}`);
    }
});

test('a salt-only share rejects a missing blob', async () => {
    const { blob } = await seal(encoder.encode('x'), 'pw', randomShare());
    const attempt = await openSalted(saltOf(blob)).unlock('pw');
    await assert.rejects(attempt.finish(randomShare()), UNSUPPORTED);
});

test('downloadTicket accepts a 32-byte server share and rejects a malformed one', async () => {
    assert.match(await downloadTicket(randomShare()), /^[0-9a-f]{64}$/);
    await assert.rejects(downloadTicket(randomShare().slice(0, SHARE_LENGTH - 1)), BAD_SHARE);
    await assert.rejects(downloadTicket(new Uint8Array(SHARE_LENGTH + 1)), BAD_SHARE);
    // @ts-expect-error -- a non-bytes H must be rejected by the runtime guard
    await assert.rejects(downloadTicket(undefined), BAD_SHARE);
});

test('the AES-GCM file key is never extractable', async () => {
    const importKey = crypto.subtle.importKey;
    /** @type {CryptoKey[]} */
    const keys = [];
    /** @type {(...args: Parameters<typeof importKey>) => Promise<CryptoKey>} */
    const spy = async function (...args) {
        const key = await importKey.apply(crypto.subtle, args);
        if (key.algorithm.name === 'AES-GCM') keys.push(key);
        return key;
    };
    crypto.subtle.importKey = /** @type {typeof importKey} */ (spy);
    try {
        const h = randomShare();
        const { blob } = await seal(encoder.encode('x'), 'pw', h);
        await (await open(blob).unlock('pw')).finish(h);
    } finally {
        crypto.subtle.importKey = importKey;
    }
    assert.ok(keys.length > 0, 'no AES-GCM key was imported');
    for (const key of keys) assert.equal(key.extractable, false);
});
