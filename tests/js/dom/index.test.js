import { within } from '@testing-library/dom';
import { describe, expect, it, vi } from 'vitest';
import { COPIED_FLASH_MS, FAILED_FLASH_MS } from '../../../static/js/features/clipboard-feedback/index.js';
import { METER_FULL_BITS } from '../../../static/js/features/password-gate/index.js';
import { DROP_FORM_BYTES, maxDropFileBytes, maxDropNoteBytes } from '../../../static/js/features/share-protocol/index.js';
import { settleClipboard } from '../support/clipboard.js';
import { PASSWORDS, openUploadPage, screen } from '../support/pages/upload.js';

// Six EFF words score ~77.5 bits (strong); seven score ~90.5, past the 90 bits
// that fill the meter.
const SIX_WORDS = 'abacus-abdomen-abdominal-abide-abiding-ability';
const SEVEN_WORDS = `${SIX_WORDS}-ablaze`;

const passwordField = () => screen.getByLabelText('Password');
const dropzonePasswordField = () => screen.getByLabelText('Dropzone password');
const createDropzoneButton = () => screen.getByRole('button', { name: 'Create dropzone' });
const requestLinkStatus = () => screen.getByRole('status', { name: 'Request link clipboard' });
const requestLinkButton = () => screen.getByRole('button', { name: 'Copy request link' });
const passwordToggle = () => screen.getByRole('button', { name: 'Show password' });
const fileField = () => screen.getByLabelText('Drop a file here, or browse');
const strengthMeter = () => screen.getByRole('meter', { name: 'Password strength' });
const clipboardStatus = () => screen.getByRole('status', { name: 'Clipboard' });
const passwordCopyStatus = () => screen.getByRole('status', { name: 'Password clipboard' });
const progressBar = () => screen.getByRole('progressbar', { name: 'Sending progress' });
const queryProgressBar = () => screen.queryByRole('progressbar', { name: 'Sending progress' });
/** @param {string} name */
const shareRow = (name) => within(screen.getByRole('row', { name }));
/** @param {string} name */
const copyLinkButton = (name) => shareRow(name).getByRole('button', { name: `Copy link for ${name}` });
/** @param {string} name */
const queryCopyLinkButton = (name) => shareRow(name).queryByRole('button', { name: `Copy link for ${name}` });

