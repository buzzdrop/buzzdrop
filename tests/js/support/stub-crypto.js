// A stand-in for lib/crypto.js in the DOM layer (docs/frontend-test-strategy.md
// §7a). The real one runs 600k-iteration PBKDF2 on every attempt, and
// what the page shows for each outcome doesn't depend on it. This one is cheap
// but still honest enough for the protocol fake to check: the verifier is a
// hash of the password, so a wrong password is wrong to the server too, and
// the receipt in a share hashes to the receipt_hash it was uploaded with.
import { bytesToHex } from '../../../static/js/lib/hex.js';

/** @typedef {import('../../../static/js/lib/crypto.js').Bytes} Bytes */

const MAGIC = new TextEncoder().encode('STUB');
const RECEIPT = new Uint8Array(32).fill(7);

/**
 * @param {string | Bytes} input
 * @returns {Promise<Bytes>}
 */
async function sha256(input) {
    const bytes = typeof input === 'string' ? new TextEncoder().encode(input) : input;
    return new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
}

/**
 * The stub's blob body: the name travels inside the sealed bytes like the
 * real 'BKP-FIL2' layout, so a salt-only share can recover it at finish().
 * @param {Bytes} data
 * @param {string} name
 * @returns {Bytes}
 */
function pack(data, name) {
    const nameBytes = new TextEncoder().encode(name);
    const blob = new Uint8Array(MAGIC.length + 2 + nameBytes.length + data.length);
    blob.set(MAGIC);
    blob[MAGIC.length] = nameBytes.length >> 8;
    blob[MAGIC.length + 1] = nameBytes.length & 0xff;
    blob.set(nameBytes, MAGIC.length + 2);
    blob.set(data, MAGIC.length + 2 + nameBytes.length);
    return blob;
}

/**
 * @param {Bytes} bytes - a blob body past the magic
 * @returns {{ data: Bytes, name: string }}
 */
function unpack(bytes) {
    const nameLen = (bytes[0] << 8) | bytes[1];
    return {
        name: new TextDecoder().decode(bytes.slice(2, 2 + nameLen)),
        data: bytes.slice(2 + nameLen),
    };
}

const BKD1 = new TextEncoder().encode('BKD1');
// A drop's blob is a BKV3 envelope, magic and salt first, as the server
// requires of every upload (#577); the stub's body follows the salt.
const BKV3 = new TextEncoder().encode('BKV3');
const BKV3_HEADER_LENGTH = BKV3.length + 16;

/**
 * @param {Bytes} packed
 * @returns {Bytes}
 */
function envelope(packed) {
    const blob = new Uint8Array(BKV3_HEADER_LENGTH + packed.length);
    blob.set(BKV3);
    blob.set(packed, BKV3_HEADER_LENGTH);
    return blob;
}

/** @param {Bytes} blob */
function isEnvelope(blob) {
    return blob.length >= BKV3_HEADER_LENGTH && BKV3.every((b, i) => blob[i] === b);
}

/**
 * What the dropzone pages and their drivers use of lib/dropzone-crypto.js.
 * @typedef {Pick<import('../../../static/js/lib/dropzone-crypto.js').DropzoneCrypto,
 *   'createDropzoneSecrets' | 'sealSubmission' | 'openDropzone'>} StubDropzoneCrypto
 */

/**
 * @typedef {object} StubDropzoneCryptoOptions
 * @property {boolean} [sealingFails] - encrypting throws, as where crypto.subtle is missing
 * @property {boolean} [unsupportedFormat] - the zone's salt doesn't parse
 * @property {boolean} [corrupted] - decryption fails, as for a damaged submission
 * @property {boolean} [malformedSecrets] - a new zone's wrapped secret is too short for the server
 */

/**
 * The dropzone counterpart of makeStubCrypto: no PBKDF2 and no AES, but wire
 * shapes the protocol fake accepts (a BKD1 blob, a 120-hex wrapped key), a
 * verifier that is a hash of the password, and an sv that is a hash of s, so
 * a wrong password or a wrong link is wrong to the fake too.
 * @param {StubDropzoneCryptoOptions} [options]
 * @returns {StubDropzoneCrypto}
 */
