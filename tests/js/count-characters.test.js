import assert from 'node:assert/strict';
import test from 'node:test';
import { countCharacters } from '../../static/js/lib/count-characters.js';

// Each count is what Python's len() gives, which the server's limits use.
/** @type {[string, string, number][]} */
const COUNTS = [
    ['an empty text', '', 0],
    ['a letter', 'x', 1],
    ['a letter of two bytes', 'ż', 1],
    ['a letter with its accent typed apart: it is not normalized', 'z\u0307', 2],
    ['spaces at the ends: it does not trim', ' a ', 3],
    ['a line break and a tab', 'a\n\tb', 4],
    ['invisible characters', 'a\u200b\u00a0b', 4],
    ['the last character of one UTF-16 unit', '\uffff', 1],
    ['the first character of two UTF-16 units', '\u{10000}', 1],
    ['the last character there is', '\u{10ffff}', 1],
    ['an emoji', '🔑', 1],
    ['emoji among letters', 'a 🔑 b', 5],
    ['an emoji with a skin tone', '👍🏽', 2],
    ['a flag', '🇵🇱', 2],
    ['an emoji joined from two', '👨\u200d💻', 3],
    ['half an emoji', '\ud83d', 1],
    ['the halves of an emoji the wrong way round', '\udd11\ud83d', 2],
];

for (const [what, text, count] of COUNTS) {
    test(`countCharacters: ${what} (${count})`, () => {
        assert.equal(countCharacters(text), count);
    });
}
