# Buzzdrop

Buzzdrop lets a sender share one file or one note that the recipient can open exactly once, after proving a password. This is its glossary: the words the product, its copy and its translations use for each concept.

## Language

### Drops

**Drop**:
One file or one note, encrypted in the sender's browser and shared to be opened once.
_Avoid_: share (as a noun), file (when a note is included), upload, secret

**Note**:
A drop that holds text instead of a file.
_Avoid_: secret note, text note, message

**Drop link**:
The one URL that names a drop. On its own it opens nothing.
_Avoid_: share link, download link, URL

**Memo**:
A short reminder the sender attaches to a drop, seen only in the sender's own list. Unlike the drop, it isn't encrypted.
_Avoid_: private note, note

**One-time**:
The property that a drop opens once and never again.
_Avoid_: self-destructing

**Expiry**:
The optional moment after which a drop that hasn't been opened is deleted. A drop _expires_.
_Avoid_: expiration, TTL, deadline

**Drop list**:
All of a sender's drops, each with its state. Only the sender sees it.
_Avoid_: dashboard, history, inbox

### Dropzones

**Dropzone**:
A user's one-time invitation to receive one drop. The inverse of a drop: the account holder _collects_, the anonymous visitor _submits_.
_Avoid_: inbox, request, reverse drop

**Requester**:
The user who creates a dropzone.
_Avoid_: sender (the requester sends nothing), owner

**Responder**:
Whoever opens a request link and submits a file or note to the dropzone. A responder has no account.
_Avoid_: sender, uploader, recipient

**Request link**:
The one-time URL a responder opens. The analogue of a drop link, direction reversed.
_Avoid_: share link, submit link, URL

**Submission**:
What a responder submits — one file or one note, encrypted in their browser.
_Avoid_: drop (the submission becomes the requester's, but it is not a drop), upload

**Submit**:
What a responder does with a submission.
_Avoid_: upload, send, drop (as a verb)

**Collect**:
What a requester does to a submission: prove the dropzone password and receive it, once.
_Avoid_: download, open, claim

**Dropzone password**:
A kind of _password_, for the reversed flow — the requester sets it at creation and it gates collection. Same role as a drop's password, set by the receiving side rather than the sending one.
_Avoid_: passphrase (as a synonym), zone key

**Dropzone list**:
All of a requester's dropzones, each with its state. Only the requester sees it.
_Avoid_: dashboard, history, inbox

### Actions

**Send**:
What a sender does to create a drop and get its drop link.
_Avoid_: upload, share, drop (as a verb)

**Open**:
What a recipient does to a drop: prove the password and receive it, once.
_Avoid_: unlock, claim, release

**Download**:
Save an opened drop's file to the recipient's device.
_Avoid_: export, fetch

**Delete**:
What a sender does to remove a drop before or after it is opened.
_Avoid_: revoke, cancel, burn

### People

**Sender**:
The account holder who creates a drop.
_Avoid_: uploader, owner, user (for this role)

**Recipient**:
Whoever opens a drop link. A recipient has no account.
_Avoid_: receiver, downloader, viewer

**User**:
An account on a Buzzdrop server, which may hold API tokens.
_Avoid_: member, customer

**API token**:
A secret that lets a user's scripts and the CLI act as that user.
_Avoid_: API key, access key

### Passwords

**Password**:
The secret the sender sets for a drop and the recipient must prove to open it.
_Avoid_: passphrase (as a synonym), PIN, key

**Passphrase**:
A password made of generated words. A kind of password, never a synonym for it.
_Avoid_: password phrase

### States of a drop

**Active**:
Created and not yet opened.
_Avoid_: pending, live

**Opened**:
The recipient proved the password and the drop was downloaded to their browser.
_Avoid_: downloaded, claimed, released

**Decrypted**:
The recipient's browser confirmed it decrypted the drop.
_Avoid_: read, viewed

**Reported as failed**:
The recipient's browser downloaded the drop but couldn't decrypt it, because it arrived damaged or incomplete. The drop can't be opened again, so the sender has to send it again.
_Avoid_: corrupted, broken, error

**Locked**:
Too many wrong passwords were tried. The drop can never be opened.
_Avoid_: burned, locked out, destroyed

**Expired**:
The drop's expiry passed before it was opened.
_Avoid_: timed out

**Deleted**:
The sender removed the drop.
_Avoid_: revoked, cancelled

**Dead link**:
A drop link or request link that opens nothing — because its drop was opened, expired, locked or deleted, or because it never existed. Whoever has no right to know which is told one thing for all of these, worded to be true in every case: there is nothing at this link. It never says that something was there, nor why it isn't. The sender about their own drop, and the requester about their own dropzone, are told its state instead.
_Avoid_: gone, no longer, already (each implies something was there), not found, unavailable

### Product

**Buzzdrop**:
The product's name, always spelled with one capital.
_Avoid_: BuzzDrop, Buzz Drop

### Self-hosting

**Try it**:
The way to start Buzzdrop for free from a hosting platform's deploy button, without setting up a server. The button does as much as the host allows; the deployer may still set a few values in the host's dashboard. It makes an ephemeral instance.
_Avoid_: trial, free trial, demo

**Run it**:
The way to keep Buzzdrop long-term on a server of one's own, with its data kept across restarts.
_Avoid_: production install, paid tier

**Ephemeral instance**:
A Buzzdrop started from a Try it button. It keeps no data across restarts, so its drops may vanish whenever the host restarts it or puts it to sleep.
_Avoid_: trial, trial instance, demo instance, test instance

**Host trial**:
A hosting platform's own time- or credit-limited plan, such as Railway's 30-day trial. Buzzdrop itself is open source and has no trial: "trial" only ever names a host's plan.
_Avoid_: Buzzdrop trial, trial (for an instance)

**Version**:
A numbered Buzzdrop image a self-hoster can pin, such as `0.4.2`, cut by hand from a `vX.Y.Z` tag. Each one has a GitHub Release, but "Release" names only that GitHub page.
_Avoid_: release (for what a self-hoster runs), build
