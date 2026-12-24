HOTS Mail v1.1
==============

A fast, lightweight and private email client for Windows.
Part of the HOTS Tools family. Free and open-source, released under GPLv3.


OVERVIEW
--------
HOTS Mail connects to Gmail, Outlook or any IMAP/SMTP mailbox and shows all
your accounts in one inbox, with mail from people first. Your mail is kept on
your own computer, so it opens instantly, and it travels only between your
computer and your mail provider. No account with us, no cloud, no telemetry,
no ads.

Requires Windows 10 or Windows 11 (64-bit). Administrator rights are not
needed.


WHAT'S NEW IN 1.1
-----------------
- Safer mail: saved attachments are marked as downloaded from the internet,
  misleading file names are cleaned up, and damaged messages no longer break
  loading.
- Weather page: a new Weather tab with the forecast for up to 4 places, 14 days
  ahead, with hours and details for each day.
- Privacy policy: the full policy is now at hotstools.com/mail/privacy/. It is
  linked from the About window (new "Privacy" button) and from the Google
  sign-in screen, which also states that HOTS Mail follows the Google API
  Services User Data Policy, including the Limited Use requirements.
- Spell checking: HOTS Mail now uses the Windows spell checker when Windows
  has the language, so writing takes far less memory and the dictionary no
  longer has to load. Other languages still use the built-in dictionaries.
  Languages you add in Windows appear in Options by themselves.
- About window: the footer text wraps on narrow windows instead of pushing the
  buttons out.