describe('index page', () => {
    it('scrubs a password left in the address by a redirect, without a history entry', () => {
        const upload = openUploadPage({ path: '/drops/new#correct%20horse' });

        expect(new URL(upload.url()).hash).toBe('');
        expect(upload.historyLength()).toBe(1);
    });

    describe('send / collect switch', () => {
        const sendTab = () => screen.getByRole('tab', { name: 'Send' });
        const collectTab = () => screen.getByRole('tab', { name: 'Collect' });
        const createDropzone = () => screen.queryByRole('button', { name: 'Create dropzone' });

        it('opens on Send, with the composer shown and the dropzones out of view', () => {
            const upload = openUploadPage();

            expect(upload.selectedMode()).toBe('send');
            expect(upload.selectedView()).toBe('new_drop');
            // The tab is named by its label; the hint only describes it.
            expect(sendTab()).toHaveAccessibleDescription('Share a file or a note');
            expect(fileField()).toBeVisible();
            expect(createDropzone()).toBeNull();
        });

        it('choosing Collect shows the new-dropzone form, hides the composer and puts /dropzones/new in the address', async () => {
            const upload = openUploadPage();

            await upload.chooseMode('collect');

            expect(upload.selectedMode()).toBe('collect');
            expect(upload.selectedView()).toBe('new_dropzone');
            expect(collectTab()).toHaveAttribute('tabindex', '0');
            expect(sendTab()).toHaveAttribute('tabindex', '-1');
            expect(createDropzone()).toBeVisible();
            expect(fileField()).not.toBeVisible();
            expect(new URL(upload.url()).pathname).toBe('/dropzones/new');
        });

        it('back on Send, the address keeps the rest of the query', async () => {
            const upload = openUploadPage({ path: '/drops/new?shared_search=cet' });

            await upload.chooseMode('collect');
            expect(new URL(upload.url()).search).toBe('?shared_search=cet');
            await upload.chooseMode('send');

            expect(new URL(upload.url()).pathname).toBe('/drops/new');
            expect(new URL(upload.url()).search).toBe('?shared_search=cet');
            expect(fileField()).toBeVisible();
        });

        it('arrow keys move between the two halves; Home and End jump to the ends', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('send');

            expect(await upload.press('ArrowRight')).toBe('handled');
            expect(collectTab()).toHaveFocus();
            expect(upload.selectedMode()).toBe('collect');

            await upload.press('ArrowLeft');
            expect(sendTab()).toHaveFocus();

            await upload.press('End');
            expect(collectTab()).toHaveFocus();

            await upload.press('Home');
            expect(sendTab()).toHaveFocus();
        });
    });

    describe('creating and the lists (#491)', () => {
        const dropListTab = () => screen.getByRole('tab', { name: 'Your drops' });

        it('the drop list is a view of its own, out of the composer\'s way', async () => {
            const upload = openUploadPage();
            expect(screen.queryByRole('heading', { name: 'Your drops' })).toBeNull();

            await upload.chooseView('drop_list');

            expect(upload.selectedView()).toBe('drop_list');
            expect(screen.getByRole('heading', { name: 'Your drops' })).toBeVisible();
            expect(fileField()).not.toBeVisible();
            expect(new URL(upload.url()).pathname).toBe('/drops');
        });

        it('each list tab counts every item on its list', async () => {
            const upload = openUploadPage();

            expect(upload.countOn('drop_list')).toBe('6');
            expect(dropListTab()).toHaveAccessibleDescription(upload.countOn('drop_list'));
            await upload.chooseMode('collect');
            expect(upload.countOn('dropzone_list')).toBe('1');
        });

        it('opens on the view its address names', () => {
            const upload = openUploadPage({ path: '/dropzones' });

            expect(upload.selectedMode()).toBe('collect');
            expect(upload.selectedView()).toBe('dropzone_list');
            expect(upload.dropzoneShown('Tax documents')).toBe(true);
        });

        it('what is written in the composer survives a look at the list', async () => {
            const upload = openUploadPage();
            await upload.switchToNote();
            await upload.writeNote('still here');

            await upload.chooseView('drop_list');
            await upload.chooseView('new_drop');

            expect(screen.getByLabelText('Your note')).toHaveValue('still here');
        });

        it('switching adds a history entry, and Back returns to the view before', async () => {
            const upload = openUploadPage();
            const before = upload.historyLength();

            await upload.chooseView('drop_list');
            expect(upload.historyLength()).toBe(before + 1);
            await upload.goBack();

            expect(upload.selectedView()).toBe('new_drop');
            expect(new URL(upload.url()).pathname).toBe('/drops/new');
        });

        it('each half comes back on the view it last showed', async () => {
            const upload = openUploadPage();
            await upload.chooseView('drop_list');

            await upload.chooseMode('collect');
            await upload.chooseMode('send');

            expect(upload.selectedView()).toBe('drop_list');
        });

        it('arrow keys move between creating and the list', async () => {
            const upload = openUploadPage();
            await upload.chooseView('new_drop');

            await upload.press('ArrowRight');

            expect(dropListTab()).toHaveFocus();
            expect(upload.selectedView()).toBe('drop_list');
        });

        it('an empty drop list says so and leads back to the composer', async () => {
            const upload = openUploadPage({ account: 'no-shares', path: '/drops' });

            expect(screen.getByText('You have no drops yet.')).toBeVisible();
            expect(upload.countOn('drop_list')).toBe('0');
            await upload.followLink('New drop');

            expect(upload.selectedView()).toBe('new_drop');
            expect(fileField()).toBeVisible();
        });

        it('a new dropzone counts at once, and its link leads to the dropzone list', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');

            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();
            expect(upload.countOn('dropzone_list')).toBe('2');
            await upload.followLink('See it in your dropzones');

            expect(upload.selectedView()).toBe('dropzone_list');
            expect(new URL(upload.url()).pathname).toBe('/dropzones');
        });

        it('deleting a dropzone takes it off the count', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.deleteDropzone('Tax documents', { confirm: true });

            expect(upload.countOn('dropzone_list')).toBe('0');
            expect(screen.getByText('No dropzones yet.')).toBeVisible();
            expect(screen.getByRole('link', { name: 'New dropzone' })).toBeVisible();
        });
    });

    describe('share mode tabs', () => {
        it('clicking the Note tab shows its panel and moves the ARIA state', async () => {
            const upload = openUploadPage();

            await upload.switchToNote();

            expect(screen.queryByRole('tabpanel', { name: 'File' })).toBeNull();
            expect(screen.getByRole('tabpanel', { name: 'Note' })).toBeVisible();
            expect(screen.getByLabelText('Your note')).toBeVisible();
            const noteTab = screen.getByRole('tab', { name: 'Note' });
            const fileTab = screen.getByRole('tab', { name: 'File' });
            expect(noteTab).toHaveAttribute('aria-selected', 'true');
            expect(noteTab).toHaveAttribute('tabindex', '0');
            expect(fileTab).toHaveAttribute('aria-selected', 'false');
            expect(fileTab).toHaveAttribute('tabindex', '-1');
            expect(screen.getByRole('button', { name: 'Send note' })).toHaveTextContent('Send note');
        });

        it('arrow keys move between tabs and wrap; Home and End jump to the ends', async () => {
            const upload = openUploadPage();
            const fileTab = screen.getByRole('tab', { name: 'File' });
            const noteTab = screen.getByRole('tab', { name: 'Note' });
            await upload.switchToFile();

            expect(await upload.press('ArrowRight')).toBe('handled');
            expect(noteTab).toHaveFocus();
            expect(noteTab).toHaveAttribute('aria-selected', 'true');

            await upload.press('ArrowRight');
            expect(fileTab).toHaveFocus();

            await upload.press('ArrowLeft');
            expect(noteTab).toHaveFocus();

            await upload.press('Home');
            expect(fileTab).toHaveFocus();

            await upload.press('End');
            expect(noteTab).toHaveFocus();

            expect(await upload.press('a')).toBe('ignored');
        });
    });

    describe('password strength meter', () => {
        it.each([
            ['Weak', 'password', '11'],
            ['Fair', 'correct horse', '68'],
            ['Strong', SIX_WORDS, '86'],
        ])('rates a password %s', async (level, password, fill) => {
            const upload = openUploadPage();

            await upload.enterPassword(password);

            expect(strengthMeter()).toHaveAttribute('aria-valuetext', level);
            expect(strengthMeter()).toHaveAttribute('aria-valuenow', fill);
            expect(upload.strengthBarFill()).toBe(`${fill}%`);
        });

        it('hides the meter once the field is emptied', async () => {
            const upload = openUploadPage();

            await upload.enterPassword('correct horse');
            await upload.clearPassword();

            expect(screen.queryByRole('meter', { name: 'Password strength' })).toBeNull();
        });

        it('is a point short of full just under the bits that round to 90', async () => {
            const upload = openUploadPage();

            await upload.enterPassword('qmxkwtzbnphvrjdycgf'); // ~89.3 bits

            expect(strengthMeter()).toHaveAttribute('aria-valuenow', '99');
        });

        it(`caps the meter at full past ${METER_FULL_BITS} bits`, async () => {
            const upload = openUploadPage();

            await upload.enterPassword(SEVEN_WORDS);

            expect(strengthMeter()).toHaveAttribute('aria-valuenow', '100');
            expect(upload.strengthBarFill()).toBe('100%');
        });

        it('Generate fills a visible passphrase rated strong', async () => {
            const upload = openUploadPage();

            await upload.generatePassword();

            expect(passwordField()).not.toHaveValue('');
            expect(passwordField()).toHaveAttribute('type', 'text');
            expect(passwordField()).toHaveFocus();
            expect(strengthMeter()).toHaveAttribute('aria-valuetext', 'Strong');
        });
    });

    describe('password field controls', () => {
        it('Copy puts the generated passphrase on the clipboard and flashes "Copied!"', async () => {
            const upload = openUploadPage();
            vi.useFakeTimers();

            await upload.generatePassword();
            await upload.copyPassword();

            // The button keeps its name, so the flash on it is visual; the
            // status region announces the copy.
            const copy = screen.getByRole('button', { name: 'Copy password' });
            await settleClipboard();
            expect(copy).toHaveTextContent('Copied!');
            expect(passwordField()).toHaveValue(await upload.clipboardText());

            vi.advanceTimersByTime(COPIED_FLASH_MS - 1);
            expect(copy).toHaveTextContent('Copied!');
            expect(passwordCopyStatus()).toHaveTextContent('Password copied to clipboard.');

            vi.advanceTimersByTime(1);
            expect(copy).toHaveTextContent('Copy');
            expect(passwordCopyStatus()).toBeEmptyDOMElement();
        });

        it('flashes "Failed" when the browser blocks the clipboard', async () => {
            const upload = openUploadPage({ clipboard: 'blocked' });
            vi.useFakeTimers();

            await upload.enterPassword(SIX_WORDS);
            await upload.copyPassword();

            const copy = screen.getByRole('button', { name: 'Copy password' });
            await settleClipboard();
            expect(copy).toHaveTextContent('Failed');
            expect(passwordCopyStatus())
                .toHaveTextContent('Your browser blocked clipboard access, so the password was not copied.');

            vi.advanceTimersByTime(FAILED_FLASH_MS - 1);
            expect(copy).toHaveTextContent('Failed');

            vi.advanceTimersByTime(1);
            expect(copy).toHaveTextContent('Copy');
        });

        it('flashes "Failed" when the browser has no clipboard at all', async () => {
            const upload = openUploadPage({ clipboard: 'unavailable' });

            await upload.enterPassword(SIX_WORDS);
            await upload.copyPassword();

            await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Copy password' })).toHaveTextContent('Failed'));
            expect(passwordCopyStatus())
                .toHaveTextContent('Your browser blocked clipboard access, so the password was not copied.');
        });

        it('Copy is unavailable while the field is empty', async () => {
            const upload = openUploadPage();

            expect(screen.getByRole('button', { name: 'Copy password' })).toBeDisabled();

            await upload.enterPassword('correct horse');
            expect(screen.getByRole('button', { name: 'Copy password' })).toBeEnabled();

            await upload.clearPassword();
            expect(screen.getByRole('button', { name: 'Copy password' })).toBeDisabled();
        });

        it('Show is unavailable while the field is empty', async () => {
            const upload = openUploadPage();

            expect(passwordToggle()).toBeDisabled();

            await upload.enterPassword('correct horse');
            expect(passwordToggle()).toBeEnabled();

            await upload.clearPassword();
            expect(passwordToggle()).toBeDisabled();
        });

        it('Show reveals a typed password and Hide masks it again', async () => {
            const upload = openUploadPage();
            await upload.enterPassword('correct horse');
            expect(passwordField()).toHaveAttribute('type', 'password');

            expect(passwordToggle()).toHaveAttribute('aria-pressed', 'false');

            await upload.showPassword();
            expect(passwordField()).toHaveAttribute('type', 'text');
            expect(passwordToggle()).toHaveAttribute('aria-pressed', 'true');
            expect(passwordToggle()).toHaveTextContent('Hide');

            await upload.hidePassword();
            expect(passwordField()).toHaveAttribute('type', 'password');
            expect(passwordToggle()).toHaveAttribute('aria-pressed', 'false');
            expect(passwordToggle()).toHaveTextContent('Show');
        });

        it('a shown password stays shown until it is hidden, unlike on the success page', async () => {
            vi.useFakeTimers({ shouldAdvanceTime: true });
            const upload = openUploadPage();
            await upload.enterPassword({ strength: 'strong' });

            await upload.showPassword();
            vi.advanceTimersByTime(60_000);

            expect(passwordField()).toHaveAttribute('type', 'text');
            expect(passwordToggle()).toHaveAttribute('aria-pressed', 'true');
        });

        it('a generated passphrase is shown, so the toggle is pressed and offers Hide', async () => {
            const upload = openUploadPage();

            await upload.generatePassword();

            expect(passwordToggle()).toHaveAttribute('aria-pressed', 'true');
            expect(passwordToggle()).toHaveTextContent('Hide');
        });
    });

    describe('missing input', () => {
        it('an empty note is refused inline, not with a dialog', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.sendNote('');

            expect(screen.getByLabelText('Your note')).toHaveAccessibleDescription('Write the note you want to send.');
            expect(upload.sendError()).toBe('');
            expect(upload.requestsSent()).toEqual([]);
        });

        it('writing the note clears the refusal', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.sendNote('');

            await upload.writeNote('the gate code');

            expect(screen.getByLabelText('Your note')).not.toHaveAccessibleDescription();
        });

        it('a missing password is refused inline', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.sendNote('the gate code', '');

            expect(passwordField()).toHaveAccessibleDescription('Enter a password, or press Generate.');
            expect(passwordField()).toHaveFocus();
            expect(upload.sendError()).toBe('');
            expect(upload.requestsSent()).toEqual([]);
        });

        it('sharing with no file chosen is refused inline', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.enterPassword(SIX_WORDS);

            await upload.send();

            expect(fileField()).toHaveAccessibleDescription('Choose a file to send.');
            expect(upload.requestsSent()).toEqual([]);
        });
    });

    describe('what is too large for the server, refused with nothing sent', () => {
        // A request this big has room for a short note or file only. The note
        // and the file's name have two-byte letters: the cap counts bytes.
        const REQUEST_BYTES = DROP_FORM_BYTES + 256;
        const NO_OPTIONS = { expiry: '', privateNote: '', notifyOnOpen: false, notificationEmail: '' };
        // 'żó' is 2 characters and 4 bytes, so padding to 2 characters fewer
        // than the byte limit gives a note of exactly that many bytes.
        const LONGEST_NOTE = 'żó'.padEnd(maxDropNoteBytes(REQUEST_BYTES, NO_OPTIONS) - 2, 'x');
        const FILE_NAME = 'żółć.pdf';
        const LONGEST_FILE = maxDropFileBytes(REQUEST_BYTES, FILE_NAME, NO_OPTIONS);
        const MEMO = 'for the auditor';
        /** @param {number} size */
        const fileOf = (size) => ({ name: FILE_NAME, bytes: new Uint8Array(size) });

        it('the longest file and the longest note that fit in a request are sent', async () => {
            const withFile = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });
            await withFile.sendFile(fileOf(LONGEST_FILE));
            expect(withFile.navigatedTo()).toHaveLength(1);

            const withNote = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });
            await withNote.sendNote(LONGEST_NOTE);
            expect(withNote.navigatedTo()).toHaveLength(1);
        });

        it('a file one byte longer than fits in a request', async () => {
            const upload = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });

            await upload.sendFile(fileOf(LONGEST_FILE + 1));

            expect(fileField()).toHaveAccessibleDescription('That file is too large for this server.');
            expect(upload.sendError()).toBe('');
            expect(upload.requestsSent()).toEqual([]);
        });

        it('a note one byte longer than fits in a request', async () => {
            const upload = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });

            await upload.sendNote(`${LONGEST_NOTE}x`);

            expect(screen.getByLabelText('Your note')).toHaveAccessibleDescription('That note is too large for this server.');
            expect(upload.requestsSent()).toEqual([]);
        });

        it('the memo takes room in the request: a file that fits alone is refused with one', async () => {
            const upload = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });
            await upload.setSendOptions({ memo: MEMO });

            await upload.sendFile(fileOf(LONGEST_FILE));

            expect(fileField()).toHaveAccessibleDescription('That file is too large for this server.');
            expect(upload.requestsSent()).toEqual([]);
        });

        it('the longest file that fits with the memo is sent', async () => {
            const upload = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });
            await upload.setSendOptions({ memo: MEMO });

            await upload.sendFile(fileOf(maxDropFileBytes(REQUEST_BYTES, FILE_NAME, { ...NO_OPTIONS, privateNote: MEMO })));

            expect(upload.navigatedTo()).toHaveLength(1);
        });

        // The limit counts code points, as the server does: maxlength would
        // stop at half as many emoji (#571).
        it('the longest memo is sent, with emoji and a line break in it', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            const memo = `${'🔑'.repeat(upload.sendMemoLimit() - 2)}\n🔑`;
            await upload.setSendOptions({ memo: ` ${memo} ` });

            await upload.sendFile(fileOf(1));

            expect(upload.navigatedTo()).toHaveLength(1);
            const sent = upload.requestsSent().find((request) => new URL(request.url).pathname === '/upload');
            expect(sent?.body instanceof FormData && sent.body.get('private_note')).toBe(memo);
        });

        it('refuses a memo one emoji longer before anything is sent', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.setSendOptions({ memo: `${'🔑'.repeat(upload.sendMemoLimit() - 1)}\n🔑` });

            await upload.sendFile(fileOf(1));

            expect(upload.sendError()).toBe(`A memo can be at most ${upload.sendMemoLimit()} characters.`);
            expect(upload.requestsSent()).toEqual([]);
        });

        it('says so when the server refuses the memo', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.setSendOptions({ memo: MEMO });

            await upload.sendFile(fileOf(1), PASSWORDS.strong, { server: 'memo-refused' });

            expect(upload.sendError()).toBe(`A memo can be at most ${upload.sendMemoLimit()} characters.`);
        });

        it('a memo typed while the file is read is not sent: the drop goes as it was checked', async () => {
            const upload = openUploadPage({ account: 'no-shares', maxBytes: REQUEST_BYTES });

            await upload.sendFile(fileOf(LONGEST_FILE), PASSWORDS.strong, {
                whileReadingFile: () => upload.setSendOptions({ memo: MEMO }),
            });

            expect(upload.navigatedTo()).toHaveLength(1);
            const sent = upload.requestsSent().find((request) => new URL(request.url).pathname === '/upload');
            expect(sent?.body instanceof FormData && sent.body.get('private_note')).toBeNull();
        });
    });

    describe('upload progress', () => {
        it('the bar stands in for the share button and counts the upload up', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            expect(queryProgressBar()).toBeNull();

            await upload.sendNote('the gate code', SIX_WORDS);

            expect(upload.progressShown()).toEqual(['0%', '50%', '100%']);
            expect(progressBar()).toHaveTextContent('100%');
            expect(screen.queryByRole('button', { name: 'Send note' })).toBeNull();
        });

        it('a failed upload hides the bar and brings the button back', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.sendNote('the gate code', SIX_WORDS, { server: 'failing' });

            expect(queryProgressBar()).toBeNull();
            expect(screen.getByRole('button', { name: 'Send note' })).toBeEnabled();
        });
    });

    describe('upload errors', () => {
        it('a refused upload is said under the send button, not with a dialog', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.sendNote('the gate code', SIX_WORDS, { server: 'too-large' });

            expect(upload.sendError()).toBe('That note is too large for this server.');
            expect(screen.getByText('That note is too large for this server.')).toHaveRole('alert');
        });

        it('an expired session says to log in again', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.sendNote('the gate code', SIX_WORDS, { server: 'signed-out' });

            expect(upload.sendError()).toBe('Your session has expired. Log in again to send the drop.');
        });

        it('sending again clears the last failure', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.sendNote('the gate code', SIX_WORDS, { server: 'too-large' });

            await upload.send();

            expect(upload.sendError()).toBe('');
            expect(upload.navigatedTo()).toHaveLength(1);
        });

        it('the last failure goes when send is pressed, before any upload starts', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.sendNote('the gate code', SIX_WORDS, { server: 'too-large' });
            const requests = upload.requestsSent().length;

            await upload.writeNote('');
            await upload.send();

            expect(upload.sendError()).toBe('');
            expect(screen.queryByText('That note is too large for this server.')).not.toBeInTheDocument();
            expect(upload.requestsSent()).toHaveLength(requests);
        });
    });

    describe('the expiry (#573)', () => {
        // The page's clock stands at NOW in the driver: 06:00 in New York
        // on 7 January 2025 (vitest.config.js pins the zone).
        it('a moment that has come is refused before anything is sent', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.setSendOptions({ expiry: '2025-01-07T06:00' });
            const requests = upload.requestsSent().length;

            await upload.sendNote('the gate code', SIX_WORDS);

            expect(upload.sendError()).toBe('Choose a valid expiry time.');
            expect(upload.requestsSent()).toHaveLength(requests);
        });

        it('a moment a minute ahead goes out, and the server takes it', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            await upload.setSendOptions({ expiry: '2025-01-07T06:01' });

            await upload.sendNote('the gate code', SIX_WORDS);

            expect(upload.sendError()).toBe('');
            expect(upload.navigatedTo()).toHaveLength(1);
        });

        it('a half-filled field is refused, not sent as no expiry', async () => {
            const upload = openUploadPage({ account: 'no-shares' });
            upload.leaveExpiryHalfFilled('send');
            const requests = upload.requestsSent().length;

            await upload.sendNote('the gate code', SIX_WORDS);

            expect(upload.sendError()).toBe('Choose a valid expiry time.');
            expect(upload.requestsSent()).toHaveLength(requests);
        });
    });

    describe('open notifications', () => {
        it('an account without an email cannot ask for them and is told why', () => {
            openUploadPage({ account: 'no-shares' });

            const checkbox = screen.getByRole('checkbox', { name: /^Notify me when this is opened/ });
            expect(checkbox).toBeDisabled();
            expect(checkbox).toHaveAccessibleDescription('Notifications need an email on your account — ask your admin.');
            expect(screen.queryByLabelText('Account email')).toBeNull();
            expect(screen.queryByText(/FLASK_USER/)).toBeNull();
        });

        it('an account with an email shows where they go once the box is ticked', async () => {
            const upload = openUploadPage({ account: 'with-email' });

            expect(screen.getByRole('checkbox', { name: /^Notify me when this is opened/ })).toBeEnabled();
            expect(screen.getByLabelText('Account email')).not.toBeVisible();

            await upload.setSendOptions({ notify: true });

            expect(screen.getByLabelText('Account email')).toBeVisible();
            expect(screen.getByLabelText('Account email')).toHaveValue('notify@example.test');
        });
    });

    describe('file selection', () => {
        it('a disallowed extension shows the error and no chip', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.selectFile('setup.exe');

            expect(fileField()).toHaveAccessibleDescription('That file type is not allowed.');
            expect(screen.queryByText('setup.exe')).toBeNull();
            expect(upload.filesChosen()).toEqual([]);
        });

        it('an allowed file shows its chip and clears an earlier error', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            await upload.selectFile('setup.exe');
            await upload.selectFile('report.pdf');

            expect(screen.getByText('report.pdf')).toBeVisible();
            expect(fileField()).not.toHaveAccessibleDescription();
        });

        it('a dropped file is handed to the file input and shown', async () => {
            const upload = openUploadPage({ account: 'no-shares' });

            upload.dropFile('photo.png');

            expect(upload.filesChosen()).toEqual(['photo.png']);
            expect(screen.getByText('photo.png')).toBeVisible();
        });
    });

    describe('copying a share link', () => {
        it('copies the link and announces it', async () => {
            const upload = openUploadPage({ path: '/drops' });
            vi.useFakeTimers();

            await upload.copyShareLink('report.pdf');

            await settleClipboard();
            expect(clipboardStatus()).toHaveTextContent('Drop link copied to clipboard.');
            expect(await upload.clipboardText()).toBe('http://localhost/view/00000000-0000-4000-8000-000000000001');
            expect(shareRow('report.pdf').getByText('Copied!')).toBeVisible();
            // Where the button is an icon, this is what swaps it.
            expect(copyLinkButton('report.pdf')).toHaveAttribute('data-outcome', 'copied');

            vi.advanceTimersByTime(COPIED_FLASH_MS - 1);
            expect(shareRow('report.pdf').getByText('Copied!')).toBeVisible();
            expect(copyLinkButton('report.pdf')).toHaveAttribute('data-outcome', 'copied');

            vi.advanceTimersByTime(1);
            expect(shareRow('report.pdf').queryByText('Copied!')).toBeNull();
            expect(copyLinkButton('report.pdf')).not.toHaveAttribute('data-outcome');
            expect(shareRow('report.pdf').getByText('Copy link')).toBeVisible();
            expect(clipboardStatus()).toBeEmptyDOMElement();
        });

        it.each([
            ['blocks the clipboard', /** @type {const} */ ('blocked')],
            ['has no Clipboard API', /** @type {const} */ ('unavailable')],
        ])('says so when the browser %s', async (_, clipboard) => {
            const upload = openUploadPage({ path: '/drops', clipboard });

            await upload.copyShareLink('report.pdf');

            await vi.waitFor(() => expect(clipboardStatus())
                .toHaveTextContent('Your browser blocked clipboard access, so the drop link was not copied.'));
            expect(shareRow('report.pdf').getByText('Failed')).toBeVisible();
        });

        it('offers the link only while the drop can still be opened', () => {
            openUploadPage({ path: '/drops', sharesPerPage: 10 });

            expect(copyLinkButton('report.pdf')).toBeVisible();
            expect(copyLinkButton('Note · 15:35')).toBeVisible();
            expect(queryCopyLinkButton('photo.png')).toBeNull();
            expect(queryCopyLinkButton('old.txt')).toBeNull();
            expect(queryCopyLinkButton('File · 06:00')).toBeNull();
        });
    });

    describe('delete confirmation', () => {
        it('cancelling the confirmation stops the delete', async () => {
            const upload = openUploadPage({ path: '/drops' });

            expect(await upload.deleteShare('report.pdf', { confirm: false }))
                .toEqual({ question: 'Delete this drop?', subject: 'report.pdf Active · Sent Jan 5, 2025, 06:00 EST', deleted: false });
        });

        it('accepting the confirmation lets the delete through', async () => {
            const upload = openUploadPage({ path: '/drops' });

            expect(await upload.deleteShare('report.pdf', { confirm: true }))
                .toEqual({ question: 'Delete this drop?', subject: 'report.pdf Active · Sent Jan 5, 2025, 06:00 EST', deleted: true });
        });

        it('sends the list\'s search, filter and page along, to come back to them', async () => {
            const upload = openUploadPage({ path: '/drops' });
            await upload.filterByStatus('Active');
            await upload.searchShares('report');

            await upload.deleteShare('report.pdf', { confirm: true });

            expect(upload.deleteSentTo()).toMatch(/^\/delete\/[^/]+\?shared_status=active&shared_search=report$/);
        });

        it('names a drop without a memo as the list does, in the viewer\'s zone', async () => {
            const upload = openUploadPage({ path: '/drops' });

            expect((await upload.deleteShare('Note · 15:35', { confirm: false })).subject)
                .toBe('Note · 15:35 Active · Sent Jan 6, 2025, 15:35 EST');
        });

        it('cancelling stops a dropzone\'s delete', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            expect(await upload.deleteDropzone('Tax documents', { confirm: false }))
                .toEqual({ question: 'Delete this dropzone?', subject: 'Tax documents Awaiting submission · Created Jan 5, 2025, 06:00 EST', deleted: false });
            expect(upload.dropzoneShown('Tax documents')).toBe(true);
        });

        it('accepting deletes the dropzone and takes it off the list', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            expect(await upload.deleteDropzone('Tax documents', { confirm: true }))
                .toEqual({ question: 'Delete this dropzone?', subject: 'Tax documents Awaiting submission · Created Jan 5, 2025, 06:00 EST', deleted: true });
            expect(upload.dropzoneShown('Tax documents')).toBe(false);
        });

        it('an expired session keeps the dropzone on the list and says to log in again', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.deleteDropzone('Tax documents', { confirm: true, server: 'signed-out' });

            expect(await screen.findByText('Your session has expired. Log in again to manage your dropzones.')).toBeVisible();
            expect(upload.dropzoneShown('Tax documents')).toBe(true);
        });

        it('a page from an earlier session keeps the dropzone and says to log in again', async () => {
            const upload = openUploadPage({ path: '/dropzones', session: 'stale' });

            await upload.deleteDropzone('Tax documents', { confirm: true });

            expect(screen.getByText('Your session has expired. Log in again to manage your dropzones.')).toBeVisible();
            expect(upload.dropzoneShown('Tax documents')).toBe(true);
        });

        it.each(/** @type {const} */ ([
            ['failing', 'Could not delete the dropzone. Please try again.'],
            ['unreachable', 'Could not reach the server — check the connection and try again.'],
        ]))('keeps the dropzone and says why when the server is %s, until a delete works', async (server, message) => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.deleteDropzone('Tax documents', { confirm: true, server });

            expect(screen.getByText(message)).toBeVisible();
            expect(screen.getByText(message)).toHaveRole('alert');
            expect(upload.dropzoneShown('Tax documents')).toBe(true);

            await upload.deleteDropzone('Tax documents', { confirm: true });

            await vi.waitFor(() => expect(upload.dropzoneShown('Tax documents')).toBe(false));
            expect(screen.queryByText(message)).toBeNull();
        });

        it('takes a dropzone already deleted elsewhere off the list', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.deleteDropzone('Tax documents', { confirm: true, server: 'gone' });

            expect(upload.dropzoneShown('Tax documents')).toBe(false);
            expect(upload.countOn('dropzone_list')).toBe('0');
            expect(screen.queryAllByRole('alert').map((region) => region.textContent)).not.toContainEqual(expect.stringMatching(/\S/));
        });

        it('ignores a second Delete on a dropzone until the server answers the first', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.deleteDropzone('Tax documents', {
                confirm: true,
                server: 'failing',
                meanwhile: async () => {
                    await upload.pressDeleteDropzone('Tax documents');
                    expect(screen.queryByRole('alertdialog')).toBeNull();
                },
            });

            expect(upload.dropzoneDeletes()).toBe(1);
            await upload.pressDeleteDropzone('Tax documents');
            expect(screen.getByRole('alertdialog')).toBeVisible();
        });

        it('keeps saying a delete failed when another, asked about meanwhile, goes through', async () => {
            const upload = openUploadPage({ path: '/dropzones/new' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ memo: 'Payslips' });
            await upload.createDropzone();
            await upload.chooseView('dropzone_list');

            // The failure arrives while the second dropzone's dialog is open.
            await upload.deleteDropzone('Tax documents', {
                confirm: true,
                server: 'failing',
                meanwhile: () => upload.pressDeleteDropzone('Payslips'),
            });
            await upload.confirmOpenDropzoneDelete();

            await vi.waitFor(() => expect(upload.dropzonesShown()).toEqual(['Tax documents']));
            expect(screen.getByText('Could not delete the dropzone. Please try again.')).toBeVisible();
        });
    });

    describe('new dropzone', () => {
        it.each([
            ['common', PASSWORDS.weak],
            ['short', 'k7q'],
        ])('refuses a %s password inline and sends nothing', async (_, password) => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');

            await upload.enterDropzonePassword(password);
            await upload.createDropzone();

            expect(await screen.findByText(/^Password rejected: /)).toBeVisible();
            expect(upload.dropzonePasswordsUsed()).toEqual([]);
            expect(upload.dropzoneCreates()).toBe(0);
            expect(dropzonePasswordField()).toHaveFocus();
            expect(upload.dropzoneCreated()).toBe(false);
        });

        it('refuses a missing password and sends nothing', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');

            await upload.createDropzone();

            expect(await screen.findByText('Enter a password, or press Generate.')).toBeVisible();
            expect(upload.dropzoneCreates()).toBe(0);
        });

        it('rates the password as it is typed, and re-typing clears the refusal', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');
            await upload.enterDropzonePassword({ strength: 'weak' });
            await upload.createDropzone();

            await upload.enterDropzonePassword({ strength: 'strong' });

            expect(strengthMeter()).toHaveAttribute('aria-valuetext', 'Strong');
            expect(screen.queryByText(/^Password rejected: /)).toBeNull();
        });

        it('shows and hides the password', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');
            await upload.enterDropzonePassword({ strength: 'strong' });

            await upload.showPassword();
            expect(dropzonePasswordField()).toHaveAttribute('type', 'text');
            await upload.hidePassword();
            expect(dropzonePasswordField()).toHaveAttribute('type', 'password');
        });

        it('creates the dropzone with a strong password and shows the link', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');

            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(true);
            expect(upload.dropzonePasswordsUsed()).toEqual([PASSWORDS.strong]);
            expect(upload.dropzoneCreates()).toBe(1);
        });

        it('sends the expiry, the memo and the wish to be notified', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'with-email' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ expiry: '2099-01-31T12:00', memo: 'Signed contract', notify: true });

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(true);
            // Typed as New York wall-clock time (vitest.config.js pins the
            // zone), sent as the exact moment (#250).
            expect(upload.dropzoneOptionsSent())
                .toEqual([{ expiry: '2099-01-31T17:00:00.000Z', memo: 'Signed contract', notify: true }]);
        });

        it('refuses an expiry that has come before anything is sent (#573)', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ expiry: '2025-01-07T06:00' });

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(false);
            expect(upload.dropzoneCreates()).toBe(0);
            expect(screen.getByText('Choose a valid expiry time.')).toHaveRole('alert');
        });

        it('creates the dropzone with an expiry a minute ahead (#573)', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ expiry: '2025-01-07T06:01' });

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(true);
            expect(upload.dropzoneOptionsSent())
                .toEqual([{ expiry: '2025-01-07T11:01:00.000Z', memo: null, notify: false }]);
        });

        it('refuses a half-filled expiry instead of sending none (#573)', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            upload.leaveExpiryHalfFilled('dropzone');

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(false);
            expect(upload.dropzoneCreates()).toBe(0);
            expect(screen.getByText('Choose a valid expiry time.')).toHaveRole('alert');
        });

        // The limit counts code points, as the server does (#571).
        it('refuses a memo one emoji over the limit before anything is sent', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ memo: '🔑'.repeat(upload.dropzoneMemoLimit() + 1) });

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(false);
            expect(upload.dropzoneCreates()).toBe(0);
            expect(screen.getByText(`A memo can be at most ${upload.dropzoneMemoLimit()} characters.`)).toHaveRole('alert');
        });

        it('sends the longest memo, all emoji', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            const memo = '🔑'.repeat(upload.dropzoneMemoLimit());
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ memo });

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(true);
            expect(upload.dropzoneOptionsSent()).toEqual([{ expiry: null, memo, notify: false }]);
        });

        // The page rendered the box enabled, but the server can no longer
        // send the notification by the time Create is pressed (#575).
        it.each(/** @type {const} */ ([
            ['notifications-off', 'This server can\'t send notifications — create the dropzone without one.'],
            ['account-email-removed', 'Notifications need an email on your account — ask your admin.'],
            ['account-email-invalid', 'The email on your account isn\'t valid — ask your admin.'],
        ]))('says why it can\'t notify on a submission when the server is %s', async (server, message) => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'with-email' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ notify: true });

            await upload.createDropzone({ server });

            expect(await screen.findByText(message)).toBeVisible();
            expect(upload.dropzoneCreated()).toBe(false);
        });

        it('sends none of the options when they are left alone', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'with-email' });
            await upload.enterDropzonePassword({ strength: 'strong' });

            await upload.createDropzone();

            expect(upload.dropzoneOptionsSent()).toEqual([{ expiry: null, memo: null, notify: false }]);
        });

        it('can\'t be pressed again until the server answers', async () => {
            const upload = openUploadPage({ path: '/dropzones/new' });
            await upload.enterDropzonePassword({ strength: 'strong' });

            await upload.createDropzone({ meanwhile: () => { expect(createDropzoneButton()).toBeDisabled(); } });

            expect(upload.dropzoneCreated()).toBe(true);
            expect(createDropzoneButton()).toBeEnabled();
        });

        it('creates the dropzone on a second try after a refusal', async () => {
            const upload = openUploadPage({ path: '/dropzones/new' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone({ server: 'rate-limited' });
            expect(upload.dropzoneCreated()).toBe(false);

            await upload.createDropzone();

            expect(upload.dropzoneCreated()).toBe(true);
            expect(screen.queryByText('Too many tries in a short time — wait a minute and try again.')).toBeNull();
        });

        it('hands out the request link, its secret in the fragment, through Copy', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();

            await upload.copyRequestLink();

            const [id] = upload.dropzoneIds();
            await vi.waitFor(() => expect(requestLinkStatus()).toHaveTextContent('Request link copied to clipboard.'));
            expect(await upload.clipboardText()).toMatch(new RegExp(`^http://localhost/dropzone/${id}#s=[0-9a-f]{64}$`));
            // Still there to copy again: the link is never shown after this.
            expect(upload.dropzoneCreated()).toBe(true);
            expect(requestLinkButton()).toHaveTextContent('Copied!');
        });

        it('copies the request link where the browser has no Clipboard API', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares', clipboard: 'unavailable' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();

            await upload.copyRequestLink();

            const [id] = upload.dropzoneIds();
            expect(requestLinkStatus()).toHaveTextContent('Request link copied to clipboard.');
            expect(await upload.clipboardText()).toMatch(new RegExp(`^http://localhost/dropzone/${id}#s=[0-9a-f]{64}$`));
        });

        it('says the request link was not copied when the browser refuses, and keeps saying it', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares', clipboard: 'blocked-entirely' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();
            vi.useFakeTimers();

            await upload.copyRequestLink();

            const message = 'Your browser blocked clipboard access, so the request link was not copied.';
            expect(requestLinkStatus()).toHaveTextContent(message);
            expect(requestLinkButton()).toHaveTextContent('Failed');

            vi.advanceTimersByTime(FAILED_FLASH_MS - 1);
            expect(requestLinkButton()).toHaveTextContent('Failed');

            vi.advanceTimersByTime(1);
            expect(requestLinkButton()).toHaveTextContent('Copy request link');
            expect(requestLinkStatus()).toHaveTextContent(message);
        });

        it('writes new text for each failed copy in a row, so that each is announced', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares', clipboard: 'blocked-entirely' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();

            const announced = [];
            for (let press = 0; press < 3; press++) {
                await upload.copyRequestLink();
                expect(requestLinkStatus())
                    .toHaveTextContent('Your browser blocked clipboard access, so the request link was not copied.');
                announced.push(requestLinkStatus().textContent);
            }

            // Assistive tech is silent when a live region gets the text it already had.
            expect(announced[1]).not.toBe(announced[0]);
            expect(announced[2]).not.toBe(announced[1]);
        });

        it('a new request link does not inherit the last one\'s "copied"', async () => {
            const upload = openUploadPage({ path: '/dropzones/new', account: 'no-shares' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();
            await upload.copyRequestLink();
            await vi.waitFor(() => expect(requestLinkStatus()).toHaveTextContent('Request link copied to clipboard.'));

            await upload.createDropzone();

            await vi.waitFor(() => expect(upload.dropzoneIds()).toHaveLength(2));
            await vi.waitFor(() => expect(requestLinkStatus()).toBeEmptyDOMElement());
        });

        it('accepts a generated passphrase, shown so it can be read back', async () => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');

            await upload.generatePassword();
            await upload.createDropzone();

            const used = upload.dropzonePasswordsUsed();
            expect(used).toHaveLength(1);
            expect(used[0].split('-').length).toBeGreaterThanOrEqual(6);
            expect(dropzonePasswordField()).toHaveValue(used[0]);
            expect(dropzonePasswordField()).toHaveAttribute('type', 'text');
            expect(upload.dropzoneCreated()).toBe(true);
        });

        it('leaves the composer\'s password alone', async () => {
            const upload = openUploadPage();
            await upload.enterPassword({ strength: 'strong' });
            await upload.chooseMode('collect');

            await upload.generatePassword();
            await upload.chooseMode('send');

            expect(passwordField()).toHaveValue(PASSWORDS.strong);
            expect(passwordField()).toHaveAttribute('type', 'password');
        });

        it.each(/** @type {const} */ ([
            ['signed-out', 'Your session has expired. Log in again to manage your dropzones.'],
            ['rate-limited', 'Too many tries in a short time — wait a minute and try again.'],
            ['failing', 'Could not create the dropzone. Please try again.'],
            ['unreachable', 'Could not create the dropzone. Please try again.'],
        ]))('says why a create failed when the server is %s', async (server, message) => {
            const upload = openUploadPage();
            await upload.chooseMode('collect');
            await upload.enterDropzonePassword({ strength: 'strong' });

            await upload.createDropzone({ server });

            expect(await screen.findByText(message)).toBeVisible();
            expect(upload.dropzoneCreated()).toBe(false);
        });

        it('tells a page left open past its session to log in again', async () => {
            const upload = openUploadPage({ session: 'stale' });
            await upload.chooseMode('collect');
            await upload.enterDropzonePassword({ strength: 'strong' });

            await upload.createDropzone();

            expect(await screen.findByText('Your session has expired. Log in again to manage your dropzones.')).toBeVisible();
            expect(upload.dropzoneCreated()).toBe(false);
        });

        it('says it could not create the dropzone when the server won\'t store what the browser derived', async () => {
            const upload = openUploadPage({ dropzoneSecrets: 'malformed' });
            await upload.chooseMode('collect');
            await upload.enterDropzonePassword({ strength: 'strong' });

            await upload.createDropzone();

            expect(await screen.findByText('Could not create the dropzone. Please try again.')).toBeVisible();
            expect(upload.dropzoneCreated()).toBe(false);
        });
    });

    describe('shared files list', () => {
        it('names each status for what happened to the drop', () => {
            openUploadPage({ path: '/drops', sharesPerPage: 10 });

            expect(shareRow('report.pdf').getByText('Active')).toBeVisible();
            expect(shareRow('photo.png').getByText('Decrypted')).toBeVisible();
            expect(shareRow('old.txt').getByText('Expired')).toBeVisible();
            expect(shareRow('File · 06:00').getByText('Locked')).toBeVisible();
        });

        it('titles a text note by its memo, or else by its time', () => {
            const upload = openUploadPage({ path: '/drops', sharesPerPage: 10 });

            expect(upload.sharesShown()).toContain('For the auditor');
            expect(upload.sharesShown()).toContain('Note · 15:35');
            // The note is the title, so it isn't repeated under it.
            expect(shareRow('For the auditor').getAllByText('For the auditor')).toHaveLength(1);
            // A long note is truncated in the heading, so its title holds it whole.
            expect(shareRow('For the auditor').getByText('For the auditor'))
                .toHaveAttribute('title', 'For the auditor');
        });

        it('says plainly when there is no expiry, opening or address yet', () => {
            openUploadPage({ path: '/drops' });

            expect(shareRow('Note · 15:35').getByText('No expiry')).toBeVisible();
            expect(shareRow('report.pdf').getByText('Not yet')).toBeVisible();
            expect(shareRow('report.pdf').getByText('—')).toBeVisible();
        });

        it('shows times relative to now, in the viewer\'s zone, with the full time on hover', () => {
            // The viewer is in New York (vitest.config.js), where it is
            // 06:00 on Jan 7: the note from 15:35 the day before is
            // "yesterday", though only 14 hours ago.
            openUploadPage({ path: '/drops' });

            expect(shareRow('Note · 15:35').getByText('yesterday'))
                .toHaveAttribute('title', 'Jan 6, 2025, 15:35 EST');
            expect(shareRow('report.pdf').getByText('2 days ago'))
                .toHaveAttribute('title', 'Jan 5, 2025, 06:00 EST');
            expect(shareRow('report.pdf').getByText('in 74 years'))
                .toHaveAttribute('title', 'Dec 31, 2098, 19:00 EST');
            expect(shareRow('photo.png').getByText('yesterday'))
                .toHaveAttribute('title', 'Jan 6, 2025, 03:30 EST');
        });

        it('does not search by time, which the Sort menu orders by (#266)', async () => {
            const upload = openUploadPage({ path: '/drops' });

            await upload.searchShares('jan 6');
            expect(upload.sharesShown()).toEqual([]);

            await upload.searchShares('2025');
            expect(upload.sharesShown()).toEqual([]);
        });

        it('search filters the rows and is kept in the URL', async () => {
            const upload = openUploadPage({ path: '/drops' });

            await upload.searchShares('photo');

            expect(upload.sharesShown()).toEqual(['photo.png']);
            expect(screen.getByText('Showing 1–1 of 1 drop')).toBeVisible();
            expect(new URL(upload.url()).searchParams.get('shared_search')).toBe('photo');
        });

        it('a search with no match shows the empty state', async () => {
            const upload = openUploadPage({ path: '/drops' });

            await upload.searchShares('nothing like this');

            expect(upload.sharesShown()).toEqual([]);
            expect(screen.getByText('No drops match this search.')).toBeVisible();
            expect(screen.getByText('No matching drops')).toBeVisible();
            expect(screen.queryByRole('button', { name: 'Next' })).toBeNull();
        });

        it('lists the newest upload first, and sorting reorders the rows', async () => {
            const upload = openUploadPage({ path: '/drops', sharesPerPage: 10 });

            expect(screen.getByRole('combobox', { name: 'Sort by' })).toHaveDisplayValue('Sent (newest)');
            expect(upload.sharesShown()).toEqual(
                ['Note · 15:35', 'report.pdf', 'For the auditor', 'photo.png', 'old.txt', 'File · 06:00']);

            await upload.sortSharesBy('Expiry (soonest)');

            expect(upload.sharesShown().slice(0, 2)).toEqual(['old.txt', 'report.pdf']);

            await upload.sortSharesBy('Opened (newest)');

            expect(upload.sharesShown()[0]).toBe('photo.png');
        });

        it('hides the page controls when everything fits on one page', async () => {
            const upload = openUploadPage({ path: '/drops', sharesPerPage: 5 });

            expect(screen.getByText('Page 1 of 2')).toBeVisible();

            await upload.searchShares('photo');

            expect(within(screen.getByRole('tabpanel', { name: /^Your drops/ })).getByText(/^Page \d/)).not.toBeVisible();
            expect(screen.queryByRole('button', { name: 'Previous' })).toBeNull();
            expect(screen.queryByRole('button', { name: 'Next' })).toBeNull();
        });

        it.each([
            [6, false],
            [5, true],
        ])('six drops at %i a page: page controls shown is %s', (sharesPerPage, shown) => {
            openUploadPage({ path: '/drops', sharesPerPage });

            expect(screen.queryByRole('button', { name: 'Next' }) !== null).toBe(shown);
        });

        it('pages through the rows and keeps the page in the URL', async () => {
            const upload = openUploadPage({ path: '/drops', sharesPerPage: 2 });

            expect(upload.sharesShown()).toEqual(['Note · 15:35', 'report.pdf']);
            expect(screen.getByText('Page 1 of 3')).toBeVisible();
            expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();

            await upload.nextSharesPage();
            await upload.nextSharesPage();

            expect(upload.sharesShown()).toEqual(['old.txt', 'File · 06:00']);
            expect(screen.getByText('Page 3 of 3')).toBeVisible();
            expect(screen.getByText('Showing 5–6 of 6 drops')).toBeVisible();
            expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
            expect(new URL(upload.url()).searchParams.get('shared_page')).toBe('3');

            await upload.previousSharesPage();
            await upload.previousSharesPage();

            expect(upload.sharesShown()).toEqual(['Note · 15:35', 'report.pdf']);
            expect(new URL(upload.url()).searchParams.has('shared_page')).toBe(false);
        });

        it('starts from the search and page in the URL', () => {
            // Every row's name has an "o".
            const upload = openUploadPage({ path: '/drops?shared_search=o&shared_page=2', sharesPerPage: 2 });

            expect(screen.getByRole('searchbox', { name: 'Quick search' })).toHaveValue('o');
            expect(screen.getByText('Page 2 of 3')).toBeVisible();
            expect(upload.sharesShown()).toHaveLength(2);
        });

        it('a page change refreshes its rows\' status and re-renders', async () => {
            const upload = openUploadPage({ path: '/drops',
                sharesPerPage: 2,
                openedMeanwhile: [{ name: 'For the auditor', openedAt: '2025-01-07T10:00:00+01:00', openedFrom: '198.51.100.9' }],
            });

            await upload.nextSharesPage();

            await vi.waitFor(() => expect(shareRow('For the auditor').getByText('Opened')).toBeVisible());
            expect(shareRow('For the auditor').queryByText('Active')).toBeNull();
            expect(upload.statusChecks()).toEqual([['For the auditor', 'photo.png']]);
            expect(shareRow('For the auditor').getByText('2 hours ago'))
                .toHaveAttribute('title', 'Jan 7, 2025, 04:00 EST');
            expect(shareRow('For the auditor').getByText('198.51.100.9')).toBeVisible();
            expect(queryCopyLinkButton('For the auditor')).toBeNull();

            // The refreshed address is searchable.
            await upload.searchShares('198.51.100.9');

            expect(upload.sharesShown()).toEqual(['For the auditor']);
        });

        it('a column header sorts by it, and again the other way', async () => {
            const upload = openUploadPage({ path: '/drops' });
            expect(upload.sortedColumn()).toEqual(['Sent', 'descending']);

            await upload.sortByColumn('Name');

            expect(upload.sortedColumn()).toEqual(['Name', 'ascending']);
            expect(upload.sharesShown()).toEqual(
                ['File · 06:00', 'For the auditor', 'Note · 15:35', 'old.txt', 'photo.png', 'report.pdf']);

            await upload.sortByColumn('Name');

            expect(upload.sortedColumn()).toEqual(['Name', 'descending']);
            expect(upload.sharesShown()[0]).toBe('report.pdf');
        });

        it('sorts by status and by the address it was opened from', async () => {
            const upload = openUploadPage({ path: '/drops' });

            await upload.sortByColumn('Status');
            expect(upload.sortedColumn()).toEqual(['Status', 'ascending']);
            expect(upload.sharesShown()).toEqual(
                ['Note · 15:35', 'report.pdf', 'For the auditor', 'photo.png', 'old.txt', 'File · 06:00']);

            await upload.sortByColumn('From');
            expect(upload.sortedColumn()).toEqual(['From', 'ascending']);
            expect(upload.sharesShown().slice(0, 2)).toEqual(['photo.png', 'File · 06:00']);
        });

        it('Back shows what its address says: the search, the filter and the page', async () => {
            const upload = openUploadPage({ path: '/drops?shared_page=2', sharesPerPage: 2 });
            await upload.chooseMode('collect');
            await upload.chooseMode('send');
            await upload.filterByStatus('Active');
            await upload.searchShares('report');
            expect(upload.sharesShown()).toEqual(['report.pdf']);

            await upload.goBack();
            await upload.goBack();

            expect(new URL(upload.url()).search).toBe('?shared_page=2');
            expect(screen.getByRole('searchbox', { name: 'Quick search' })).toHaveValue('');
            expect(screen.getByRole('combobox', { name: 'Status' })).toHaveDisplayValue('All statuses');
            expect(upload.sharesShown()).toEqual(['For the auditor', 'photo.png']);
        });

        it('keeps the order in the URL, unless it is the usual one, and starts from it', async () => {
            const upload = openUploadPage({ path: '/drops' });
            await upload.sortByColumn('Name');
            expect(new URL(upload.url()).searchParams.get('shared_sort')).toBe('name:asc');
            await upload.sortSharesBy('Sent (newest)');
            expect(new URL(upload.url()).searchParams.has('shared_sort')).toBe(false);

            expect(openUploadPage({ path: '/drops?shared_sort=name:desc' }).sortedColumn()).toEqual(['Name', 'descending']);
            expect(openUploadPage({ path: '/drops?shared_sort=nonsense' }).sortedColumn()).toEqual(['Sent', 'descending']);
        });

        it('a page past the last shows the last, and the URL says so', () => {
            const upload = openUploadPage({ path: '/drops?shared_page=99', sharesPerPage: 2 });

            expect(screen.getByText('Page 3 of 3')).toBeVisible();
            expect(new URL(upload.url()).searchParams.get('shared_page')).toBe('3');
        });

        it('a header and the Sort menu say the same order', async () => {
            const upload = openUploadPage({ path: '/drops' });

            await upload.sortByColumn('Expiry');
            expect(screen.getByRole('combobox', { name: 'Sort by' })).toHaveDisplayValue('Expiry (soonest)');

            await upload.sortSharesBy('Opened (newest)');
            expect(upload.sortedColumn()).toEqual(['Opened', 'descending']);
        });

        it('filters by status, together with the search, and keeps it in the URL', async () => {
            const upload = openUploadPage({ path: '/drops' });

            await upload.filterByStatus('Active');

            expect(upload.sharesShown()).toEqual(['Note · 15:35', 'report.pdf', 'For the auditor']);
            expect(new URL(upload.url()).searchParams.get('shared_status')).toBe('active');

            await upload.searchShares('report');
            expect(upload.sharesShown()).toEqual(['report.pdf']);

            await upload.filterByStatus('Expired');
            expect(upload.sharesShown()).toEqual([]);
            expect(screen.getByText('No drops match this search.')).toBeVisible();
        });

        it('starts from the status in the URL, and ignores one that isn\'t a status', () => {
            expect(openUploadPage({ path: '/drops?shared_status=expired' }).sharesShown()).toEqual(['old.txt']);
            expect(openUploadPage({ path: '/drops?shared_status=nonsense' }).sharesShown()).toHaveLength(6);
        });
    });

    describe('dropzone list', () => {
        it('shows each dropzone\'s state and times in a row', () => {
            openUploadPage({ path: '/dropzones' });

            const zone = within(screen.getByRole('row', { name: 'Tax documents' }));
            expect(zone.getByText('Awaiting submission')).toBeVisible();
            expect(zone.getByText('2 days ago')).toHaveAttribute('title', 'Jan 5, 2025, 06:00 EST');
            expect(zone.getByText('No expiry')).toBeVisible();
            expect(zone.queryByRole('button', { name: 'Collect' })).toBeNull();
            expect(screen.getByText(/^A request link is shown only once/)).toBeVisible();
        });

        it('Collect on a dropzone with a submission leads to its collect page', async () => {
            const upload = openUploadPage({ path: '/dropzones', dropzone: 'ready' });

            await upload.collectDropzone('Tax documents');

            expect(upload.navigatedTo()).toEqual(['/dropzones/00000000-0000-4000-8000-0000000000d1/collect']);
        });

        it('lists a new dropzone first, without a reload', async () => {
            const upload = openUploadPage({ path: '/dropzones/new' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.createDropzone();

            await upload.chooseView('dropzone_list');

            expect(upload.dropzonesShown()).toHaveLength(2);
            expect(upload.dropzonesShown()[1]).toBe('Tax documents');
        });

        it('lists a new dropzone by the memo that was sent, not one typed since', async () => {
            const upload = openUploadPage({ path: '/dropzones/new' });
            await upload.enterDropzonePassword({ strength: 'strong' });
            await upload.setDropzoneOptions({ memo: 'Signed contract' });
            await upload.createDropzone({ meanwhile: () => upload.setDropzoneOptions({ memo: 'Payslips' }) });

            await upload.chooseView('dropzone_list');

            expect(upload.dropzonesShown()).toEqual(['Signed contract', 'Tax documents']);
        });

        it('searches and filters, kept in the URL apart from the drop list\'s', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.searchShares('tax');
            expect(upload.dropzonesShown()).toEqual(['Tax documents']);
            expect(new URL(upload.url()).search).toBe('?zone_search=tax');

            await upload.filterByStatus('Collected');
            expect(upload.dropzonesShown()).toEqual([]);
            expect(screen.getByText('No dropzones match this search.')).toBeVisible();
        });

        it('deleting the last dropzone leaves the empty list\'s way to a new one', async () => {
            const upload = openUploadPage({ path: '/dropzones' });

            await upload.deleteDropzone('Tax documents', { confirm: true });

            expect(screen.getByText('No dropzones yet.')).toBeVisible();
            expect(screen.queryByRole('table')).toBeNull();
            expect(upload.countOn('dropzone_list')).toBe('0');
        });
    });
});
