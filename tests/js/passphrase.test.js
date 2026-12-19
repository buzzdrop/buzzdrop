import assert from 'node:assert/strict';
import test from 'node:test';

import { EFF_WORDLIST } from '../../static/js/lib/eff-wordlist.js';
import {
    assessPassword,
    COMMON_PASSWORD_BITS,
    DIGIT_POOL_SIZE,
    DIGIT_TAIL_PENALTY_BITS,
    generatePassphrase,
    LOWERCASE_POOL_SIZE,
    MAX_PASSPHRASE_WORDS,
    MAX_SEQUENTIAL_FRACTION,
    MIN_DISTINCT_CHARACTERS,
    MIN_ENTROPY_BITS,
    MIN_PASSPHRASE_WORDS,
    MIN_TAIL_DIGITS,
    NON_ASCII_POOL_SIZE,
    PASSPHRASE_WORDS,
    REPETITIVE_MAX_BITS,
    SEQUENTIAL_MAX_BITS,
    SIMPLE_PASSWORD_CREDIT,
    SIMPLE_PASSWORD_LENGTH,
    SIMPLE_POOL_MAX_SIZE,
    STRONG_ENTROPY_BITS,
    SYMBOL_POOL_SIZE,
} from '../../static/js/lib/passphrase.js';

const WORD_SET = new Set(EFF_WORDLIST);

/**
 * @param {string} phrase
 * @returns {string[]}
 */
function passphraseWords(phrase) {
    const fragments = phrase.split('-');
    const words = [];
    for (let i = 0; i < fragments.length; i++) {
        // Four EFF words contain a hyphen themselves, so a pair that joins
        // into a real word is one word.
        const joined = `${fragments[i]}-${fragments[i + 1]}`;
        if (WORD_SET.has(joined)) {
            words.push(joined);
            i++;
        } else {
            words.push(fragments[i]);
        }
    }
    return words;
}

test('wordlist is the full EFF large wordlist', () => {
    assert.equal(EFF_WORDLIST.length, 7776);
    assert.equal(WORD_SET.size, 7776);
});

test('a generated passphrase has at least 6 words: fewer are easier to guess', () => {
    assert.ok(PASSPHRASE_WORDS >= 6);
});

test('a generated passphrase has as many words as asked, none included', () => {
    for (const count of [0, 1, MAX_PASSPHRASE_WORDS]) {
        const phrase = generatePassphrase(count);
        assert.equal(phrase === '' ? 0 : passphraseWords(phrase).length, count);
    }
});

test('a generated passphrase has its default number of EFF words', () => {
    const phrase = generatePassphrase();
    const parts = passphraseWords(phrase);
    assert.equal(parts.length, PASSPHRASE_WORDS);
    for (const part of parts) {
        assert.ok(WORD_SET.has(part), `${part} not in wordlist`);
    }
});

test('generated passphrases are strong and not blocked', () => {
    for (let i = 0; i < 10; i++) {
        const result = assessPassword(generatePassphrase());
        assert.equal(result.strength, 'strong');
        assert.equal(result.blocked, false);
        assert.ok(result.bits >= STRONG_ENTROPY_BITS);
    }
});

test('a drawn hyphenated word counts as one word', (t) => {
    const drawn = ['drop-down', 'abacus', 'felt-tip', 't-shirt', 'abdomen', 'yo-yo'];
    const indices = drawn.map((word) => EFF_WORDLIST.indexOf(word));
    t.mock.method(globalThis.crypto, 'getRandomValues', (/** @type {Uint32Array} */ buffer) => {
        buffer[0] = /** @type {number} */ (indices.shift());
        return buffer;
    });

    const parts = passphraseWords(generatePassphrase());

    assert.deepEqual(parts, drawn);
    for (const part of parts) {
        assert.ok(WORD_SET.has(part), `${part} not in wordlist`);
    }
});

test('generation is not deterministic', () => {
    const phrases = new Set(Array.from({ length: 20 }, () => generatePassphrase()));
    assert.ok(phrases.size > 1);
});

