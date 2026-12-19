import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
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
/** @param {number} distinct @returns {string} 14 letters, only `distinct` of them different, no token repeated */
const usingOnly = (distinct) => SCATTERED.slice(0, distinct) + 'qmxqqmxxmqxmmq'.slice(distinct);
// How many steps (pairs of neighbouring characters) the sequence inputs have.
const SEQUENCE_STEPS = 15;
const MOST_SEQUENTIAL_STEPS = Math.floor(MAX_SEQUENTIAL_FRACTION * SEQUENCE_STEPS);
/**
 * A run of the alphabet, then a symbol and a letter in turn: no step after
 * the run is sequential, the run's last letter to a symbol included.
 * @param {number} sequential - how many of its steps are
 * @returns {string}
 */
const withSequentialSteps = (sequential) => 'abcdefghijklmnop'.slice(0, sequential + 1)
    + '#q%m&x*t!w(r)k-v'.slice(0, SEQUENCE_STEPS - sequential);

test('one kind of character earns less below the simple-password length', () => {
    const shortest = SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH);
    assertBitsNear(creditPerCharacter(shortest.slice(0, -1), LOWERCASE_POOL_SIZE), SIMPLE_PASSWORD_CREDIT);
    assertBitsNear(creditPerCharacter(shortest, LOWERCASE_POOL_SIZE), 1);
    // Letters and digits still make a simple pool; digits and symbols, a wider one, don't.
    assertBitsNear(creditPerCharacter('q7mx2kw9tz4', SIMPLE_POOL_MAX_SIZE), SIMPLE_PASSWORD_CREDIT);
    assertBitsNear(creditPerCharacter('7#2%9&4*8!3', DIGIT_POOL_SIZE + SYMBOL_POOL_SIZE), 1);
});

test('fewer different characters than the minimum are capped', () => {
    assert.equal(new Set(usingOnly(MIN_DISTINCT_CHARACTERS - 1)).size, MIN_DISTINCT_CHARACTERS - 1);
    assert.equal(assessPassword(usingOnly(MIN_DISTINCT_CHARACTERS - 1)).bits, REPETITIVE_MAX_BITS);
    assert.ok(assessPassword(usingOnly(MIN_DISTINCT_CHARACTERS)).bits > REPETITIVE_MAX_BITS);
});

test('a token written twice is already a repetition, capped at 20 bits', () => {
    assert.equal(assessPassword('q#mx%kwq#mx%kw').bits, REPETITIVE_MAX_BITS);
    assert.ok(assessPassword('q#mx%kwq#mx%kt').bits > REPETITIVE_MAX_BITS);
});

