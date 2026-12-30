# Polish glossary and style guide

The Polish words for Buzzdrop's concepts, and the rules every Polish string follows. The concepts themselves are defined in [`CONTEXT.md`](../../CONTEXT.md); this file only says how each is written in Polish. Decided in [#264](https://github.com/buzzdrop/buzzdrop/issues/264).

When a string needs a concept listed here, use this word, even where a synonym would read slightly better. Words under _Avoid_ are not used for that concept.

## Terms

### Drops

| English | Polish | Notes | _Avoid_ |
|---|---|---|---|
| Drop | **przesyłka** (f.; przesyłki, przesyłkę, o przesyłce) | Covers both a file and a note. | paczka, drop, zrzut, sekret |
| Note | **notatka** (f.) | A drop holding text. | wiadomość, tajna notatka |
| Drop link | **link** (m.); in full **link do przesyłki** | | odnośnik, adres URL |
| Memo | **dopisek** (m.; dopisku) | Say it isn't encrypted wherever it's entered: „Widzisz go tylko ty. Nie jest szyfrowany." | notatka, notatka prywatna |
| One-time | **jednorazowy / jednorazowa** | „jednorazowy link", „przesyłka jednorazowa" | samozniszczalny, ulotny |
| One-click link | **link z hasłem** | The drop link with the password in its fragment. | link jednym kliknięciem |
| Expiry | **termin ważności**; verb **wygasa**; state **wygasła** | Field label: „Termin ważności (opcjonalnie)" | data wygaśnięcia, ważność do |
| Drop list | **lista przesyłek** | Its tab reads „Twoje przesyłki". | historia, panel, skrzynka |

### Actions

| English | Polish | _Avoid_ |
|---|---|---|
| Send | **Wyślij** | prześlij (also means "forward"), udostępnij (suggests a lasting share) |
| Open | **Otwórz** | odblokuj, odbierz |
| Download | **Pobierz** | ściągnij |
| Delete | **Usuń** | anuluj, skasuj |
| Copy | **Skopiuj**; done: **Skopiowano** | kopiuj |
| Generate | **Wygeneruj** | generuj, stwórz |

### People

| English | Polish | _Avoid_ |
|---|---|---|
| Sender | **nadawca** | wysyłający, przesyłający |
| Recipient | **odbiorca** | pobierający, adresat |
| User | **użytkownik** | członek, klient |
| API token | **token API** | klucz API |

### Dropzones

| English | Polish | Notes | _Avoid_ |
|---|---|---|---|
| Dropzone | **skrytka** (f.; skrytki, skrytkę, do skrytki) | A one-time box others leave a secret in. | strefa zrzutu, dropzone, skrzynka |
| Requester | **zamawiający** | The user who creates a dropzone. | nadawca, właściciel |
| Responder | **odpowiadający** | Whoever opens a request link and submits. | nadawca, odbiorca |
| Request link | **link do skrytki** | | link żądania, odnośnik |
| Submission | **zgłoszenie** (n.) | What a responder submits. | przesyłka (a submission is not a drop), wpłata |
| Submit | **Złóż**; done: **Złożono** | | wyślij, prześlij |
| Collect | **Odbierz**; done: **Odebrano** | | pobierz, otwórz |
| Dropzone password | **hasło do skrytki** | | hasło skrytki, klucz |
| Dropzone list | **lista skrytek** | Its tab reads „Twoje skrytki". | historia, panel, skrzynka |

### Passwords

| English | Polish | _Avoid_ |
|---|---|---|
| Password | **hasło** | kod, PIN, klucz |
| Passphrase | **hasło ze słów** („Wygeneruj hasło ze słów") | fraza hasła, passphrase |

### States of a drop

Status labels agree with *przesyłka*, so they are feminine.

| English | Polish | Notes |
|---|---|---|
| Active | **Aktywna** | |
| Opened | **Otwarta** | |
| Decrypted | **Odszyfrowana** | |
| Reported as failed | **Zgłoszona jako nieudana** | Downloaded but not decrypted: „przesyłkę otwarto, ale nie udało się jej odszyfrować". |
| Locked | **Zablokowana** | In everyday Polish a block can be lifted; this one can't. Wherever the copy explains a lock, say so: „Przesyłka zablokowana na stałe". |
| Expired | **Wygasła** | |
| Deleted | **Usunięta** | |
| Dead link | „**Pod tym linkiem nie ma przesyłki**" („…nie ma skrytki" for a request link) | For anyone without a right to know. True whether or not a drop ever existed: never „już nie ma", „nie znaleziono" or „niedostępna". The sender and the requester are told their own drop's or dropzone's state instead. |

### Product

**Buzzdrop** inflects as a masculine noun: Buzzdropa, Buzzdropowi, Buzzdropem, w Buzzdropie („Przejdź do Buzzdropa", never „do Buzzdrop").

### Tone

Plain, direct Polish (#462). No hive or bee metaphors and no calques of the English wordplay: „Zaloguj się", not „Wejdź do ula"; „Plik gotowy", not „Plik jest w ulu"; „przesyłka zniknie na zawsze", not „zrobi BZZT". The English copy may keep its puns; the Polish says what happens. A term from the tables above stays even where it reads formal: change the sentence around it, not the term.

## Style

### Register

- Address the reader with **ty**, in lowercase (twoje, ciebie, tobie), never the capitalized letter-writing *Ty* or *Pan/Pani*.
- Buttons and calls to action are imperatives in the second person singular: „Wyślij", „Skopiuj link".
- Where *ty* reads forced (status messages, errors, confirmations), use an impersonal form: „Skopiowano link", „Przesyłkę usunięto".

### No gendered forms

Polish past tense shows gender. Never use a gendered form for the reader, the sender or the recipient:

- Not „Skopiowałeś/aś", „Wysłałeś", but **„Skopiowano"**, **„Przesyłkę wysłano"**, or a noun or present tense: „Link skopiowany", „Masz jedną próbę".
- *Nadawca* and *odbiorca* are grammatically masculine nouns; that's fine. Verbs about them avoid the past tense: „Odbiorca ma jedną próbę", but not „Odbiorca otworzył", rather **„Przesyłkę otwarto"**.

### Typography

- Quotation marks: **„…"**, never "…".
- Dashes: a spaced en dash **( – )** where English uses an em dash (—).
- **One-letter words at a line end** (a, i, o, u, w, z): Polish typesetting keeps them off the end of a line. Don't type a non-breaking space into translations: the server adds one automatically after every standalone one-letter word in Polish strings.
