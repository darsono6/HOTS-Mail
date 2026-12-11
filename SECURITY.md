# Security Policy

HOTS Mail handles your email, so security reports are taken seriously. Thank you for looking.

## Supported versions

Only the **latest release** gets security fixes. Please check that the problem still happens in the
[latest version](https://github.com/darsono6/HOTS-Mail/releases/latest) before you report it.

## How to report a vulnerability

**Please do not open a public issue for a security problem.**

Use one of these instead:

1. **GitHub private report (preferred):** go to the
   [Security tab](https://github.com/darsono6/HOTS-Mail/security/advisories/new) of this repository and choose
   *Report a vulnerability*.
2. **Email:** hots.support@gmail.com. Put "HOTS Mail security" in the subject.

Please include what you can of the following:

- what the problem is and what an attacker could do with it
- the steps to reproduce it (a short mail, a link or a file that triggers it is ideal)
- the version of HOTS Mail and of Windows
- whether you have already told anyone else

**Do not send real passwords, tokens or the content of your private mail.** A made-up test account or a sample
message is enough.

## What to expect

HOTS Mail is built and maintained by one person. I aim to answer within about a week, to tell you whether I can
reproduce the problem, and to fix confirmed issues as soon as I reasonably can. If you like, I will credit you in
the release notes. Please give me a fair chance to release a fix before you publish the details.

## What is in scope

Things that put your mail, accounts or privacy at risk, for example:

- reading or sending mail, or taking over an account, without your consent
- sign-in (OAuth) and the way passwords and tokens are kept
- a mail that can run code, load a remote resource on its own, or get around the blocking of images and trackers
- the isolated view in which HTML mail is shown, and the link and attachment handling
- the built-in update (for example installing something that does not match the published hash)
- the program sending your data somewhere that is **not** listed under *Privacy* in the [README](README.md)
- a way to read another account's mail, or to get past the startup password through the program itself

## What is out of scope

- **The local mail database is not encrypted.** This is documented in the README. Protecting the files of your
  Windows account (a Windows password, BitLocker) is up to you. Reports that only say "the database is readable by
  someone who already has access to your files" are not treated as vulnerabilities.
- Problems that need administrator rights, malware already running on your computer, or physical access to an
  unlocked computer
- Weaknesses of your mail provider, of Google or Microsoft sign-in, or of the servers you connect to
- The Windows *"Windows protected your PC"* (SmartScreen) warning. The program has no paid certificate
- The *"Google hasn't verified this app"* warning at Google sign-in. Google's review of the app is still in
  progress (see *Signing in to Gmail* in the [README](README.md))
- Missing hardening that has no demonstrated effect, spam or phishing mail that the program only displays, and
  social engineering
- Vulnerabilities in third-party components (see [THIRD-PARTY-NOTICES.txt](THIRD-PARTY-NOTICES.txt)) are welcome,
  but please report them to those projects too. I will update the component once a fix exists

Thank you for helping to keep HOTS Mail and its users safe.
