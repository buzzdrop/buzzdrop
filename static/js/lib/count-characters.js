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
