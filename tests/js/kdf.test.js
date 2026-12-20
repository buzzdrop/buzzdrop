import assert from 'node:assert/strict';
import test from 'node:test';
import { ITERATIONS, pbkdf2Master } from '../../static/js/lib/kdf.js';

test('a key takes 600000 iterations: another opens nothing already stored', () => {
    assert.equal(ITERATIONS, 600000);
});

test('a password is normalized to NFC first: an accent written apart is the same password (#574)', async () => {
    const salt = new Uint8Array(16);
    assert.deepEqual(await pbkdf2Master('e\u0301', salt), await pbkdf2Master('\u00e9', salt));
    // NFC, not NFKC: a compatibility form stays another password
    assert.notDeepEqual(await pbkdf2Master('\ufb01', salt), await pbkdf2Master('fi', salt));
});