test('common passwords are blocked, including leet variants', () => {
    for (const pw of ['password', 'P4ssw0rd!', 'qwerty123', 'letmein2024', 'buzzdrop']) {
        const result = assessPassword(pw);
        assert.equal(result.blocked, true, `${pw} should be blocked`);
        assert.equal(result.strength, 'common');
        assert.equal(result.bits, COMMON_PASSWORD_BITS);
    }
});

test('short simple passwords are blocked', () => {
    for (const pw of ['hunter2', 'abcdefghi', 'aaaaaaaaaa', 'abcabcabcabc']) {
        assert.equal(assessPassword(pw).blocked, true, `${pw} should be blocked`);
    }
});

test('sequential input is capped', () => {
    const result = assessPassword('abcdefghijklmnopqrstuvwxyz');
    assert.ok(result.bits < MIN_ENTROPY_BITS);
    assert.equal(result.blocked, true);
});

test('long random-ish mixed password is acceptable', () => {
    const result = assessPassword('xk9#mQ2$vL7!pR4w');
    assert.equal(result.blocked, false);
    assert.ok(result.bits >= STRONG_ENTROPY_BITS);
});

test('typed EFF passphrase gets exact word-count credit', () => {
    const result = assessPassword('abacus-abdomen-abide-ability');
    // 4 * log2(7776) ≈ 51.7 bits -> fair, not blocked
    assert.equal(result.blocked, false);
    assert.equal(result.strength, 'fair');
    assert.ok(Math.abs(result.bits - 4 * Math.log2(7776)) < 0.01);
});

// The estimate moves in steps of whole characters and character kinds, so
// these score as near to each limit as a password gets.
test('a password needs at least 45 bits: lowering that weakens every drop', () => {
    assert.equal(MIN_ENTROPY_BITS, 45);
});

test('weak gives way to fair, and fair to strong, at their limits', () => {
    for (const [password, bits, strength] of /** @type {const} */ ([
        ['qM#xK%w', 44.87, 'weak'],
        ['qmxkwtzbn27', 45.50, 'fair'],
        ['qmxkwtzbnphvrj27', 74.72, 'fair'],
        ['qmxkwtzbnphvrjdy', 75.21, 'strong'],
    ])) {
        const result = assessPassword(password);
        assert.ok(Math.abs(result.bits - bits) < 0.01, `${password} scores ${result.bits}`);
        assert.equal(result.strength, strength);
        assert.equal(result.blocked, strength === 'weak');
    }
});

test('a hyphenated word typed in a passphrase is scored as one word', () => {
    // Split on its hyphens, 't-shirt' reads as 't' and 'shirt', and 't' is
    // no word: the halves are joined again before the words are counted.
    const words = ['t-shirt', 'abacus', 'drop-down', 'abdomen', 'felt-tip', 'yo-yo'];
    assert.equal(words.length, PASSPHRASE_WORDS);
    assert.equal(assessPassword(words.join('-')).bits, words.length * Math.log2(EFF_WORDLIST.length));
});

test('too few or too many words are scored by their characters, not as a passphrase', () => {
    /** @param {number} count */
    const isByWords = (count) => {
        const { bits } = assessPassword(EFF_WORDLIST.slice(0, count).join('-'));
        return Math.abs(bits - count * Math.log2(7776)) < 0.01;
    };
    assert.deepEqual([
        MIN_PASSPHRASE_WORDS - 1, MIN_PASSPHRASE_WORDS, MAX_PASSPHRASE_WORDS, MAX_PASSPHRASE_WORDS + 1,
    ].map(isByWords), [false, true, true, false]);
});

// The estimate is a sum of logarithms: equal up to floating-point error.
const BITS_TOLERANCE = 0.001;
/** @param {number} actual @param {number} expected @param {string} [message] */
const assertBitsNear = (actual, expected, message) => {
    assert.ok(Math.abs(actual - expected) < BITS_TOLERANCE, message ?? `${actual} bits, not ${expected}`);
};
// The pool of a password of lowercase letters and digits.
const LETTERS_AND_DIGITS = LOWERCASE_POOL_SIZE + DIGIT_POOL_SIZE;
/** @param {number} length */
const digitTail = (length) => '27495'.repeat(length).slice(0, length);

