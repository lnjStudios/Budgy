<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img alt="Budgy: the budget tracker you don't have to sit down for. Runs on your own machine, no account, no subscription." src="docs/assets/banner-light.svg">
  </picture>
</p>

<p align="center">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/storage-SQLite-0e8f80?style=flat-square&logo=sqlite&logoColor=white">
  <img alt="Self-hosted" src="https://img.shields.io/badge/self--hosted-no%20cloud%20account-0e8f80?style=flat-square">
  <img alt="No build step" src="https://img.shields.io/badge/front%20end-no%20build%20step-4d5866?style=flat-square">
  <img alt="Made for India" src="https://img.shields.io/badge/made%20for-%E2%82%B9%20India-eb6834?style=flat-square">
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-0e8f80?style=flat-square"></a>
</p>

**Budgets don't fail on the maths, but on discipline. Or the lack of it.** Somewhere around the 20th of the month, typing every ₹15 auto ride gets old, and the month's numbers quietly stop being true. 
<br>Budgy is built so you never have to sit down to log: do whatever takes the least effort in the moment, and Budgy does the rest.
   
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/flow-dark.svg">
    <img alt="Voice notes, texts, bill photos and payment popups wait in one Telegram chat, your AI model fills them in, you approve, and they land in Spend beside your direct entries, while your bank statement catches what you missed. Separately, your accounts and emergency fund, Zerodha and Groww, CAS statements and bond reports fill in Wealth" src="docs/assets/flow-light.svg">
  </picture>
</p>

- **Your phone asks the moment you pay.** When the bank's SMS for a UPI payment comes in, or you leave your payment app, a notification pops up. Tap it and a form opens with the amount, payee and account already filled in: pick a category, Save. A home-screen button does the same for cash, and a morning nudge asks about the commute. Nothing to open, nothing to type.
- **For everything else, just say it.** Drop a voice note, a line of text or a bill photo in Telegram: *"train 15 UPI Lite, lunch 140 thali, tiffin 60 Paytm se"*. An AI model turns it into entries (date, amount, category, account, note, who split what), learns from every fix you make, and asks when it isn't sure. Nothing lands until you approve it, or fix it, with a click.
- **Your bank checks the work.** Drop the month's statement and every row is matched against what you logged: the same, different, or missing. Verify against the bank, so nothing slips through.
- **Your brokers fill in Wealth.** Zerodha Kite and Groww sync directly (read-only). Every other broker and every mutual fund comes in through your CAS statement, and Wint's report brings in its bonds. Net worth stays current without typing a single number. Just drop the report and let Budgy handle it; all that's left is for you to verify it!

And everything else a household runs on: as many people as your family has, as many accounts as you use and as many categories as you want, what's free to spend today, fixed costs with a Pay button, goals, money lent and borrowed, any question about your spending in a few dropdowns, and encrypted backups. All on your own machine: one Python process, one SQLite file, no Docker, no build step, no telemetry, no account.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/home-dark.webp">
    <img alt="Home: free to spend today, days not logged, where the month's money went, reminders" src="docs/assets/screens/home-light.webp">
  </picture>
</p>

## Quick start

### Install it (Linux)

```bash
curl -LsSf https://raw.githubusercontent.com/lnjStudios/Budgy/main/install.sh | sh
```

