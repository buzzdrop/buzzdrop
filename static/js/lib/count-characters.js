import { requiredData } from './required.js';

/**
 * How many characters a text has, counted as the server counts them for a
 * limit (Python's `len`): in code points. '🔑' is 1, though '🔑'.length is 2;
 * an emoji joined from several, like 👨‍💻, counts each part and each joiner.
 *
 * For a limit on what is stored. How strong a password is goes by the
 * characters a person sees instead (`passphrase.js`).
 * @param {string} text
 * @returns {number}
 */
export function countCharacters(text) {
    return [...text].length;
}

/**
 * Whether `text` is longer than the server takes for `field`, whose limit the
 * template renders as `data-max-characters`. Not `maxlength`: that counts
 * UTF-16 units, so it stops at half as many emoji.
 * @param {HTMLElement} field
 * @param {string} text - the field's value as it would be sent, trimmed
 * @returns {boolean}
 */
export function exceedsMaxCharacters(field, text) {
    return countCharacters(text) > Number(requiredData(field, 'maxCharacters'));
}
