<div align="center">

<img src="assets/banner.png" alt="HOTS Mail" width="600"/>

**A fast, lightweight and private email client for Windows. All your accounts in one inbox, people first. Free, no ads, no account.**

[![License: GPLv3](https://img.shields.io/badge/License-GPLv3-blue.svg)](https://www.gnu.org/licenses/gpl-3.0)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20%2864--bit%29-0078D4?logo=windows)](https://github.com/darsono6/HOTS-Mail/releases/latest)
[![Language](https://img.shields.io/badge/Language-EN%20%7C%20PL%20%7C%20FR%20%7C%20DE%20%7C%20ES-brightgreen)](#languages)

### [Download for Windows - free](https://github.com/darsono6/HOTS-Mail/releases/latest)

*No account with us, no subscription, no ads. Details at **[hotstools.com/mail](https://hotstools.com/mail/)**.*

<img src="assets/screenshot_main.webp" alt="HOTS Mail - the home page" width="650"/>

</div>

---

## What is it?

A mail program for Gmail, Outlook or any IMAP/SMTP mailbox. Your mail is kept on your own computer, so it opens instantly, and it travels only between your computer and your mail provider. There is no HOTS server in between: no account, no cloud, no telemetry, no ads.

---

## Screenshots

<table>
<tr>
<td align="center"><a href="assets/screenshot_inbox.webp"><img src="assets/screenshot_inbox.webp" alt="HOTS Mail - the inbox with the reader" width="400"/></a><br/><sub>Inbox and reader</sub></td>
<td align="center"><a href="assets/screenshot_contacts.webp"><img src="assets/screenshot_contacts.webp" alt="HOTS Mail - contacts" width="400"/></a><br/><sub>Contacts</sub></td>
</tr>
<tr>
<td align="center"><a href="assets/screenshot_options.webp"><img src="assets/screenshot_options.webp" alt="HOTS Mail - options" width="400"/></a><br/><sub>Options</sub></td>
<td align="center"><a href="assets/weather_page.png"><img src="assets/weather_page.png" alt="HOTS Mail - the weather page" width="400"/></a><br/><sub>weather page</sub></td>
</tr>
</table>

---

## What's new in 1.1

- **Safer mail.** Saved attachments are marked as downloaded from the internet, misleading file names are cleaned up, and damaged messages no longer break loading.
- **Weather page.** A new **Weather** tab with the forecast for up to 4 places, 14 days ahead, with hours and details for each day.
- **Privacy policy.** The full policy is now at [hotstools.com/mail/privacy](https://hotstools.com/mail/privacy/). It is linked from the **About** window (new *Privacy* button) and from the Google sign-in screen, which also states that HOTS Mail follows the Google API Services User Data Policy, including the Limited Use requirements.
- **Spell checking.** HOTS Mail now uses the Windows spell checker when Windows has the language, so writing takes far less memory and the dictionary no longer has to load. Other languages still use the built-in dictionaries. Languages you add in Windows appear in **Options** by themselves.
- **About window.** The footer text wraps on narrow windows instead of pushing the buttons out.
- **Documentation.** The Privacy section now describes the Google contacts sync accurately (sender photos about every 12 hours; full details only on *Import from Google*) and the weather lookups.

---

## Privacy

**What the program connects to** (and nothing else):

| What | Where | When |
|------|-------|------|
| Your mail | your own mail provider (IMAP/SMTP) | always, that is the point |
| Sign-in | Google or Microsoft, in your browser | when you add such an account |
| Google profile picture | Google | once, at Google sign-in |
| Google contacts | Google (People API) | the e-mail addresses and photos of your contacts about every 12 hours, to show sender photos. Names, phone numbers and organisations only when you press *Import from Google* |
| Update check | GitHub Releases and hotstools.com | on startup. Switch off in **Options → Updates** |
| Sender logos | DuckDuckGo (default) or Google. **Only the sender's domain name** is sent | on by default. Pick the source or switch off in Options |
| Weather | Open-Meteo. The place you type is sent to find it, then its location for the forecast (Santorini until you change it) | on by default; switch it off in Options (this also hides the Weather page) |
| Dictionaries | GitHub (wooorm/dictionaries) | only when you add a spell-check language |
| Remote pictures in a mail | the sender's server | only when you allow it |

The full privacy policy, including how the program uses data from your Google account, is at **[hotstools.com/mail/privacy](https://hotstools.com/mail/privacy/)**.

**Remote images and trackers**
- Remote images are **blocked by default**. You allow them once for one mail, or always.
- Even when images are allowed, **tracking pixels** (hidden images that report that you opened a mail) stay blocked, unless you turn that off.
- Images are downloaded by the program itself, never by the mail's own code. It refuses addresses that point to your own network, and limits size and redirects.

**Your data**
- Mail is stored in a local database per account in `%APPDATA%\HOTS Mail\`.
- In **Options → Mail account** you see how much space each account takes. **Free up space** deletes the downloaded texts and pictures (the list of mails stays). **Delete mail stored on this computer** clears everything of that account. Mail on the server is never touched by these.
- Your settings and small lists (senders whose images you allowed, blocked senders, sender categories) are plain files in the same folder, so you can look at them or delete them.
- Diagnostics you copy for a bug report are anonymized (your user name and computer name are replaced).

---

## Security

**Sign-in and passwords**
- Google and Microsoft sign-in runs in your browser (OAuth with PKCE). The program never sees your Google or Microsoft password. You can revoke its access at any time in your Google or Microsoft account.
- Passwords and sign-in tokens are kept in the **Windows Credential Manager**, not in a file.
- Connections to mail servers are encrypted (TLS) with certificate checking.
- An optional **password at startup** guards the program (stored only as a salted PBKDF2-SHA256 hash). When the program starts in the tray it stays locked until you open it and enter the password; until then notifications show no sender, subject or login codes.

**Reading mail safely**
- HTML mail is shown in an isolated view with **JavaScript, plugins, file access and prefetching turned off** and a strict policy that lets a mail load nothing on its own.
- **Link check** before you open a link. It warns about: addresses that are a bare IP, plain `http`, link shorteners, look-alike domains (international characters), `user@` tricks, and a shown address that differs from where the link really goes.
- **Sender verification:** it shows whether your own mail server could confirm that the mail really comes from the domain in *From* (DMARC or DKIM).
- **Warnings on suspicious mail:** a mail with no sender address, or from a sender that could not be verified whose replies go to another domain, gets a red warning line.
- **Unsubscribe** asks you first and tells you which server the request goes to.

**Updates**
- The installer you get from the built-in update is **checked against the SHA-256 hash** published on GitHub before it is offered.

**What it does NOT do** (so you are not surprised)
- The local mail database is **not encrypted**. Anyone who can read your Windows files can read it. Use a Windows password and, ideally, BitLocker. The startup password locks the program, not the files.
- Allowing remote images tells the sender that you opened the mail.
- Sender verification is only as good as the headers your mail server adds.
- The program has **not been independently audited**. The source is open so anyone can look.

---

## Getting started

1. Download the installer from the [Releases page](https://github.com/darsono6/HOTS-Mail/releases/latest) and run it.
2. Start HOTS Mail and add an account: sign in with Google or Microsoft in your browser, or enter any IMAP/SMTP server. Server settings are filled in for Gmail, Outlook/Hotmail/Live, iCloud, Yahoo, AOL, GMX, Zoho, Fastmail, WP, O2, Interia and Onet. For Gmail see [Signing in to Gmail](#signing-in-to-gmail) below.

Needs Windows 10 or 11 (64-bit). Administrator rights are **not** needed.

**About the Windows warning:** this is a small independent project without a paid certificate, so Windows may show *"Windows protected your PC"* the first time. It does not mean anything is wrong with the file. Click **More info → Run anyway**. The whole source is in this repository if you would rather check it first.

---

## Signing in to Gmail

HOTS Mail reads your Gmail over IMAP, which needs Google's "mail" permission. Google treats that permission as **restricted** and checks every app that asks for it before the app is shown to everyone. HOTS Mail is a free, independent project and **that check is still in progress**, so for now you will see a warning when you sign in with Google. Nothing is wrong with the program; this is how Google handles apps it has not reviewed yet. Pick one of two ways. For now the app password is the easier one.

**Option 1: App password** (recommended for now: works for everyone, no waiting)
1. In your Google account turn on **2-Step Verification** (Security → 2-Step Verification). Then open [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) (Google may ask you to sign in again), type the name *HOTS Mail* and click **Create**. Google shows the 16 characters once, so copy them right away.
2. In HOTS Mail: **Add account → Gmail**, enter your address and paste the 16 characters as the password. The form has a link, *Create a Gmail app password*, that takes you to the right page.

If Google does not offer App passwords, your account may not allow them (for example Advanced Protection, 2-Step Verification with security keys only, or a work or school account where the administrator turned them off). Use Option 2 then.

An app password gives access to your mail only, and you can revoke it any time in your Google account.

**Option 2: Sign in with Google** (no password to type; the program never sees your Google password)
1. **Add account → Gmail → Sign in with Google.** Your browser opens.
2. Choose your Google account. Google shows **"Google hasn't verified this app"** (or "This app is in testing"). Click **Continue**, or **Advanced → Go to HOTS Mail (unsafe)**.
3. Tick the permissions and click **Continue**, then go back to the program.

Limits while the app is unverified: Google lets an unverified app serve **100 people in total**. While it is in testing mode, only addresses on the test list can sign in. If Google says *"Access blocked"* or *"has not completed the Google verification process"*, send your Gmail address to **hots.support@gmail.com** and I will add you. In testing mode Google also ends the sign-in after **7 days**, so you will be asked to sign in again about once a week.

*Import from Google* (contacts) needs Option 2. Outlook, Hotmail and Live accounts sign in with Microsoft and do not need any of this.

This section will go away once Google approves the app.

---

## Keyboard shortcuts

Single-key shortcuts do not work while you are typing in a text field (for example in the search box).

**Mailbox (list and reader)**

| Key | Action |
|-----|--------|
| `E` | Archive selected |
| `#` (Shift+3) or `Delete` | Delete selected (to Trash) |
| `S` | Star / unstar |
| `U` | Mark read / unread |
| `Z` | Snooze menu |
| `J` / `K` | Next / previous message |
| `X` | Add or remove the current row from the selection |
| `N` | Next unread message |
| `T` | Start "Review one by one" |
| `Ctrl+R` | Reply |
| `Ctrl+Shift+R` | Reply to all |
| `Ctrl+Shift+F` | Forward |

**Mailbox and Home page**

| Key | Action |
|-----|--------|
| `Ctrl+N` | New message |
| `F5` | Synchronize now |
| `Ctrl+F` | Search |

**Composer**

| Key | Action |
|-----|--------|
| `Ctrl+Enter` | Send (with *undo send* on, pressing it a second time cancels the sending) |
| `Ctrl+B` / `Ctrl+I` / `Ctrl+U` | Bold / italic / underline |
| `Ctrl+K` | Insert a link |

**Whole program**

| Key | Action |
|-----|--------|
| `F11` | Full screen |
| `Alt+Left`, the keyboard's Back key, the mouse's Back button | Go back to the previous page |
| `Delete` in the contact list | Delete the selected contact |
| `Esc` in the tray menu | Close the menu |

---

## Features, roughly

- **Accounts:** many accounts, one combined inbox. Google and Microsoft sign-in, or any IMAP/SMTP.
- **Fast:** new mail arrives at once (IMAP IDLE), what you have read is stored locally and opens instantly, also for newsletters with many pictures.
- **Order:** people first, newsletters and notifications apart, easy unsubscribe. A mistaken guess is easy to fix: right-click a mail → **Sender category...** moves that sender (and their earlier mail) to the category you choose. **Focus mode** (also at set hours) lets only people through.
- **Mail:** search (also `is:unread`, `has:attachment`, `from:`, `after:`, `before:`) with the number of results shown and a hint when the same search also finds mail in other folders, snooze, stars, folders, bulk actions. Long folders, also in the combined inbox, are shown in pages of 200.
- **Unwanted mail:** right-click → **Block sender** moves the selected mail to Spam and sends every new mail from that address there automatically, on the server and without a notification. The list is in **Options → Blocked senders**, where you can also unblock.
- **Writing:** drafts, attachments, undo send, spell checking. Asks before you close the program with an unsent message.
- **Contacts**, also from Google. **.eml** files open in their own window. Can be your **default mail program** for `mailto:` links.
- **Notifications:** alerts, sounds, quiet hours. They do not pop up over a game or a presentation. Tray icon, taskbar badge, start with Windows (straight into the tray).
- **Home page:** unread mail at a glance, a saying for the day, wallpapers (also your own), optional weather.
- **Weather page:** up to 4 places, 14-day forecast.
- Dark and Light themes, accent colors, 5 languages.

---

## Languages

English, Polski, Français, Deutsch, Español. Change in **Options → Language**.

---

## Running from source

<details>
<summary>For developers</summary>

**Requirements:** Python 3.10+ and the packages in `requirements.txt` (`PySide6`, `keyring`, `certifi`, `spylls`).

```bash
git clone https://github.com/darsono6/HOTS-Mail.git
cd HOTS-Mail
pip install -r requirements.txt
pythonw hots_mail_launcher.pyw
```

Start it through `hots_mail_launcher.pyw`. It is what guards against a second copy and hands `mailto:` links and `.eml` files to the running program.

</details>

---

## Part of HOTS Tools

HOTS Mail is one of the small, independent [HOTS Tools](https://hotstools.com) for Windows, built by one person: **[HOTS Hosts](https://github.com/darsono6/HOTS)**, **[HOTS Hosts Lite](https://github.com/darsono6/HOTS-Hosts-Lite)** and **[HOTS Uninstaller](https://github.com/darsono6/HOTS-Uninstaller)**.

---

## Third-party components

- [PySide6](https://doc.qt.io/qtforpython-6/) (Qt for Python): LGPLv3
- [certifi](https://github.com/certifi/python-certifi): MPL 2.0
- [keyring](https://github.com/jaraco/keyring) and its dependencies: MIT (pywin32-ctypes: BSD 3-Clause)
- [spylls](https://github.com/zverok/spylls): MPL 2.0
- Dictionaries: [wooorm/dictionaries](https://github.com/wooorm/dictionaries), each with its own license
- Icons: [Fluent UI System Icons](https://github.com/microsoft/fluentui-system-icons), MIT (license text in `hots_mail/icons.py`)
- Weather pictures: [Meteocons](https://meteocons.com) by Bas Milius, MIT (license text in `hots_mail/weather_icons.py`)
- Weather data: [Open-Meteo.com](https://open-meteo.com), CC BY 4.0

Full texts: [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt).

---

## Disclaimer

HOTS Mail is provided in good faith but **without any warranty**. The author is **not responsible** for any damage, data loss, lost or undelivered mail, or other consequences of using it. Deleting, moving and archiving mail changes your mailbox on the server, so check important things yourself. You use it **at your own risk**.

It is an independent project. Google, Gmail, Microsoft, Outlook and the other services it can connect to are trademarks of their owners and are not affiliated with it.

---

## Bug reports

Open an [issue](https://github.com/darsono6/HOTS-Mail/issues/new/choose). In the app, **About → Copy diagnostics** puts anonymized system and program information on the clipboard, ready to paste into the report. The log may contain names of servers or domains from error messages, so look at it first. The full log is at `%APPDATA%\HOTS Mail\error.log`.

## Security issues

Please report them privately, not as a public issue. See **[SECURITY.md](SECURITY.md)**.

---

## Support

<p align="center">
<a href="https://ko-fi.com/darsono"><img src="assets/kofi_badge_dark.png" alt="Support me on Ko-fi" width="150"/></a>
</p>

**Website:** [hotstools.com](https://hotstools.com)
**Ko-fi:** [ko-fi.com/darsono](https://ko-fi.com/darsono)
**PayPal:** [paypal.me/darsonodark](https://paypal.me/darsonodark)
**Support:** hots.support@gmail.com

---

## License

[GNU General Public License v3.0](LICENSE.txt)
© 2026 Darsono