No root needed. It gets [uv](https://docs.astral.sh/uv/) if you don't have it, installs Budgy for your user, puts it in your app menu (click to open, right-click to stop) and asks whether to start it at login. Run it again to update.

To remove it, run the same line ending in `| sh -s -- --uninstall`. Your data stays in `~/.local/share/budgy/`.

### Install it (Windows)

In PowerShell:

```powershell
irm https://raw.githubusercontent.com/lnjStudios/Budgy/main/install.ps1 | iex
```

The same, without an administrator: **Budgy** and **Stop Budgy** in the Start menu, and it asks whether to start at sign-in. Your data is in `%LOCALAPPDATA%\budgy\`. Run it again to update. To remove it and keep your data:

```powershell
& ([scriptblock]::Create((irm https://raw.githubusercontent.com/lnjStudios/Budgy/main/install.ps1))) -Uninstall
```

_Budgy is built and used on Linux. Windows is new and not tried out yet, so please open an issue if something breaks._

### Or clone it (the usual way)

Needs git and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/lnjStudios/Budgy.git budgy && cd budgy
uv sync
uv run budgy --demo     # a made-up two-person household  ->  http://127.0.0.1:8766
uv run budgy            # your own data                    ->  http://127.0.0.1:8765
```

Add `--open` to open the page in your browser too. If Budgy is already running, that's all it does.
The demo is rebuilt on every start and never touches your data, so both can run side by side.

### Requirements
 - [uv](https://docs.astral.sh/uv/)
 - Python 3.12 or newer (uv fetches everything even if you don't have it already). 

### Key features

- **Built to take the friction out of logging.** Logging stops when it feels like a chore, so Budgy meets you where you already are: a notification popup the moment a UPI payment goes through, log it then and there, or a voice note, a line of text or a bill photo in Telegram. No app to open, no form to type out.
- **Your usual day, in one tap.** Set what a weekday, a weekend or every day looks like (commute, lunch, tiffin…) and fill a missed day with a single click.
- **Fixed costs, handled.** Rent, EMIs, bills, subscriptions and SIPs, monthly or every N days. Each one reminds you before it's due, and Pay logs the entry; an EMI brings its loan down too.
- **Nothing slips by.** Home counts the days you haven't logged, the phone asks about the commute, and the charts ring every empty day so you can fill it, with bank statement auditing built in. With Budgy no transaction is small!
- **Any question, one click away.** The Analyse tab is built to answer any question you have about your monthly spending. It builds a question from dropdowns that reads as a sentence (how much did I spend in `duration:` the last 2 weeks on `category:` shopping), with all the filters, sorting and ready-made ideas.<br>
  The ledger filters down to any set of entries and edits them all at once.
- **The right dose of AI.** A model does only what a model is good at: hearing a note and reading a bill. <br>Bank statements, CAS, broker syncs, the matching and every rupee of the plan are plain code, so the numbers are exact and come out the same every time.
- **The numbers that matter, at a glance.** Free to spend today, what's already gone, where it went, how much of your income you spend, the emergency fund in months, and net worth against your plan.

### Setting it up, in order

Only the first step is needed; each one after it is optional and builds on the ones before.

1. **Your household.** Add yourself, your partner and any family members in **Prefs > General > People**.   
   In **Plan**, add each person's accounts (banks, UPI apps, cash, wallets) with what's in them today, then the salary, fixed costs and
   your usual day. Categories come ready-made (Prefs > Categories).
   <br>And you're practically ready to use Budgy!
2. **Voice notes over Telegram**: the part that makes Budgy log itself.
   1. Get an API ID and hash at [my.telegram.org](https://my.telegram.org) and add them in **Prefs > Automation > Telegram**.
   2. Pick the chat Budgy reads: **Saved Messages** if it's just you, or a **group**. Make the group in
      Telegram first, with your partner if you like (the phone popups below need a group).
   3. Add a model: a Gemini, Groq or OpenRouter key, or your own llama-server's address. Pick a main
      model and a fallback, then press **Verify**. <br>_For voice notes, pick one that supports audio (see
      [which models can hear](#the-ai-does-the-logging))_.
3. **Instant Popups on the phone** (needs the group):
   1. Make a bot with **@BotFather** and add it to the group.
   2. Paste its token in **Prefs > Automation > Automate Phone**.
   3. Pick the app on the phone: **Budgy's own** (Install, scan, allow what it asks), **Tasker** or **MacroDroid**
      (Install, then Set up: scan, import). Then **Sync to phone** for each person. <br>
   Step by step, and how to swap the watched apps: [docs/phone-popup.md](docs/phone-popup.md).<br>
_The Tasker and MacroDroid setups are one file each, which you scan and download from that page._
4. **Investments.** Connect Kite or Groww in **Prefs > Categories > Brokers**. For a CAS or Wint's report,
   press the sync button on that card in Wealth and drop the file.
5. **Backups.** In **Prefs > General > Backup**, press **Show key** and save it in your password manager.
   Point the folder at your NAS if you have one.

> **Tested with:** SBI, Axis, ICICI and slice bank accounts and alerts, Zerodha Kite and Coin, Wint Wealth's report and CAS statements. 
<br>Other banks, brokers and platforms should work too, but their alerts and files may be are worded differently, so some details may be missed: check what comes in the first few times. 
<br>Bank statements are read for SBI only, and Groww is built from its docs, not yet tried on a live account.

### Still feeling skeptical?

Start with the demo: every screen works on made-up data. Then check the parts that talk to the outside world, which are few and are all off until you add a key:

- **Brokers are read-only, in code.** Kite and Groww requests go through an allow-list of read endpoints (holdings, prices, login). Order, GTT, margin and funds endpoints can't be called.
- **Telegram is fenced to one chat.** Budgy logs in as you, so every request Telethon makes is checked first. Budgy can read the one chat you picked, download what's posted there and reply in it. It never lists your chats or contacts.
- **Keys are write-only.** API keys live in `budgy.secrets.json` in your data folder (owner-only permissions) and no API route ever sends them back to the browser.
- **Your files stay files.** Bank statements and CAS PDFs are read on your machine, not by a model, and their passwords are never stored.

## A tour

<table>
<tr>
<td width="50%">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/analyse-dark.webp"><img alt="Analyse: spending by day, stacked by category" src="docs/assets/screens/analyse-light.webp"></picture>
<p align="center"><b>Analyse</b>: build a question from dropdowns that read as a sentence</p>
</td>
<td width="50%">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/wealth-dark.webp"><img alt="Wealth: net worth against the plan, what it's made of" src="docs/assets/screens/wealth-light.webp"></picture>
<p align="center"><b>Wealth</b>: net worth against your plan, and what it's made of</p>
</td>
</tr>
<tr>
<td width="50%">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/plan-dark.webp"><img alt="Plan: income, fixed costs, goals, the usual day" src="docs/assets/screens/plan-light.webp"></picture>
<p align="center"><b>Plan</b>: income, fixed costs, goals and your usual day</p>
</td>
<td width="50%">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/platforms-dark.webp"><img alt="Platforms: each broker's holdings with what went in and the gain" src="docs/assets/screens/platforms-light.webp"></picture>
<p align="center"><b>Platforms</b>: every broker's holdings, synced read-only</p>
</td>
</tr>
</table>

## What it does

### The AI does the logging

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/review-dark.webp">
    <img alt="Review: a Telegram note turned into entries waiting for approval, one flagged for a missing account" src="docs/assets/screens/review-light.webp" width="88%">
  </picture>
</p>

- **Any low-effort message counts.** A voice note on the walk home, one line of text, a photo or PDF of a bill, or the phone's payment popup. It all lands in one Telegram chat (Saved Messages, or a group shared with your partner), and Budgy reads it every 5 minutes while it runs. The message's time is the spend's time, so a server that was off for days, even weeks, catches up just fine.
- **Say a whole day at once.** One note can hold several spends on different accounts, different categories. Feel free to say something like:
<br>"Autowala took 40 rupees when going to office man! also in the office canteen me mera network kaam nehi kar raha tha, so 120 mujhe purse se hi dene pare. At night also I bought a cake on way back home, a chocolate cake slice of 90".
<br>The model fills in the amount, category, account, note and tags, and who owes whom. Talk the way you do at home: the bigger models take mixed Hindi and English or most Indian languages in their stride.
- **It knows your household.** Every note is read against your own accounts, categories, tags and usual day, the sender's own first, so "Paytm" means your Paytm, not your partner's.
- **It learns from your fixes.** Your recent entries go along with every note, so once you correct a category in Review, the next note gets it right.
- **It asks instead of guessing.** Anything it can't place ("which account? heard Paytm") is flagged with a Fix button. **Nothing is saved until you approve**.
- **Bills read themselves.** A photo or PDF of a bill becomes one entry for the total, with the bill filed beside it. So at **tax filing** time you don't have to hunt for "that one bill": it's already there!
- **Pick your model, keep a spare.** Gemini, Groq, OpenRouter, or your own **llama-server**, so nothing leaves the house. If the main model is busy, rate-limited or silent for a minute, the fallback takes over. If both are down, notes wait for the next check; **nothing is lost**.
- **Voice needs a model that can hear.** Only a multimodal model takes a voice note as it is: Gemini, an OpenRouter model with audio input, or a local one such as Gemma 4 E2B / E4B on llama-server. Groq is the exception: it turns speech into text with Whisper first, so any Groq model will do. Bill photos need a model that takes images, and bill PDFs go only to Gemini or OpenRouter. A text-only model still reads typed notes.
- **Ask it back** in the chat: `/report`, `/report 2026-09`, `/today`. (This feature is still in active development, so expect some bugs here and there!)

#### Instant Popups on the phone

- **A popup after every payment.** A form on each phone (in Budgy's own Android app, Tasker or MacroDroid) logs the spend through a Telegram bot in a couple of taps, under the right person. 
<br>*This form is not static: it updates when you add categories or tags, so it keeps all the features of Budgy's Spend page right at your fingertips. Budgy updates the phones' forms over Wi-Fi automatically, as long as the server and the phone are on the same network, be it LAN or VPN / Tailscale.* 
  - One-time setup: Budgy's app is one scan; for Tasker or MacroDroid scan & download one file and import it. They watch bank SMS (any SMS app: Google Messages, Samsung, Truecaller) and your UPI app closing, give a daily "commute today?" 
  - Budgy's app also scans bills (and crops them), takes voice notes, and shows the day's figures and reminders.
  - Add a home-screen button: from Settings in Budgy's app, Tasker's Task Shortcut widget, or MacroDroid's Custom widget. <br>Built for the spend you suddenly remember.
  - Don't use GPay? Pick Paytm, PhonePe, BHIM or your bank's app instead. Banks that alert by notification instead of SMS get one more trigger. All of it is in [docs/phone-popup.md](docs/phone-popup.md#make-it-yours).
- **Missed a day?** Fill it from your usual day (commute, lunch, tiffin…) in one tap.


### Your bank checks the work

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/screens/statement-dark.webp">
    <img alt="Bank statement review: Budgy's entries beside the bank's rows, day by day" src="docs/assets/screens/statement-light.webp" width="88%">
  </picture>
</p>

This adds another layer to Budgy to make it fool-proof & AI-safe.

- **Drop any bank's statement PDF.** Budgy reads it on your machine with plain code, not a model, and refuses it unless every row adds up from the running balance.
- **Every row lined up against your entries,** day by day: the same, changed, only in the bank, only in Budgy. Where they differ, the bank's figure wins unless you say otherwise.
- **New rows come pre-filled:** a cash withdrawal, your partner's account, a salary, a bond's cost, the payee's usual category.
- **Nothing changes until you press Merge,** which applies everything at once or nothing at all. A snapshot taken just before the drop lets you go back for a week.

### Your brokers fill in Wealth

- **Zerodha Kite** (stocks and Coin funds) and **Groww** (stocks), synced directly and read-only, with a before and after report of what changed.
- **Any other broker, through your CAS.** A CAS from NSDL or CDSL lists the shares and bonds in every demat account you hold, and one from CAMS or KFintech every mutual fund, whichever app you bought through. Read on your machine; holdings already synced from Kite or Groww aren't counted twice.
- **Wint Wealth's report**, read on your machine too. Its bonds are matched to the paisa: payouts, TDS, sales.
- **Bonds** with their full schedule, **loans and EMIs** with interest and a payoff date, the **emergency fund** measured in months of living.
- **Financial health:** net worth against your plan line, goal saving, spending against income, owed against owned.

### Planning around a salary

- **Free to spend today:** income − needs − wants − SIPs − goal saving, spread over the days left. It's the number on Home tab.
- **Fixed costs with a Pay button:** rent, EMIs, subscriptions, SIPs. Monthly or every N days (a 28-day recharge). Paying logs the entry, and an EMI linked to a loan brings the loan down.
- **Goals** with a date or without, and **reminders** for everything else.
- **Money owed:** lent, borrowed, split bills and pay-backs, per person, with a calendar of who owes what.

### Built to be lived with

- **A household, not a user.** Each person has their own accounts, categories and places. Pick someone at the top and every screen shows only theirs.
- **As many accounts as you use, as many categories as you want.** Banks, UPI apps, UPI Lite, wallets, cash, a credit card: each one its own account with its own balance. Categories, tags and places are yours to add, rename, colour, reorder and merge.
- **Soft-UI**, light and dark, Indian number formats (₹4.5L, ₹1.2Cr), dates the Indian way ("Sun | 15th Nov'26").
- **Encrypted automatic backups**, **per-person export and import**, and **snapshots before every file drop** (see below).

## For the homelab

### Run it as a service

The installer sets this up for you. On a server, also run `loginctl enable-linger` so it keeps running when you're logged out. From a clone of the code instead:

```ini
# ~/.config/systemd/user/budgy.service
[Unit]
Description=Budgy
After=network-online.target

[Service]
WorkingDirectory=%h/budgy
ExecStart=%h/.local/bin/uv run budgy
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload && systemctl --user enable --now budgy
loginctl enable-linger $USER     # keep it running when you're logged out
```

### Reach it from your phone

Budgy listens on `127.0.0.1` only. **It has no login**, so expose it only to a network you trust:

- **Tailscale:** `uv run budgy --host 0.0.0.0`, then open `http://<machine>:8765` on your phone.
- **Behind a reverse proxy** (Caddy, Traefik, nginx), with authentication in front of it.

| Port     | What                                                | Listens on                      |
| -------- | --------------------------------------------------- | ------------------------------- |
| `8765` | Budgy                                               | `127.0.0.1` (or `--host`)   |
| `8766` | The demo (`--demo`)                               | same                            |
| `8767` | Phone form updates only: one secret link per person | every address, while Budgy runs |

### Your data

Everything lives in one folder of your own, away from the code: `~/.local/share/budgy/` on Linux, `%LOCALAPPDATA%\budgy\` on Windows, `~/Library/Application Support/budgy/` on macOS. (Up to 0.2 it was `data/` beside the code; Budgy copies that over the first time it starts, and leaves the old folder alone.)

| Path                            | What                                                                |
| ------------------------------- | ------------------------------------------------------------------- |
| `budgy.db`                    | The database: every entry, plan, holding and setting                |
| `budgy-documents/`            | Bills, statements, reports, tax papers                              |
| `budgy-voice/`                | Voice notes not yet cleared (kept 30 days after you deal with them) |
| `budgy-snapshots/`            | Copies taken before each file drop, kept a week                     |
| `budgy.secrets.json`          | API keys and the backup key (owner-only)                            |
| `budgy.telegram.session`      | The Telegram login                                                  |

Set `BUDGY_DB=/path/to/budgy.db` to keep it somewhere else. The other files follow the database's name and folder.

### Backups that leave the box

**Prefs > General > Backup:**

- **Automatic backups** every N days (7 by default) to `~/.local/share/budgy/backups`, or any folder you point it at: a USB drive, or an **SMB / SFTP / NFS share you've mounted** (Files app, fstab, `rclone mount`). Keeps the newest 8, deleting older ones.
- **Encrypted** with AES-256, using a recovery key Budgy makes for you. **Copy the key into your password manager** (Show key): it's the only way to open the backups if the laptop is gone.
- **Back up now**, and **Restore**: pick one of the backups in the folder (it saves what's there first).
- **Snapshots:** Budgy copies the database just before you drop a bank statement, a CAS or a Wint report, and keeps the copy for a week. If a merge turns out wrong, go back to it (it asks twice).
- Keys and the Telegram login are never put in a backup. Add them again after a restore.

**Prefs > General > Import / export:**

- **Export** one person, or everyone, as a zip locked with **a password you choose** (Budgy never keeps it, so pick one you'll remember). One person's export holds only their accounts, entries, plan, wealth and documents.
- **Import** a person from an export (or from a backup) as a new person, here or in another Budgy. A whole-household file can also replace everything.
- **Removing a person** can hand their things to someone else or delete them, and it offers to export them first. **People > Add > Import from another Budgy** brings them back from that file, on this laptop or another. People are added only there.

### What leaves your machine

| When                       | Goes to                                         | What                                                                  |
| -------------------------- | ----------------------------------------------- | --------------------------------------------------------------------- |
| You set up voice notes     | Telegram                                        | Budgy's replies in your chosen chat                                   |
| A note is read             | The model you picked (or your own llama-server) | The note, your account and category names, recent entries for context |
| You sync a broker          | Zerodha Kite / Groww                            | Read-only requests for your holdings and prices                       |
| You add a bond from files  | Gemini                                          | Only that bond's papers; Wint's report and CAS are read locally       |

Nothing else, and no analytics. Without keys, Budgy makes no outside requests at all.

## Development

```bash
uv run python -m unittest discover -s tests    # never touches your data
uv run budgy --demo                             # click through on made-up data
```

The server is the standard library's `http.server` with one routes table ([budgy/server.py](budgy/server.py)). Each screen is one ES module in [budgy/static/js/](budgy/static/js/). Money is whole paise everywhere, so totals are exact. [AGENTS.md](AGENTS.md) is the full map: every module, convention and gotcha.

The banner and screenshots are made by scripts too: [make_banner.py](docs/assets/make_banner.py) and [make_screens.py](docs/assets/make_screens.py) (from the demo, so no real data).

## Roadmap

- [X] Voice and text logging over Telegram, with any model, local included
- [X] SBI statements merged into Spend
- [X] Kite, Groww, CAS and Wint sync
- [X] Encrypted automatic backups and snapshots
- [X] Export and import one person, or the whole household
- [ ] Statements from other banks
- [ ] "Cash in hand 340": square up cash in one sentence
- [ ] `/left`, `/owed`, `/pending` in the chat
- [X] Budgy's own Android app, in place of MacroDroid or Tasker
- [ ] The app talking to Budgy directly, in place of Telegram

---

<p align="center">
  <a href="https://lnjstudios.com">
    <picture>
      <source media="(prefers-color-scheme: light)" srcset="docs/assets/lnj-studios-dark.svg">
      <img alt="LnJ Studios" src="docs/assets/lnj-studios-light.svg" height="44">
    </picture>
  </a>
</p>

<p align="center"><sub>
  Made by <a href="https://github.com/koustavbetal">Koustav Betal</a> at <a href="https://lnjstudios.com">LnJ Studios</a> · <a href="LICENSE">AGPL-3.0</a> © 2026 Koustav Betal<br>
  Zerodha, Kite, Groww, Wint Wealth and Telegram are trademarks of their owners. Budgy is an independent project, not affiliated with any of them.
</sub></p>
