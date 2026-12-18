import assert from 'node:assert/strict';
import test from 'node:test';
import {
    encodeName, MAX_NAME_BYTES, MIN_PLAINTEXT_LENGTH, NAME_LENGTH_BYTES, packPayload, parsePayload, RECEIPT_LENGTH,
} from '../../static/js/lib/bkp.js';

const encoder = new TextEncoder();
const CORRUPT = { message: 'Invalid password or corrupted data' };

// The sizes stored drops rely on. Every other test imports the constant.
test('the shortest plaintext is 42 bytes: header (8), receipt (32) and name length (2)', () => {
    assert.equal(MIN_PLAINTEXT_LENGTH, 42);
});

test("a name's length takes 2 bytes", () => {
    assert.equal(NAME_LENGTH_BYTES, 2);
});

test('the longest name is 65535 bytes, all its length bytes can count', () => {
    assert.equal(MAX_NAME_BYTES, 65535);
    assert.equal(MAX_NAME_BYTES, 2 ** (8 * NAME_LENGTH_BYTES) - 1);
});

test('a payload round-trips its data, receipt and name', () => {
    const data = encoder.encode('payload \x00\x01');
    const { plain, receipt } = packPayload(data, 'notes.txt');
    assert.deepEqual(parsePayload(plain), { data, receipt, name: 'notes.txt' });
});

test('a name round-trips on either side of what one length byte holds', () => {
    const data = encoder.encode('data');
    for (const length of [255, 256]) {
        const name = 'n'.repeat(length);
        const opened = parsePayload(packPayload(data, name).plain);
        assert.equal(opened.name, name);
        assert.deepEqual(opened.data, data);
    }
});

test('a name keeps as many utf-8 bytes as its length field can count', () => {
    const data = encoder.encode('data');
    for (const length of [MAX_NAME_BYTES, MAX_NAME_BYTES + 1]) {
        const opened = parsePayload(packPayload(data, 'n'.repeat(length)).plain);
        assert.equal(opened.name, 'n'.repeat(MAX_NAME_BYTES));
        assert.deepEqual(opened.data, data);
    }
});

test('the smallest plaintext, with no name and no data, parses', () => {
    const { plain, receipt } = packPayload(new Uint8Array(0), '');
    assert.equal(plain.length, MIN_PLAINTEXT_LENGTH);
    assert.deepEqual(parsePayload(plain), { data: new Uint8Array(0), receipt, name: '' });
});

test('a plaintext shorter than the fixed header is rejected', () => {
    const { plain } = packPayload(new Uint8Array(0), '');
    assert.throws(() => parsePayload(plain.slice(0, MIN_PLAINTEXT_LENGTH - 1)), CORRUPT);
});

test('a plaintext with one wrong header byte is rejected', () => {
    for (const byteIndex of [0, 7]) {
        const { plain } = packPayload(encoder.encode('data'), 'a.txt');
        plain[byteIndex] ^= 0x01;
        assert.throws(() => parsePayload(plain), CORRUPT, `header byte ${byteIndex}`);
    }
});

test('a plaintext that ends exactly after its name parses', () => {
    const { plain } = packPayload(new Uint8Array(0), 'a.txt');
    const opened = parsePayload(plain);
    assert.equal(opened.name, 'a.txt');
    assert.equal(opened.data.length, 0);
});

test('a plaintext shorter than its declared name is rejected', () => {
    const { plain } = packPayload(new Uint8Array(0), 'a.txt');
    assert.throws(() => parsePayload(plain.slice(0, plain.length - 1)), CORRUPT);
});

test('a receipt is 32 bytes: the server keeps its SHA-256', () => {
    assert.equal(RECEIPT_LENGTH, 32);
});

// The cut counts bytes, so it can fall inside a letter: the name still opens,
// its broken last letter shown as U+FFFD, as the CLI's decoder shows it.
for (const [letters, tail] of [
    ['ż', '\ufffd'], // two bytes, and the limit is odd
    ['🔑', '\ufffd'], // four bytes, three of the last one kept
    ['€a', '€'], // three and one: the cut falls between two letters
    ['z\u0307', ''], // a letter and its accent, three bytes: the cut falls between pairs
]) {
    test(`a name of ${JSON.stringify(letters)} cut at its byte limit opens with what was kept`, () => {
        const fit = Math.floor(MAX_NAME_BYTES / encoder.encode(letters).length);
        const name = letters.repeat(fit + 1);
        assert.equal(encodeName(name).length <= MAX_NAME_BYTES, true);

        const opened = parsePayload(packPayload(encoder.encode('data'), name).plain);
        assert.equal(opened.name, letters.repeat(fit) + tail);
        assert.deepEqual(opened.data, encoder.encode('data'));
    });
}

test('a name cut between a letter and its accent keeps the letter without it', () => {
    // Two one-byte letters first move the cut to just after a z, before its
    // two-byte accent: as the CLI shows it, the z stays and the accent goes.
    const prefix = 'ab';
    const pair = 'z\u0307';
    const room = MAX_NAME_BYTES - encoder.encode(prefix).length;
    const fit = Math.floor(room / encoder.encode(pair).length);
    assert.equal(room - fit * encoder.encode(pair).length, encoder.encode('z').length);

    const opened = parsePayload(packPayload(encoder.encode('data'), prefix + pair.repeat(fit + 1)).plain);
    assert.equal(opened.name, `${prefix}${pair.repeat(fit)}z`);
});

test('a name of multi-byte letters is counted in bytes, not letters', () => {
    for (const name of ['', 'a', 'ż', '🔑', 'z\u0307']) {
        const opened = parsePayload(packPayload(new Uint8Array(0), name).plain);
        assert.equal(opened.name, name);
    }
    assert.equal(encodeName('🔑').length, 4);
});

test('a plaintext whose name length points past its end by one byte is rejected', () => {
    const { plain } = packPayload(new Uint8Array(0), 'a.txt');
    plain[MIN_PLAINTEXT_LENGTH - 1] += 1;
    assert.throws(() => parsePayload(plain), CORRUPT);
});
