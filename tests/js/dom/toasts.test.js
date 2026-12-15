import { within } from '@testing-library/dom';
import { describe, expect, it } from 'vitest';
import { LEAVE_MS } from '../../../static/js/features/toasts/index.js';
import { openToastsPage, screen } from '../support/pages/toasts.js';

const LOGGED_IN = 'Logged in successfully';
const NO_DROP = "There's no such drop";
// A closed toast fades for LEAVE_MS more before it goes, so a timeout shows
// in when the toast goes: LEAVE_MS after it, and not a millisecond sooner.

const region = () => screen.queryByRole('region', { name: 'Notifications' });
const shown = (/** @type {string} */ message) => screen.queryByText(message);
const closeButton = () => screen.getByRole('button', { name: 'Close notification' });

describe('flash toasts', () => {
    it('show the flash in a labelled region, with a close button', () => {
        openToastsPage();

        expect(region()).toBeVisible();
        expect(within(/** @type {HTMLElement} */ (region())).getByRole('status')).toHaveTextContent(LOGGED_IN);
        expect(closeButton()).toBeVisible();
    });

    it('an error is an alert', () => {
        openToastsPage({ flashed: [{ kind: 'error', message: NO_DROP }] });

        expect(within(/** @type {HTMLElement} */ (region())).getByRole('alert')).toHaveTextContent(NO_DROP);
    });

    it('the toasts sit outside the page content', () => {
        openToastsPage();

        expect(within(screen.getByRole('main')).queryByText(LOGGED_IN)).toBeNull();
    });

    it('closes on its own once the time the server gave it is up, and the region with it', () => {
        const toasts = openToastsPage();

        toasts.wait(toasts.timeoutOf(LOGGED_IN) - 1 + LEAVE_MS);
        expect(shown(LOGGED_IN)).toBeVisible();

        toasts.wait(1);
        expect(shown(LOGGED_IN)).toBeNull();
        expect(region()).toBeNull();
    });

    it('an error stays for the longer time the server gives it', () => {
        const toasts = openToastsPage({ flashed: [{ kind: 'error', message: NO_DROP }] });

        toasts.wait(toasts.timeoutOf(NO_DROP) - 1 + LEAVE_MS);
        expect(shown(NO_DROP)).toBeVisible();

        toasts.wait(1);
        expect(shown(NO_DROP)).toBeNull();
    });

    it('the close button closes it at once, after its fade', async () => {
        const toasts = openToastsPage();

        await toasts.close(LOGGED_IN);
        toasts.wait(LEAVE_MS - 1);
        expect(shown(LOGGED_IN)).toBeVisible(); // fading

        toasts.wait(1);
        expect(shown(LOGGED_IN)).toBeNull();
        expect(region()).toBeNull();
    });

    it('the ring around the close button runs down while the countdown runs', () => {
        const toasts = openToastsPage();

        expect(toasts.countdown(LOGGED_IN)).toEqual({ left: 1, running: true });
    });

    describe('pausing', () => {
        it('the pointer on the toast holds it, and the ring shows the time left', async () => {
            const toasts = openToastsPage();
            toasts.wait(2000);

            await toasts.pointAt(LOGGED_IN);
            toasts.wait(60_000);

            expect(shown(LOGGED_IN)).toBeVisible();
            const timeout = toasts.timeoutOf(LOGGED_IN);
            expect(toasts.countdown(LOGGED_IN)).toEqual({ left: (timeout - 2000) / timeout, running: false });
        });

        it('moving the pointer away resumes from where it stopped, not from the start', async () => {
            const toasts = openToastsPage();
            toasts.wait(2000);
            await toasts.pointAt(LOGGED_IN);
            toasts.wait(10_000);

            await toasts.pointAway(LOGGED_IN);
            expect(toasts.countdown(LOGGED_IN).running).toBe(true);
            toasts.wait(toasts.timeoutOf(LOGGED_IN) - 2000 - 1 + LEAVE_MS);
            expect(shown(LOGGED_IN)).toBeVisible();

            toasts.wait(1);
            expect(shown(LOGGED_IN)).toBeNull();
        });

        it('focus on the close button holds it until focus leaves', async () => {
            const toasts = openToastsPage();
            toasts.wait(1000);

            await toasts.tabToClose(LOGGED_IN);
            toasts.wait(60_000);
            expect(shown(LOGGED_IN)).toBeVisible();

            await toasts.press('Tab');
            toasts.wait(toasts.timeoutOf(LOGGED_IN) - 1000 - 1 + LEAVE_MS);
            expect(shown(LOGGED_IN)).toBeVisible();

            toasts.wait(1);
            expect(shown(LOGGED_IN)).toBeNull();
        });

        it('the pointer leaving keeps it held while focus is still in it', async () => {
            const toasts = openToastsPage();
            await toasts.pointAt(LOGGED_IN);
            await toasts.tabToClose(LOGGED_IN);

            await toasts.pointAway(LOGGED_IN);
            toasts.wait(60_000);

            expect(shown(LOGGED_IN)).toBeVisible();
        });

        it('a hidden tab holds it, and coming back resumes it', () => {
            const toasts = openToastsPage();
            toasts.wait(1000);

            toasts.leaveTab();
            toasts.wait(60_000);
            expect(shown(LOGGED_IN)).toBeVisible();

            toasts.returnToTab();
            toasts.wait(toasts.timeoutOf(LOGGED_IN) - 1000 - 1 + LEAVE_MS);
            expect(shown(LOGGED_IN)).toBeVisible();

            toasts.wait(1);
            expect(shown(LOGGED_IN)).toBeNull();
        });

        it('a page opened in a background tab starts counting once it is seen', () => {
            const toasts = openToastsPage({ tabHidden: true });
            toasts.wait(60_000);
            expect(shown(LOGGED_IN)).toBeVisible();

            toasts.returnToTab();
            toasts.wait(toasts.timeoutOf(LOGGED_IN) - 1 + LEAVE_MS);
            expect(shown(LOGGED_IN)).toBeVisible();

            toasts.wait(1);
            expect(shown(LOGGED_IN)).toBeNull();
        });
    });

    describe('from the keyboard', () => {
        it('Escape closes the toast focus is in', async () => {
            const toasts = openToastsPage();
            await toasts.tabToClose(LOGGED_IN);

            await toasts.press('Escape');
            toasts.wait(LEAVE_MS);

            expect(shown(LOGGED_IN)).toBeNull();
        });

        it('closing one moves focus to the next toast\'s close button', async () => {
            const toasts = openToastsPage({
                flashed: [
                    { kind: 'success', message: 'Drop deleted' },
                    { kind: 'error', message: 'Invalid request' },
                ],
            });
            const second = screen.getAllByRole('button', { name: 'Close notification' })[1];
            await toasts.tabToClose('Drop deleted');

            await toasts.press('Enter');

            expect(second).toHaveFocus();
            toasts.wait(LEAVE_MS);
            expect(shown('Drop deleted')).toBeNull();
            expect(shown('Invalid request')).toBeVisible();
        });

        it('closing the last one moves focus to the page content', async () => {
            const toasts = openToastsPage();
            await toasts.tabToClose(LOGGED_IN);

            await toasts.press('Enter');
            toasts.wait(LEAVE_MS);

            expect(screen.getByRole('main')).toHaveFocus();
        });
    });
});
