// Password/passphrase generation and strength assessment for the composer.
//
// There is deliberately no server-side check: encryption happens in the
// client, so the server never sees the password and cannot enforce a
// policy. Each client refuses a weak key itself before upload: this
// estimate in the browser, and its copy in the `buzz` CLI (assess_password
// in cli/buzz), held to the same verdicts by tests/parity/cases.json (#546).
// A change here changes the CLI's copy in the same PR.
//
// zxcvbn is not in the dependency tree, so strength is estimated with a
// transparent heuristic instead:
//   * blocklist of the most common passwords (leet-normalized) → 0 credit
//   * passphrases made of EFF-list words get exact dice math:
//         words * log2(7776)
//   * everything else gets length * log2(character pool), capped hard for
//     repetitive or sequential input ("abcabcabc", "qwerty", "aaaa...").
// It underestimates, never overestimates — the order matters for a gate.

import { EFF_WORDLIST } from './eff-wordlist.js';

const WORD_SET = new Set(EFF_WORDLIST);
const BITS_PER_WORD = Math.log2(EFF_WORDLIST.length); // ~12.92

export const PASSPHRASE_WORDS = 6;
// How many EFF words are scored as a passphrase; fewer or more are scored by
// their characters.
export const MIN_PASSPHRASE_WORDS = 4;
export const MAX_PASSPHRASE_WORDS = 12;

// Below this the upload is refused. 45 bits is roughly "8 mixed random
// characters" — anything worse is brute-forceable against PBKDF2-600k.
export const MIN_ENTROPY_BITS = 45;
// At/above this the meter reports "strong" (a 6-word EFF phrase is ~77.5).
export const STRONG_ENTROPY_BITS = 75;

// What a password with a known weakness is worth. All three are below
// MIN_ENTROPY_BITS, so any of them blocks it.
export const COMMON_PASSWORD_BITS = 10;
export const REPETITIVE_MAX_BITS = 20;
export const SEQUENTIAL_MAX_BITS = 30;

// Fewer different characters than this count as repetitive.
export const MIN_DISTINCT_CHARACTERS = 4;
// A larger share of sequential steps than this makes a password sequential.
export const MAX_SEQUENTIAL_FRACTION = 0.6;

// "word + year": this many digits at the end, or more, cost the penalty.
export const MIN_TAIL_DIGITS = 2;
const DIGIT_TAIL = new RegExp(`\\d{${MIN_TAIL_DIGITS},}$`);
export const DIGIT_TAIL_PENALTY_BITS = 8;

// The characters an attacker tries for each kind a password uses.
export const LOWERCASE_POOL_SIZE = 26;
export const UPPERCASE_POOL_SIZE = 26;
export const DIGIT_POOL_SIZE = 10;
// ASCII punctuation and symbols.
export const SYMBOL_POOL_SIZE = 33;
// A rough allowance for letters outside ASCII.
export const NON_ASCII_POOL_SIZE = 100;

// A password both shorter than this and drawn from a pool no larger than
// letters of one case plus digits keeps only part of its bits.
export const SIMPLE_PASSWORD_LENGTH = 12;
export const SIMPLE_POOL_MAX_SIZE = LOWERCASE_POOL_SIZE + DIGIT_POOL_SIZE;
export const SIMPLE_PASSWORD_CREDIT = 0.8;

// The usual suspects, plus a few topical ones. Compared against the
// lowercase, leet-normalized password and its digit/punct-stripped core.
const COMMON_PASSWORDS = new Set([
    'password', 'passw0rd', 'p4ssword', 'p4ssw0rd', 'passwd', 'pw',
    '123456', '1234567', '12345678', '123456789', '1234567890', '12345',
    '111111', '000000', '123123', '654321', '987654321', '112233',
    'qwerty', 'qwertyuiop', 'qwerty123', 'asdfgh', 'zxcvbn', '1q2w3e',
    '1qaz2wsx', 'qazwsx', 'q1w2e3r4', 'letmein', 'iloveyou', 'welcome',
    'admin', 'administrator', 'login', 'master', 'monkey', 'dragon',
    'football', 'baseball', 'soccer', 'hockey', 'basketball', 'superman',
    'batman', 'starwars', 'shadow', 'sunshine', 'princess', 'michael',
    'ninja', 'mustang', 'charlie', 'jordan', 'hunter', 'buster',
    'trustno1', 'whatever', 'freedom', 'secret', 'pass', 'test',
    'abc123', 'abcd1234', 'aaaaaa', 'lovely', 'donald', 'solo',
    'buzzdrop', 'buzz', 'onedrive', 'dropbox',
]);

/**
 * Map the classic substitutions back to letters so "P4ssw0rd!" still
 * hits the blocklist instead of slipping through on a technicality.
 * @type {Record<string, string>}
 */