/** @param {string} password @param {number} pool - how many characters it draws from */
const creditPerCharacter = (password, pool) => assessPassword(password).bits / (password.length * Math.log2(pool));

// Distinct letters, none next to another on the keyboard or in the alphabet.
const SCATTERED = 'qmxkwtzbnphvrjdycgfs';

test('one kind of character earns less below the simple-password length', () => {
    const shortest = SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH);
    assertBitsNear(creditPerCharacter(shortest.slice(0, -1), LOWERCASE_POOL_SIZE), SIMPLE_PASSWORD_CREDIT);
    assertBitsNear(creditPerCharacter(shortest, LOWERCASE_POOL_SIZE), 1);
    // Letters and digits still make a simple pool; digits and symbols, a wider one, don't.
    assertBitsNear(creditPerCharacter('q7mx2kw9tz4', SIMPLE_POOL_MAX_SIZE), SIMPLE_PASSWORD_CREDIT);
    assertBitsNear(creditPerCharacter('7#2%9&4*8!3', DIGIT_POOL_SIZE + SYMBOL_POOL_SIZE), 1);
});

test('fewer different characters than the minimum are capped', () => {
    /** @param {number} distinct */
    const usingOnly = (distinct) => SCATTERED.slice(0, distinct) + 'qmxqqmxxmqxmmq'.slice(distinct); // no repeat in it
    assert.equal(new Set(usingOnly(MIN_DISTINCT_CHARACTERS - 1)).size, MIN_DISTINCT_CHARACTERS - 1);
    assert.equal(assessPassword(usingOnly(MIN_DISTINCT_CHARACTERS - 1)).bits, REPETITIVE_MAX_BITS);
    assert.ok(assessPassword(usingOnly(MIN_DISTINCT_CHARACTERS)).bits > REPETITIVE_MAX_BITS);
});

test('a token written twice is already a repetition, capped at 20 bits', () => {
    assert.equal(assessPassword('q#mx%kwq#mx%kw').bits, REPETITIVE_MAX_BITS);
    assert.ok(assessPassword('q#mx%kwq#mx%kt').bits > REPETITIVE_MAX_BITS);
});

test('input is sequential when more than the maximum fraction of its steps are', () => {
    const steps = 15;
    // A run of the alphabet, then a symbol and a letter in turn: no step
    // after the run is sequential, the run's last letter to a symbol included.
    /** @param {number} sequential - how many of its steps are */
    const withSequentialSteps = (sequential) => 'abcdefghijklmnop'.slice(0, sequential + 1)
        + '#q%m&x*t!w(r)k-v'.slice(0, steps - sequential);
    const mostAllowed = Math.floor(MAX_SEQUENTIAL_FRACTION * steps);
    assert.equal(withSequentialSteps(mostAllowed).length, steps + 1);
    assert.ok(assessPassword(withSequentialSteps(mostAllowed)).bits > SEQUENTIAL_MAX_BITS);
    assert.equal(assessPassword(withSequentialSteps(mostAllowed + 1)).bits, SEQUENTIAL_MAX_BITS);
});

test("a keyboard row's first key starts a sequence only with its neighbour", () => {
    // 15 steps, 9 of them sequential without the pair (exactly 0.6), so the
    // pair alone decides.
    /** @param {string} pair */
    const isBlocked = (pair) => assessPassword(`abcdefghijmt${pair}fm`).blocked;
    for (const [firstKey, neighbour, outsideRow] of ['qwz', 'as7', 'zxk', '01k']) {
        assert.equal(isBlocked(firstKey + neighbour), true, `${firstKey}${neighbour} is a step`);
        assert.equal(isBlocked(firstKey + outsideRow), false, `${firstKey}${outsideRow} is not a step`);
    }
});

test('a tail of digits costs bits from its shortest length on, not one shorter', () => {
    /** @param {number} digits */
    const withTail = (digits) => SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH) + digitTail(digits);
    /** @param {number} digits */
    const bitsBeforePenalty = (digits) => (SIMPLE_PASSWORD_LENGTH + digits) * Math.log2(LETTERS_AND_DIGITS);
    const short = MIN_TAIL_DIGITS - 1;
    assertBitsNear(assessPassword(withTail(short)).bits, bitsBeforePenalty(short));
    assertBitsNear(assessPassword(withTail(MIN_TAIL_DIGITS)).bits,
        bitsBeforePenalty(MIN_TAIL_DIGITS) - DIGIT_TAIL_PENALTY_BITS);
});