test('input is sequential when more than the maximum fraction of its steps are', () => {
    assert.equal(withSequentialSteps(MOST_SEQUENTIAL_STEPS).length, SEQUENCE_STEPS + 1);
    assert.ok(assessPassword(withSequentialSteps(MOST_SEQUENTIAL_STEPS)).bits > SEQUENTIAL_MAX_BITS);
    assert.equal(assessPassword(withSequentialSteps(MOST_SEQUENTIAL_STEPS + 1)).bits, SEQUENTIAL_MAX_BITS);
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
const GRAPHEME_SEGMENTER = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
/** @param {string} text @returns {string[]} what the person typing it sees as its characters */
const graphemes = (text) => Array.from(GRAPHEME_SEGMENTER.segment(text), ({ segment }) => segment);
// Emoji outside the BMP, no two of them neighbouring code points.
const SCATTERED_EMOJI = [...'🔑🌲🎈🐝🚀🍋🌵🎲🦊🍄🧩🐙🌙🍉🎻'];
// U+1F600, the first of a run of smileys at consecutive code points.
const FIRST_SMILEY = 0x1F600;
const COMBINING_ACUTE = '\u0301';
// No letter has a precomposed form with it, so it stays a mark after NFC.
const COMBINING_LOW_LINE = '\u0332';
// Two regional indicators make a flag; every flag here starts with 🇦.
const REGIONAL_INDICATOR_A = 0x1F1E6;
// Five skin tones on each of three hands, none of them neighbouring code points.
const SKIN_TONES = ['\u{1F3FB}', '\u{1F3FC}', '\u{1F3FD}', '\u{1F3FE}', '\u{1F3FF}'];
const HANDS = ['👍', '👋', '✋'];

/** @param {string} letters - from SCATTERED @returns {string} the same, one emoji for each letter */
const asEmoji = (letters) => [...letters].map((letter) => SCATTERED_EMOJI[SCATTERED.indexOf(letter)]).join('');
/** @param {string} letters - from SCATTERED @returns {string} the same, one flag 🇦x for each letter */
const asFlags = (letters) => [...letters].map((letter) => String.fromCodePoint(REGIONAL_INDICATOR_A,
    REGIONAL_INDICATOR_A + SCATTERED.indexOf(letter))).join('');
/** @param {string} letters - from SCATTERED @returns {string} the same, one hand in a skin tone for each letter */
const asSkinTones = (letters) => [...letters].map((letter) => {
    const index = SCATTERED.indexOf(letter);
    return HANDS[Math.floor(index / SKIN_TONES.length)] + SKIN_TONES[index % SKIN_TONES.length];
}).join('');
// A consonant takes a vowel sign to make a syllable, which is a letter of its
// own: these are marks, but not accents. One sign for each letter of SCATTERED_EMOJI.
const DEVANAGARI_KA = 'क';
const DEVANAGARI_VOWEL_SIGNS = [...'ािीुूृॄॅॆेैॉॊोौ'];
/** @param {string} letters - from SCATTERED @returns {string} the same, one syllable of क for each letter */
const asSyllables = (letters) => [...letters].map((letter) => DEVANAGARI_KA
    + DEVANAGARI_VOWEL_SIGNS[SCATTERED.indexOf(letter)]).join('');
/** @param {string} plain @param {string} mark @returns {string} the same, every character with the mark */
const marked = (plain, mark) => [...plain].map((character) => character + mark).join('');
/** @param {string} plain @returns {string} every character with a combining acute */
const accented = (plain) => marked(plain, COMBINING_ACUTE);
/** @param {string} plain @returns {string} the same accents, precomposed wherever a letter has a form with one */
const precomposed = (plain) => accented(plain).normalize('NFC');
// Emoji and combining marks are symbols outside ASCII.
const EMOJI_POOL = SYMBOL_POOL_SIZE + NON_ASCII_POOL_SIZE;
const ACCENTED_LETTER_POOL = LOWERCASE_POOL_SIZE + EMOJI_POOL;

// Each turns letters of SCATTERED into as many characters, written another way.
const WRITINGS = /** @type {const} */ ([
    ['emoji', asEmoji],
    ['flags that all start with 🇦', asFlags],
    ['hands in skin tones', asSkinTones],
    ['accents as combining marks', accented],
    ['precomposed accents', precomposed],
    ['syllables of one consonant', asSyllables],
]);

test('each way of writing the test input keeps one character for each letter', () => {
    for (const [name, written] of WRITINGS) {
        assert.equal(graphemes(written(SCATTERED.slice(0, SCATTERED_EMOJI.length))).length,
            SCATTERED_EMOJI.length, name);
        for (const distinct of [MIN_DISTINCT_CHARACTERS - 1, MIN_DISTINCT_CHARACTERS]) {
            assert.equal(new Set(graphemes(written(usingOnly(distinct)))).size, distinct, `${distinct} ${name}`);
        }
    }
});

test('emoji and accented letters count one character each toward the strength limits', () => {
    for (const [name, pool, ofLength] of /** @type {const} */ ([
        ['emoji', EMOJI_POOL, (/** @type {number} */ length) => asEmoji(SCATTERED.slice(0, length))],
        ['flags', EMOJI_POOL, (/** @type {number} */ length) => asFlags(SCATTERED.slice(0, length))],
        ['hands in skin tones', EMOJI_POOL, (/** @type {number} */ length) => asSkinTones(SCATTERED.slice(0, length))],
        // An emoji, a zero-width joiner and another emoji draw as one.
        ['emoji joined by ZWJ', EMOJI_POOL, (/** @type {number} */ length) => SCATTERED_EMOJI.slice(0, length)
            .map((emoji) => `${emoji}\u200D🔥`).join('')],
        // Every length starts with q, which has no precomposed accented form,
        // so both writings keep a lowercase letter in the pool.
        ['accents as combining marks', ACCENTED_LETTER_POOL,
            (/** @type {number} */ length) => accented(SCATTERED.slice(0, length))],
        ['precomposed accents', ACCENTED_LETTER_POOL,
            (/** @type {number} */ length) => precomposed(SCATTERED.slice(0, length))],
    ])) {
        const fewestFair = Math.ceil(MIN_ENTROPY_BITS / Math.log2(pool));
        const fewestStrong = Math.ceil(STRONG_ENTROPY_BITS / Math.log2(pool));
        for (const [length, strength] of /** @type {const} */ ([
            [fewestFair - 1, 'weak'], [fewestFair, 'fair'], [fewestStrong - 1, 'fair'], [fewestStrong, 'strong'],
        ])) {
            const password = ofLength(length);
            assert.equal(graphemes(password).length, length, `${length} ${name}`);
            const result = assessPassword(password);
            assertBitsNear(result.bits, length * Math.log2(pool), `${length} ${name}`);
            assert.equal(result.strength, strength, `${length} ${name}`);
        }
    }
});

test('six emoji in a row of code points are weak, not strong', () => {
    const run = String.fromCodePoint(...[0, 1, 2, 3, 4, 5].map((step) => FIRST_SMILEY + step));
    assert.equal(assessPassword(run).strength, 'weak');
});

test('an emoji, a flag, an accented letter or a syllable is one distinct character, not two or none', () => {
    for (const [name, written] of WRITINGS) {
        assert.equal(assessPassword(written(usingOnly(MIN_DISTINCT_CHARACTERS - 1))).bits, REPETITIVE_MAX_BITS, name);
        assert.ok(assessPassword(written(usingOnly(MIN_DISTINCT_CHARACTERS))).bits > REPETITIVE_MAX_BITS, name);
    }
});

test('accents stacked on a letter make no different character of it', () => {
    // Each letter carries one more accent than the one before, so no two are the same cluster.
    /** @param {string} plain */
    const stacked = (plain) => [...plain].map((letter, i) => letter + COMBINING_ACUTE.repeat(i)).join('');
    for (const [name, written] of /** @type {const} */ ([
        ['as typed', stacked], ['precomposed', (/** @type {string} */ plain) => stacked(plain).normalize('NFC')],
    ])) {
        assert.equal(assessPassword(written(usingOnly(MIN_DISTINCT_CHARACTERS - 1))).bits, REPETITIVE_MAX_BITS, name);
        assert.ok(assessPassword(written(usingOnly(MIN_DISTINCT_CHARACTERS))).bits > REPETITIVE_MAX_BITS, name);
    }
});

// Every check reads the characters the estimate counts, so an accent that
// makes no different character hides no pattern either.
test('an accent left on a letter hides no repetition', () => {
    assert.equal(assessPassword(`q#mx%kw${marked('q', COMBINING_LOW_LINE)}#mx%kw`).bits, REPETITIVE_MAX_BITS);
    assert.ok(assessPassword(`q#mx%kw${marked('q', COMBINING_LOW_LINE)}#mx%kt`).bits > REPETITIVE_MAX_BITS);
});

test('accents on the digits at the end hide no tail', () => {
    const pool = LETTERS_AND_DIGITS + EMOJI_POOL;
    /** @param {number} digits */
    const withTail = (digits) => SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH) + marked(digitTail(digits), COMBINING_LOW_LINE);
    /** @param {number} digits */
    const bitsBeforePenalty = (digits) => (SIMPLE_PASSWORD_LENGTH + digits) * Math.log2(pool);
    const short = MIN_TAIL_DIGITS - 1;
    assertBitsNear(assessPassword(withTail(short)).bits, bitsBeforePenalty(short));
    assertBitsNear(assessPassword(withTail(MIN_TAIL_DIGITS)).bits,
        bitsBeforePenalty(MIN_TAIL_DIGITS) - DIGIT_TAIL_PENALTY_BITS);
});

test('an accent left on a letter hides no common password', () => {
    for (const password of [`${marked('p', COMBINING_LOW_LINE)}assword`, marked('qwerty123', COMBINING_LOW_LINE)]) {
        assert.equal(assessPassword(password).strength, 'common', password);
    }
});

test('an accent scores the same typed precomposed or as a combining mark', () => {
    for (const password of ['éèêëēėęàáâäãåā', 'élève-Ünïcode-ŻÓŁW', 'q́ḿx́ḱẃt́ź', 'Çà-ñ-ő-ẅ-ǘ-ḉ']) {
        assert.deepEqual(assessPassword(password.normalize('NFD')), assessPassword(password.normalize('NFC')), password);
    }
});

test('emoji and accented letters walk a sequence by their code points', () => {
    /** @param {number} sequential - how many of its steps are */
    const emojiWithSequentialSteps = (sequential) => String.fromCodePoint(
        ...Array.from({ length: sequential + 1 }, (_, step) => FIRST_SMILEY + step),
    ) + SCATTERED_EMOJI.slice(0, SEQUENCE_STEPS - sequential).join('');
    for (const [name, written] of /** @type {const} */ ([
        ['emoji', emojiWithSequentialSteps],
        // A mark that stays a mark after NFC leaves the letter it sits on in the sequence.
        ['underlined letters', (/** @type {number} */ sequential) => marked(withSequentialSteps(sequential),
            COMBINING_LOW_LINE)],
    ])) {
        assert.equal(graphemes(written(MOST_SEQUENTIAL_STEPS)).length, SEQUENCE_STEPS + 1, name);
        assert.ok(assessPassword(written(MOST_SEQUENTIAL_STEPS)).bits > SEQUENTIAL_MAX_BITS, name);
        assert.equal(assessPassword(written(MOST_SEQUENTIAL_STEPS + 1)).bits, SEQUENTIAL_MAX_BITS, name);
    }
});

test('half an emoji, cut off, is one character', () => {
    const highSurrogate = '\uD83D';
    for (const password of [highSurrogate + SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH - 1),
        SCATTERED.slice(0, SIMPLE_PASSWORD_LENGTH - 1) + highSurrogate]) {
        assertBitsNear(assessPassword(password).bits, SIMPLE_PASSWORD_LENGTH * Math.log2(ACCENTED_LETTER_POOL));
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

// The same list is held against the CLI's assess_password
// (tests/unit/test_cli_password_strength.py): both clients refuse alike (#546).
const PARITY_CASES = JSON.parse(readFileSync(new URL('../parity/cases.json', import.meta.url), 'utf8'));
// The list writes bits to two decimals.
const PARITY_BITS_TOLERANCE = 0.005;

test('every password in the shared parity list gets its verdict, as the CLI gives it', () => {
    for (const { password, strength, bits, note } of PARITY_CASES.passwords) {
        const result = assessPassword(password);
        assert.equal(result.strength, strength, note);
        assert.ok(Math.abs(result.bits - bits) <= PARITY_BITS_TOLERANCE, `${note}: ${result.bits} bits, not ${bits}`);
    }
});
