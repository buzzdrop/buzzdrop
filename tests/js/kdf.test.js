import assert from 'node:assert/strict';
import test from 'node:test';
import { ITERATIONS } from '../../static/js/lib/kdf.js';

test('a key takes 600000 iterations: another opens nothing already stored', () => {
    assert.equal(ITERATIONS, 600000);
});
