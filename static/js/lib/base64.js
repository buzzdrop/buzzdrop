// How much binary fits in base64 text of a given length. A note is sent as
// base64, so a page works out the longest note a request holds from the
// characters left for it.

// Base64 writes every group of 3 bytes as 4 characters.
export const BASE64_GROUP_BYTES = 3;
export const BASE64_GROUP_CHARS = 4;

/**
 * The most bytes whose base64 fits in `chars` characters: whole groups only,
 * since a partial group is padded to a full one. 0 when not even one group
 * fits.
 * @param {number} chars
 * @returns {number}
 */
export function bytesInBase64Chars(chars) {
    return Math.max(0, Math.floor(chars / BASE64_GROUP_CHARS)) * BASE64_GROUP_BYTES;
}
