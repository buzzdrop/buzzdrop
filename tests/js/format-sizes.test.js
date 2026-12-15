// The sizes, in bytes, of what the browser exchanges with the server and the
// CLI. A change to one locks people out of stored drops, or leaves the three
// speaking different formats, so this file states the numbers. Every other
// test imports the constant. The server's and the CLI's half is
// tests/unit/test_format_sizes.py.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as bkp from '../../static/js/lib/bkp.js';
import * as drop from '../../static/js/lib/crypto.js';
import * as dropzone from '../../static/js/lib/dropzone-crypto.js';

test('a drop: its salt, its server share and its smallest blob', () => {
    assert.deepEqual([drop.SALT_LENGTH, drop.SHARE_LENGTH, drop.MIN_BLOB_LENGTH], [16, 32, 90]);
});

test('a dropzone: its salt, its wrapped keys and its smallest submission', () => {
    assert.deepEqual([dropzone.SALT_LENGTH, dropzone.WRAPPED_LENGTH, dropzone.MIN_SUBMISSION_LENGTH], [16, 60, 32]);
});

test('the plaintext in both: its smallest size and its longest name', () => {
    assert.deepEqual([bkp.MIN_PLAINTEXT_LENGTH, bkp.MAX_NAME_BYTES], [42, 65535]);
});