test('one letter just before the digits is enough to make them a tail', () => {
    const password = `9274051836q${digitTail(MIN_TAIL_DIGITS)}`;
    assertBitsNear(assessPassword(password).bits,
        password.length * Math.log2(LETTERS_AND_DIGITS) - DIGIT_TAIL_PENALTY_BITS);
});

test('a password of digits alone pays no tail penalty: nothing comes before them', () => {
    // A row's digits would read as a sequence, so these skip about.
    const digits = '9274051836';
    assertBitsNear(assessPassword(digits).bits, digits.length * Math.log2(DIGIT_POOL_SIZE) * SIMPLE_PASSWORD_CREDIT);
});

test('one character, and two in a row, are weak but scored', () => {
    for (const password of ['q', 'qm', 'ab', '🔑']) {
        const result = assessPassword(password);
        assert.equal(result.strength, 'weak', password);
        assert.ok(result.bits >= 0, password);
    }
});

test('a letter outside ASCII widens the pool, however few there are', () => {
    // No short-password cap at this length, so the pool alone decides.
    const ascii = SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH);
    const accented = `${ascii.slice(0, -1)}ż`;
    assertBitsNear(assessPassword(ascii).bits, SIMPLE_PASSWORD_LENGTH * Math.log2(LOWERCASE_POOL_SIZE));
    // It counts as a symbol too: anything outside ASCII letters and digits is.
    assertBitsNear(assessPassword(accented).bits,
        SIMPLE_PASSWORD_LENGTH * Math.log2(LOWERCASE_POOL_SIZE + SYMBOL_POOL_SIZE + NON_ASCII_POOL_SIZE));
});

// An emoji is two UTF-16 units and an accent written as a combining mark is
// a second code point, yet each is one character to the person typing it,
// and the estimate counts it once (#553).
// Emoji outside the BMP, no two of them neighbouring code points.
const SCATTERED_EMOJI = [...'🔑🌲🎈🐝🚀🍋🌵🎲🦊🍄🧩🐙🌙🍉🎻'];
const COMBINING_ACUTE = '\u0301';
/** @param {string} letters - from SCATTERED @returns {string} the same, one emoji for each letter */
const asEmoji = (letters) => [...letters].map((letter) => SCATTERED_EMOJI[SCATTERED.indexOf(letter)]).join('');
/** @param {string} plain @returns {string} the same, every character with a combining accent */
const accented = (plain) => [...plain].map((character) => character + COMBINING_ACUTE).join('');
// Emoji and combining marks are symbols outside ASCII.
const EMOJI_POOL = SYMBOL_POOL_SIZE + NON_ASCII_POOL_SIZE;
const ACCENTED_LETTER_POOL = LOWERCASE_POOL_SIZE + EMOJI_POOL;

test('emoji and accented letters count one character each toward the strength limits', () => {
    for (const [name, pool, ofLength] of /** @type {const} */ ([
        ['emoji', EMOJI_POOL, (/** @type {number} */ length) => asEmoji(SCATTERED.slice(0, length))],
        // An emoji, a zero-width joiner and another emoji draw as one.
        ['emoji joined by ZWJ', EMOJI_POOL, (/** @type {number} */ length) => SCATTERED_EMOJI.slice(0, length)
            .map((emoji) => `${emoji}\u200D🔥`).join('')],
        ['accented letters', ACCENTED_LETTER_POOL,
            (/** @type {number} */ length) => accented(SCATTERED.slice(0, length))],
    ])) {
        const fewestFair = Math.ceil(MIN_ENTROPY_BITS / Math.log2(pool));
        const fewestStrong = Math.ceil(STRONG_ENTROPY_BITS / Math.log2(pool));
        for (const [length, strength] of /** @type {const} */ ([
            [fewestFair - 1, 'weak'], [fewestFair, 'fair'], [fewestStrong - 1, 'fair'], [fewestStrong, 'strong'],
        ])) {
            const result = assessPassword(ofLength(length));
            assertBitsNear(result.bits, length * Math.log2(pool), `${length} ${name}`);
            assert.equal(result.strength, strength, `${length} ${name}`);
        }
    }
});

