import assert from 'node:assert/strict';
import test from 'node:test';
import { countCharacters } from '../../static/js/lib/count-characters.js';

// Each count is what Python's len() gives, which the server's limits use.
for (const [text, count] of /** @type {[string, number][]} */ ([
    ['', 0],
    ['x', 1],
    ['ż', 1],
    ['z\u0307', 2],
    ['🔑', 1],
    ['👨\u200d💻', 3],
    ['\ud83d', 1],
    ['a 🔑 b', 5],
])) {
    test(`${JSON.stringify(text)} has ${count} characters`, () => {
        assert.equal(countCharacters(text), count);
    });
}
