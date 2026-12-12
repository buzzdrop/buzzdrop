/**
 * utils.STATUS_LABELS' keys, which the badge's data-status styles by and
 * the page strings' `statuses` names.
 * @typedef {'active' | 'decrypted' | 'downloaded' | 'locked-out' | 'reported-failed' | 'expired'} StatusKey
 */

/**
 * A file's status as the shared-files table shows it.
 * @typedef {object} FileStatus
 * @property {string} status - 'active' or 'expired'
 * @property {StatusKey} status_key - only an active drop's link works
 * @property {string | null} [downloaded_at] - for display
 * @property {string | null} [downloaded_at_iso] - offset-aware ISO 8601
 * @property {string | null} [status_display] - English (JSON stays English), so
 *   the page names a status by its key instead
 * @property {string | null} [downloaded_by_ip]
 */

/**
 * @param {string} searchBase
 * @param {Pick<FileStatus, 'status' | 'downloaded_by_ip'>} file
 * @param {string} label - the file's status label in the page's language
 * @returns {string}
 */
export function rowSearchText(searchBase, file, label) {
    return `${searchBase} ${file.status} ${label} ${file.downloaded_by_ip || ''}`.toLowerCase();
}