const LEET_MAP = {
    '0': 'o', '1': 'l', '3': 'e', '4': 'a', '5': 's', '7': 't',
    '8': 'b', '@': 'a', '$': 's', '!': 'i', '€': 'e', '£': 'l',
};

const KEYBOARD_ROWS = ['qwertyuiop', 'asdfghjkl', 'zxcvbnm', '0123456789'];

const GRAPHEME_SEGMENTER = new Intl.Segmenter(undefined, { granularity: 'grapheme' });
// Accents and other marks that only modify a letter. A vowel sign is a mark
// too, but it makes another letter (क, कि, की), so it stays.
const ACCENT_MARKS = /(?=\p{Diacritic})\p{M}/gu;

/**
 * The characters of a password as the person typing it sees them (#553).
 * An emoji (two UTF-16 units), a flag, an emoji with a skin tone or a letter
 * with a combining accent is one character, so it counts once toward the
 * length, the different characters and the sequences.
 *
 * The password must already be in NFC, so an accent counts the same whether
 * the keyboard typed it precomposed (`é`) or as a mark (`e` + U+0301). Marks
 * left over after NFC, where a letter has no precomposed form with them, are
 * dropped: stacking accents on a letter doesn't make it a different
 * character. Only accents are: a vowel sign makes a syllable of its own. A
 * cluster that is only accents keeps them.
 * @param {string} normalized - the password in NFC
 * @returns {string[]}
 */
function charactersOf(normalized) {
    return Array.from(GRAPHEME_SEGMENTER.segment(normalized),
        ({ segment }) => segment.replace(ACCENT_MARKS, '') || segment);
}

/**
 * @param {string} password
 * @returns {string}
 */
function normalizeLeet(password) {
    return password
        .toLowerCase()
        .split('')
        .map((ch) => LEET_MAP[ch] || ch)
        .join('');
}

/**
 * @param {string} password
 * @returns {number}
 */
function characterPoolSize(password) {
    let pool = 0;
    if (/[a-z]/.test(password)) pool += LOWERCASE_POOL_SIZE;
    if (/[A-Z]/.test(password)) pool += UPPERCASE_POOL_SIZE;
    if (/[0-9]/.test(password)) pool += DIGIT_POOL_SIZE;
    if (/[^a-zA-Z0-9\s]/.test(password)) pool += SYMBOL_POOL_SIZE;
    if (/[^\x00-\x7F]/.test(password)) pool += NON_ASCII_POOL_SIZE;
    return pool || 1;
}

/**
 * True if the password is one short token repeated to fill space —
 * "abcabcabc", "xyxyxyxy", "!!!!". Work factor is the seed, not the length.
 * @param {string[]} characters - from charactersOf, so an accent left on one
 *   copy of the token doesn't make it another token
 * @returns {boolean}
 */
function isRepetition(characters) {
    for (let period = 1; period <= Math.floor(characters.length / 2); period++) {
        if (characters.length % period !== 0) continue;
        if (characters.every((character, i) => character === characters[i % period])) {
            return true;
        }
    }
    return false;
}

/**
 * Fraction of adjacent character pairs that walk a keyboard row or the
 * alphabet/digits by ±1. "qwerty", "abcd", "13579" score high, and so do
 * "😀😁😂" and "a̲b̲c̲". A character steps by its first code point, so a
 * flag, a skin tone or a ZWJ family steps by its first part: a row of them
 * may read as a sequence, which only makes the estimate stricter.
 * @param {string[]} characters - from charactersOf
 * @returns {number}
 */
function sequentialFraction(characters) {
    if (characters.length < 2) return 0;
    const lower = characters.map((character) => character.toLowerCase());
    let sequential = 0;
    for (let i = 1; i < lower.length; i++) {
        const a = lower[i - 1];
        const b = lower[i];
        if (Math.abs(/** @type {number} */ (a.codePointAt(0)) - /** @type {number} */ (b.codePointAt(0))) === 1) {
            sequential++;
            continue;
        }
        for (const row of KEYBOARD_ROWS) {
            const ai = row.indexOf(a);
            const bi = row.indexOf(b);
            if (ai !== -1 && bi !== -1 && Math.abs(ai - bi) === 1) {
                sequential++;
                break;
            }
        }
    }
    return sequential / (lower.length - 1);
}

/**
 * @param {string} password
 * @returns {number}
 */