- Documentation: the Privacy section now describes the Google contacts sync
  accurately (sender photos about every 12 hours; full details only on "Import
  from Google") and the weather lookups.


SIGNING IN TO GMAIL
-------------------
HOTS Mail reads your Gmail over IMAP, which needs Google's "mail" permission.
Google treats it as restricted and checks every app that asks for it before
the app is shown to everyone. HOTS Mail is a free, independent project and
that check is still in progress, so for now Google shows a warning when you
sign in. Nothing is wrong with the program. Pick one of two ways. For now the app password is the easier one.

Option 1 - App password (recommended for now: works for everyone, no waiting)
1. In your Google account turn on 2-Step Verification (Security -> 2-Step
   Verification). Then open myaccount.google.com/apppasswords (Google may ask
   you to sign in again), type the name HOTS Mail and click Create. Google
   shows the 16 characters once, so copy them right away.
2. In HOTS Mail: Add account -> Gmail, enter your address and paste the 16
   characters as the password. The form has a link, "Create a Gmail app
   password", that takes you to the right page.

If Google does not offer App passwords, your account may not allow them (for
example Advanced Protection, 2-Step Verification with security keys only, or a
work or school account where the administrator turned them off). Use Option 2
then.

An app password gives access to your mail only, and you can revoke it any time
in your Google account.

Option 2 - Sign in with Google (no password to type; the program never sees
your Google password)
1. Add account -> Gmail -> Sign in with Google. Your browser opens.
2. Choose your Google account. Google shows "Google hasn't verified this app"
   (or "This app is in testing"). Click Continue, or Advanced -> Go to HOTS
   Mail (unsafe).
3. Tick the permissions, click Continue and go back to the program.

Limits while the app is unverified: Google lets an unverified app serve 100
people in total. While it is in testing mode only addresses on the test list
can sign in. If Google says "Access blocked" or "has not completed the Google
verification process", send your Gmail address to hots.support@gmail.com and I
will add you. In testing mode Google also ends the sign-in after 7 days, so
you will be asked to sign in again about once a week.

"Import from Google" (contacts) needs Option 2. Outlook, Hotmail and Live
accounts sign in with Microsoft and do not need any of this.

This section will go away once Google approves the app.


PRIVACY
-------
The program connects only to these places:

- Your mail provider (IMAP/SMTP) - always, that is the point.
- Google or Microsoft, in your browser - when you add such an account.
- Google - the profile picture once at Google sign-in; the e-mail addresses and
  photos of your contacts about every 12 hours, to show sender photos; names,
  phone numbers and organisations only when you press "Import from Google".
- GitHub Releases and hotstools.com - the update check on startup (switch it
  off in Options -> Updates).
- DuckDuckGo (default) or Google - sender logos. Only the sender's domain name
  is sent. On by default; switch it off or change the source in Options.
- Open-Meteo - the weather on the Home page and the Weather page. The place you
  type is sent to find it, then its location for the forecast. On by default,
  for Santorini until you choose your own city; switch it off in Options,
  which also hides the Weather page.
- GitHub (wooorm/dictionaries) - only when you add a spell-check language.
- The sender's server - only for remote pictures in a mail, and only when you
  allow them.

The full privacy policy, including how the program uses data from your Google
account: https://hotstools.com/mail/privacy/

Remote images are blocked by default. Even when you allow images, tracking
pixels (hidden images that report that you opened a mail) stay blocked,
unless you turn that off.

Your mail is stored in a local database per account in
%APPDATA%\HOTS Mail\. In Options -> Mail account you see how much space each
account takes, "Free up space" deletes the downloaded texts and pictures, and
"Delete mail stored on this computer" clears everything of that account. Mail
on the server is never touched by these.


SECURITY
--------
- Google and Microsoft sign-in runs in your browser (OAuth with PKCE); the
  program never sees your Google or Microsoft password.
- Passwords and sign-in tokens are kept in the Windows Credential Manager.
- Connections to mail servers are encrypted (TLS) with certificate checking.
- Optional password at startup (stored only as a salted PBKDF2-SHA256 hash).
  When the program starts in the tray it stays locked until you open it and
  enter the password; until then notifications show no sender, subject or
  login codes.
- HTML mail is shown in an isolated view: JavaScript, plugins and file access
  are off, and a strict policy lets a mail load nothing on its own.
- Link check before you open a link: it warns about bare IP addresses, plain
  http, link shorteners, look-alike domains, "user@" tricks and a shown address
  that differs from the real destination.
- Sender verification: shows whether your own mail server could confirm that
  the mail comes from the domain in From (DMARC or DKIM).
- Warnings on suspicious mail: a mail with no sender address, or from a sender
  that could not be verified whose replies go to another domain, gets a red
  warning line.
- Updates are checked against the SHA-256 hash published on GitHub.

What it does NOT do:
- The local mail database is NOT encrypted. Anyone who can read your Windows
  files can read it. Use a Windows password and, ideally, BitLocker. The
  startup password locks the program, not the files.
- Allowing remote images tells the sender that you opened the mail.
- The program has not been independently audited. The source is open.


MAIN FEATURES
-------------
- Many accounts, one combined inbox; Google and Microsoft sign-in, or any
  IMAP/SMTP. Server settings are filled in for Gmail, Outlook/Hotmail/Live,
  iCloud, Yahoo, AOL, GMX, Zoho, Fastmail, WP, O2, Interia and Onet
- New mail arrives at once (IMAP IDLE); what you have read is stored locally
- People first, newsletters and notifications apart, easy unsubscribe. A wrong
  guess is easy to fix: right-click a mail -> Sender category...
- Block sender (right-click): the selected mail and every new mail from that
  address go to Spam on the server, without a notification. Manage the list
  in Options -> Blocked senders
- Focus mode (also at set hours): only mail from people gets through
- Search (also is:unread, has:attachment, from:, after:, before:) with the
  number of results and a hint when other folders match too, snooze, stars,
  folders and bulk actions; long folders are shown in pages of 200
- Drafts, attachments, undo send and spell checking
- Contacts, also from Google; .eml files open in their own window; can be your
  default mail program for mailto: links
- Notifications, sounds and quiet hours; they do not pop up over a game or a
  presentation. Tray icon, taskbar badge, start with Windows (straight into
  the tray)
- Home page with a saying for the day, wallpapers and optional weather
- Weather page: up to 4 places, 14-day forecast
- Dark and Light themes, accent colors
- Available in 5 languages: English, Polish, French, German, Spanish


KEYBOARD SHORTCUTS
------------------
Single-key shortcuts do not work while you are typing in a text field (for
example in the search box).

Mailbox (list and reader)
  E                       Archive selected
  # (Shift+3) or Delete   Delete selected (to Trash)
  S                       Star / unstar
  U                       Mark read / unread
  Z                       Snooze menu
  J / K                   Next / previous message
  X                       Add or remove the current row from the selection
  N                       Next unread message
  T                       Start "Review one by one"
  Ctrl+R                  Reply
  Ctrl+Shift+R            Reply to all
  Ctrl+Shift+F            Forward

Mailbox and Home page
  Ctrl+N                  New message
  F5                      Synchronize now
  Ctrl+F                  Search

Composer
  Ctrl+Enter              Send (with "undo send" on, pressing it a second time
                          cancels the sending)
  Ctrl+B / Ctrl+I / Ctrl+U   Bold / italic / underline
  Ctrl+K                  Insert a link

Whole program
  F11                     Full screen
  Alt+Left, Back key, mouse Back button   Go back to the previous page
  Delete in the contact list   Delete the selected contact
  Esc in the tray menu    Close the menu


DISCLAIMER
----------
HOTS Mail is provided in good faith but without any warranty. The author is
not responsible for any damage, data loss, lost or undelivered mail, or other
consequences resulting from the use of this application. Deleting, moving and
archiving mail changes your mailbox on the server - check important things
yourself. You use this software at your own risk.

HOTS Mail is an independent project. Google, Gmail, Microsoft, Outlook and the
other services it can connect to are trademarks of their owners and are not
affiliated with it.


BUG REPORTS
-----------
Found a bug? In the app open About -> Copy diagnostics and paste the result
into your report (github.com/darsono6/HOTS-Mail/issues or email). It contains
the app and Windows version and the end of the error log; your user name and
computer name are replaced. The log may include names of servers or domains
mentioned in error messages - you can review it before pasting. The full log
is %APPDATA%\HOTS Mail\error.log.

Security issue? Please report it privately by email, not as a public issue.


SUPPORT
-------
If HOTS Mail saves you time, or you'd simply like to say thanks:

  Ko-fi:   ko-fi.com/darsono
  PayPal:  paypal.me/darsonodark
  Email:   hots.support@gmail.com
  www:     hotstools.com

No registration required. Any amount is appreciated.


LICENSE
-------
GNU General Public License v3.0
(c) 2026 Darsono