test('six emoji in a row of code points are weak, not strong', () => {
    const run = String.fromCodePoint(...[0, 1, 2, 3, 4, 5].map((step) => 0x1F600 + step));
    assert.equal(assessPassword(run).strength, 'weak');
});

test('an emoji or an accented letter is one distinct character, not two', () => {
    /** @param {number} distinct */
    const usingOnly = (distinct) => SCATTERED.slice(0, distinct) + 'qmxqqmxxmqxmmq'.slice(distinct);
    for (const [name, written] of /** @type {const} */ ([['emoji', asEmoji], ['accented letters', accented]])) {
        assert.equal(assessPassword(written(usingOnly(MIN_DISTINCT_CHARACTERS - 1))).bits, REPETITIVE_MAX_BITS, name);
        assert.ok(assessPassword(written(usingOnly(MIN_DISTINCT_CHARACTERS))).bits > REPETITIVE_MAX_BITS, name);
    }
});

test('accents stacked on a letter make no different character of it', () => {
    /** @param {number} distinct */
    const usingOnly = (distinct) => SCATTERED.slice(0, distinct) + 'qmxqqmxxmqxmmq'.slice(distinct);
    // Each letter carries one more accent than the one before, so no two are the same cluster.
    /** @param {string} plain */
    const stacked = (plain) => [...plain].map((letter, i) => letter + COMBINING_ACUTE.repeat(i)).join('');
    assert.equal(assessPassword(stacked(usingOnly(MIN_DISTINCT_CHARACTERS - 1))).bits, REPETITIVE_MAX_BITS);
    assert.ok(assessPassword(stacked(usingOnly(MIN_DISTINCT_CHARACTERS))).bits > REPETITIVE_MAX_BITS);
});

test('emoji and accented letters walk a sequence by their code points', () => {
    const steps = 15;
    const mostAllowed = Math.floor(MAX_SEQUENTIAL_FRACTION * steps);
    /** @param {number} sequential - how many of its steps are */
    const emojiWithSequentialSteps = (sequential) => String.fromCodePoint(
        ...Array.from({ length: sequential + 1 }, (_, step) => 0x1F600 + step),
    ) + SCATTERED_EMOJI.slice(0, steps - sequential).join('');
    /** @param {number} sequential - how many of its steps are */
    const accentedWithSequentialSteps = (sequential) => accented('abcdefghijklmnop'.slice(0, sequential + 1)
        + '#q%m&x*t!w(r)k-v'.slice(0, steps - sequential));
    for (const [name, withSequentialSteps] of /** @type {const} */ ([
        ['emoji', emojiWithSequentialSteps], ['accented letters', accentedWithSequentialSteps],
    ])) {
        assert.ok(assessPassword(withSequentialSteps(mostAllowed)).bits > SEQUENTIAL_MAX_BITS, name);
        assert.equal(assessPassword(withSequentialSteps(mostAllowed + 1)).bits, SEQUENTIAL_MAX_BITS, name);
    }
});

test('a draw past the last whole run of the wordlist is thrown away', (t) => {
    const limit = 2 ** 32 - (2 ** 32 % 7776);
    const draws = [limit, limit - 1];
    t.mock.method(globalThis.crypto, 'getRandomValues', (/** @type {Uint32Array} */ buffer) => {
        buffer[0] = /** @type {number} */ (draws.shift());
        return buffer;
    });

    assert.equal(generatePassphrase(1), EFF_WORDLIST[7775]);
    assert.deepEqual(draws, []);
});

test('empty password is not blocked but reports empty', () => {
    const result = assessPassword('');
    assert.equal(result.strength, 'empty');
    assert.equal(result.blocked, false);
});

test('the assessment is data for the page to put into words', () => {
    assert.deepEqual(Object.keys(assessPassword('q8Zt!w')).sort(), ['bits', 'blocked', 'strength']);
    assert.equal(assessPassword('q8Zt!w').strength, 'weak');
    assert.equal(assessPassword('correct horse').strength, 'fair');
});
