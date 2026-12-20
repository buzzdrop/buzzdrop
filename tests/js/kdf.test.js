import assert from 'node:assert/strict';
import test from 'node:test';
import { SALT_LENGTH } from '../../static/js/lib/crypto.js';
import { ITERATIONS, pbkdf2Master } from '../../static/js/lib/kdf.js';

test('a key takes 600000 iterations: another opens nothing already stored', () => {
    assert.equal(ITERATIONS, 600000);
});

// NFD against NFC is pinned by PASSWORD_VECTORS (crypto.test.js, #574).
test('a password is normalized to NFC, not NFKC: a compatibility form stays another password', async () => {
    const salt = new Uint8Array(SALT_LENGTH);
    assert.notDeepEqual(await pbkdf2Master('\ufb01', salt), await pbkdf2Master('fi', salt));
});