function isEffPassphrase(password) {
    const raw = password
        .toLowerCase()
        .split(/[\s\-_.+~|,;:]+/)
        .filter(Boolean);
    // Four EFF words contain a hyphen themselves ('yo-yo', 't-shirt',
    // 'drop-down', 'felt-tip'), so re-merge adjacent fragments when the
    // joined form is a real word before scoring.
    const tokens = [];
    for (let i = 0; i < raw.length; i++) {
        if (i + 1 < raw.length && WORD_SET.has(`${raw[i]}-${raw[i + 1]}`)) {
            tokens.push(`${raw[i]}-${raw[i + 1]}`);
            i++;
        } else {
            tokens.push(raw[i]);
        }
    }
    if (tokens.length < MIN_PASSPHRASE_WORDS || tokens.length > MAX_PASSPHRASE_WORDS) return 0;
    if (!tokens.every((t) => WORD_SET.has(t))) return 0;
    return tokens.length;
}

/**
 * How strong a password is: `common` for one on the blocklist, whatever its
 * length; `weak` below MIN_ENTROPY_BITS; `fair`; `strong` from
 * STRONG_ENTROPY_BITS. The page puts it into words (features/password-gate).
 * @typedef {'empty' | 'common' | 'weak' | 'fair' | 'strong'} Strength
 */

/**
 * @typedef {object} Assessment
 * @property {Strength} strength
 * @property {number} bits - the estimated entropy
 * @property {boolean} blocked - the upload must refuse it (common or weak)
 */

/**
 * Estimate password strength.
 * @param {string} typed - the password as typed
 * @returns {Assessment}
 */
export function assessPassword(typed) {
    if (!typed) {
        return { strength: 'empty', bits: 0, blocked: false };
    }
    // One form for every check, so the same password scores the same however
    // the keyboard encoded its accents (#553).
    const password = typed.normalize('NFC');
    const characters = charactersOf(password);
    // The password as the estimate reads it, its accents that make no
    // different character dropped, so they hide no pattern either.
    const read = characters.join('');

    // Blocklist: leet-normalized, and the same with trailing digits/punct
    // stripped BEFORE normalization ("!" would otherwise become "i"), so
    // "password1!" and "P4ssw0rd!" are still just "password".
    const lowered = read.toLowerCase();
    const stripped = lowered.replace(/[\d\W_]+$/g, '');
    const candidates = [normalizeLeet(lowered), normalizeLeet(stripped)];
    if (candidates.some((c) => COMMON_PASSWORDS.has(c))) {
        return { strength: 'common', bits: COMMON_PASSWORD_BITS, blocked: true };
    }

    // Exact dice math when every token is an EFF word — this is the case
    // the Generate button produces.
    const wordCount = isEffPassphrase(password);
    if (wordCount > 0) {
        return rated(wordCount * BITS_PER_WORD);
    }

    const pool = characterPoolSize(password);
    let bits = characters.length * Math.log2(pool);

    // Structural penalties: patterns make the effective pool tiny no
    // matter how long the string is.
    if (isRepetition(characters) || new Set(characters).size < MIN_DISTINCT_CHARACTERS) {
        bits = Math.min(bits, REPETITIVE_MAX_BITS);
    }
    if (sequentialFraction(characters) > MAX_SEQUENTIAL_FRACTION) {
        // "abcd...z" and friends: entropy is really just (start, length).
        bits = Math.min(bits, SEQUENTIAL_MAX_BITS);
    }
    // "word + year" tail adds far less than the raw math suggests.
    if (DIGIT_TAIL.test(read) && /[a-zA-Z]/.test(read.slice(0, -MIN_TAIL_DIGITS))) {
        bits -= DIGIT_TAIL_PENALTY_BITS;
    }
    // Composition rules buy little; a single-class password is cheap.
    if (characters.length < SIMPLE_PASSWORD_LENGTH && pool <= SIMPLE_POOL_MAX_SIZE) {
        bits = Math.min(bits, characters.length * Math.log2(pool) * SIMPLE_PASSWORD_CREDIT);
    }
    return rated(Math.max(0, bits));
}

/**
 * @param {number} bits
 * @returns {Assessment}
 */
function rated(bits) {
    if (bits < MIN_ENTROPY_BITS) return { strength: 'weak', bits, blocked: true };
    if (bits < STRONG_ENTROPY_BITS) return { strength: 'fair', bits, blocked: false };
    return { strength: 'strong', bits, blocked: false };
}

/**
 * Return a `wordCount`-word passphrase from the EFF large wordlist using
 * crypto.getRandomValues. Rejection sampling keeps the index uniform —
 * a plain `% 7776` would slightly favour the first words.
 * @param {number} [wordCount]
 * @returns {string}
 */
export function generatePassphrase(wordCount = PASSPHRASE_WORDS) {
    const limit = Math.floor(0x100000000 / EFF_WORDLIST.length) * EFF_WORDLIST.length;
    const buffer = new Uint32Array(1);
    const words = [];
    while (words.length < wordCount) {
        globalThis.crypto.getRandomValues(buffer);
        if (buffer[0] < limit) {
            words.push(EFF_WORDLIST[buffer[0] % EFF_WORDLIST.length]);
        }
    }
    return words.join('-');
}
