// The inputs every part of Buzzdrop judges alike (tests/parity/cases.json,
// #579), and what the browser must make of each. The same list runs against
// the server and `buzz` in tests/integration/test_parity.py.
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * `outcome` is 'accepted' or the code the server refuses with; `except`
 * holds the clients that differ on purpose, for the reason in `note`.
 * @typedef {object} ParityCase
 * @property {string} outcome
 * @property {{ browser?: string, cli?: string }} [except]
 * @property {string} note
 */

/** @typedef {ParityCase & { name: string, extension: string }} NameCase */
/** @typedef {ParityCase & { raw: string }} ExpiryCase */

/**
 * A memo or a label: `text`, or `fill` repeated the limit and `past_limit`
 * times between `before` and `after`.
 * @typedef {ParityCase & { text?: string, before?: string, fill?: string, past_limit?: number, after?: string }} TextCase
 */

/**
 * @typedef {object} ParityCases
 * @property {string[]} allowed_extensions
 * @property {NameCase[]} names
 * @property {TextCase[]} texts
 * @property {TextCase[]} memos
 * @property {TextCase[]} labels
 * @property {string} now
 * @property {ExpiryCase[]} expiries
 */

// Paths, not URLs: under the happy-dom environment the global URL is happy-dom's.
const CASES_FILE = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'parity', 'cases.json');

/** @type {ParityCases} */
export const PARITY = JSON.parse(readFileSync(CASES_FILE, 'utf8'));

/**
 * The cases a memo and a label share, then those of one alone.
 * @param {TextCase[]} own
 * @param {string} tooLong - the code one over its limit is refused with
 * @returns {TextCase[]}
 */
function textCases(own, tooLong) {
    const outcomeOf = (/** @type {string} */ shared) => (shared === 'too_long' ? tooLong : shared);
    const shared = PARITY.texts.map((textCase) => ({
        ...textCase,
        outcome: outcomeOf(textCase.outcome),
        ...(textCase.except?.browser && { except: { browser: outcomeOf(textCase.except.browser) } }),
    }));
    return [...shared, ...own];
}

export const MEMOS = textCases(PARITY.memos, 'invalid_memo');
export const LABELS = textCases(PARITY.labels, 'invalid_label');

export const ACCEPTED = 'accepted';
/** The browser can't be given this input: its field doesn't hold it. */
const IMPOSSIBLE = 'impossible';

/** @param {ParityCase} parityCase */
export const browserOutcome = ({ outcome, except }) => except?.browser ?? outcome;

/**
 * The cases a browser can be given.
 * @template {ParityCase} Case
 * @param {Case[]} cases
 * @returns {Case[]}
 */
export const browserCases = (cases) => cases.filter((parityCase) => browserOutcome(parityCase) !== IMPOSSIBLE);

/**
 * @param {TextCase} textCase
 * @param {number} limit - the most characters the field takes
 * @returns {string}
 */
export function textOf({ text, before = '', fill = '', past_limit: pastLimit = 0, after = '' }, limit) {
    return text ?? before + fill.repeat(limit + pastLimit) + after;
}