export function makeStubDropzoneCrypto({ sealingFails = false, unsupportedFormat = false, corrupted = false, malformedSecrets = false } = {}) {
    return {
        async createDropzoneSecrets(password) {
            const s = crypto.getRandomValues(new Uint8Array(32));
            return {
                s,
                salt: bytesToHex(crypto.getRandomValues(new Uint8Array(16))),
                ws: malformedSecrets ? 'ab' : 'ab'.repeat(60),
                v: bytesToHex(await sha256(password)),
                sv: bytesToHex(await sha256(s)),
            };
        },
        async sealSubmission(data, name, s) {
            if (sealingFails) throw new Error('crypto.subtle is unavailable');
            const packed = pack(data, name);
            const blob = new Uint8Array(BKD1.length + packed.length);
            blob.set(BKD1);
            blob.set(packed, BKD1.length);
            return {
                blob,
                wk: 'cd'.repeat(60),
                receiptHash: bytesToHex(await sha256(RECEIPT)),
                sv: bytesToHex(await sha256(s)),
            };
        },
        openDropzone() {
            if (unsupportedFormat) throw new Error('Unsupported dropzone format');
            return {
                async unlock(password) {
                    return {
                        verifier: await sha256(password),
                        async finish(_ws, _wk, blob) {
                            if (corrupted) throw new Error('');
                            // Past 'BKD1' and the stub's own 'STUB' magic.
                            const { data, name } = unpack(blob.slice(BKD1.length + MAGIC.length));
                            return { data, receipt: RECEIPT, name };
                        },
                    };
                },
            };
        },
    };
}

/**
 * @typedef {object} StubCryptoOptions
 * @property {boolean} [unsupportedFormat] - every share fails to parse, as one in a format the page doesn't know
 * @property {boolean} [corrupted] - decryption fails without a message, as for a damaged share
 */

/**
 * @param {StubCryptoOptions} [options]
 * @returns {import('../../../static/js/lib/crypto.js').ShareCrypto}
 */
export function makeStubCrypto({ unsupportedFormat = false, corrupted = false } = {}) {
    /**
     * @param {Bytes} [data] - packed body a pre-downloaded share carries
     * @returns {import('../../../static/js/lib/crypto.js').SealedShare}
     */
    function stubShare(data) {
        return {
            async unlock(password) {
                return {
                    verifier: await sha256(password),
                    async finish(_h, blob) {
                        if (corrupted) throw new Error('');
                        // A salt-only share gets its payload from the blob
                        // finish() receives; a downloaded one carries it.
                        const raw = blob ?? data ?? new Uint8Array(2);
                        const body = isEnvelope(raw) ? raw.slice(BKV3_HEADER_LENGTH) : raw;
                        const bytes = new TextDecoder().decode(body.slice(0, MAGIC.length)) === 'STUB'
                            ? body.slice(MAGIC.length) : body;
                        const { data: opened, name } = unpack(bytes);
                        return { data: opened, receipt: RECEIPT, name };
                    },
                };
            },
        };
    }
    return {
        async seal(data, password, h, name = '') {
            return { blob: envelope(pack(data, name)), verifier: await sha256(password), receipt: RECEIPT };
        },
        async receiptHash(receipt) {
            return bytesToHex(await sha256(receipt));
        },
        open(blob) {
            const body = blob.slice(BKV3_HEADER_LENGTH);
            const magic = new TextDecoder().decode(body.slice(0, MAGIC.length));
            if (unsupportedFormat || !isEnvelope(blob) || magic !== 'STUB') {
                throw new Error('Unsupported share format');
            }
            return stubShare(body.slice(MAGIC.length));
        },
        // The salt-only share the view page builds: the ciphertext arrives
        // at finish() time, after the release won.
        openSalted() {
            if (unsupportedFormat) throw new Error('Unsupported share format');
            return stubShare();
        },
    };
}
