import assert from 'node:assert/strict';
import test from 'node:test';
import { MAX_NAME_BYTES, MIN_PLAINTEXT_LENGTH, packPayload, parsePayload } from '../../static/js/lib/bkp.js';

const encoder = new TextEncoder();
const CORRUPT = { message: 'Invalid password or corrupted data' };

// The sizes stored drops rely on. Every other test imports the constant.
test('the shortest plaintext is 42 bytes: header (8), receipt (32) and name length (2)', () => {
    assert.equal(MIN_PLAINTEXT_LENGTH, 42);
});

test('the longest name is 65535 bytes, all its two length bytes can count', () => {
    assert.equal(MAX_NAME_BYTES, 65535);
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
