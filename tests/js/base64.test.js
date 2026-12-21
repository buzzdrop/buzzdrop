import assert from 'node:assert/strict';
import test from 'node:test';
import { BASE64_GROUP_BYTES, BASE64_GROUP_CHARS, bytesInBase64Chars } from '../../static/js/lib/base64.js';

const base64Length = (/** @type {number} */ bytes) => btoa('x'.repeat(bytes)).length;

test('the bytes that fit in base64 of a given length fill it, and one byte more does not fit', () => {
    // Each remainder of a group, so a partial group is never counted.
    for (let chars = 2 * BASE64_GROUP_CHARS; chars < 3 * BASE64_GROUP_CHARS; chars += 1) {
        const bytes = bytesInBase64Chars(chars);
        assert.ok(base64Length(bytes) <= chars, `${bytes} bytes in ${chars} characters`);
        assert.ok(base64Length(bytes + 1) > chars, `${bytes + 1} bytes over ${chars} characters`);
    }
});

test('one group is the least that holds any byte', () => {
    assert.equal(bytesInBase64Chars(BASE64_GROUP_CHARS), BASE64_GROUP_BYTES);
    assert.equal(bytesInBase64Chars(BASE64_GROUP_CHARS - 1), 0);
    assert.equal(bytesInBase64Chars(0), 0);
});

test('no room, or less than none, holds no bytes', () => {
    assert.equal(bytesInBase64Chars(-1), 0);
    assert.equal(bytesInBase64Chars(-BASE64_GROUP_CHARS), 0);
});
