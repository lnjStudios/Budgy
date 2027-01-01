# Budgy app

Budgy's Android app: logs a payment the moment it happens, keeps it on the phone, and hands it to Budgy
on the laptop. It replaces MacroDroid first, then Telegram. The ledger itself is the rest of this repo (`..`,
its own `AGENTS.md`); `../docs/phone-popup.md` describes the MacroDroid setup this must match.

**State:** steps 1 and 3 of the plan, plus figures, reminders, themes, QR setup, updating itself (0.9), the form as the front page (0.10), and bills that crop themselves, full-page syncs and an update page (0.11), syncs that survive a bad network (0.12), and everyday wording with standard icons (0.13), tested on the emulators with a stand-in Budgy, Telegram and GitHub.
In use on the owner's OnePlus; GPay itself, OxygenOS, Funtouch and what Play Protect makes of an update can only be tested there.

## Build / run

- Needs JDK 17+ and the Android SDK at `$ANDROID_HOME` (`~/Android/Sdk`): platform 36, build tools 36.0.0. No Android Studio.
- `./run.sh nord6` (or `vivo_t4`, or `phone` for one plugged in): builds, installs and opens it, starting the emulator
  if needed; `./run.sh nord6 logs` follows its log. By hand: `./gradlew assembleDebug`, then
  `adb install -r app/build/outputs/apk/debug/app-debug.apk`.
- VS Code (`../.vscode/`, not committed): Ctrl+Shift+B runs on the Nord 6 emulator, the other "App:" tasks are in
  Run Task. Kotlin help is JetBrains' `kotlin-server` extension (alpha), which cannot attach a debugger to an
  Android app: use logs, or open this folder in Android Studio for breakpoints.
- Tests: `./gradlew testDebugUnitTest` (the logic: filter, amounts, links, visits, reminders, figures).
- `-PtelegramApi=http://10.0.2.2:18999` builds an app that posts to a stand-in on the laptop (10.0.2.2 from an
  emulator). Never test with the real bot, group or form link: they carry the token and real accounts.
- `-PupdatesAt=http://10.0.2.2:18998 -Pcode=10`: the same for updates (a folder with `latest.json` and the APK) and a higher version to update to.
- Emulators: `./emu.sh nord6` (OnePlus Nord 6, Android 16) and `./emu.sh vivo_t4` (vivo T4, Android 15). Use the
  script: started bare, the emulator draws on the CPU here. Pixels and density are two thirds of the
  phones', so layouts match in dp (density 480 on the phones is a guess: `adb shell wm density`). The first
  minutes after a cold boot are busy, then it idles. They are plain Android, not OxygenOS or Funtouch OS: battery
  killing, auto-start and real bank SMS need the real phones.
- Fake a bank SMS on an emulator: `adb emu sms send JD-SBIUPI "..."`.

## Layout (`app/src/main/java/com/lnjstudios/budgy/`)

- `Alerts.kt`: what counts as a payment (the MacroDroid regex, unchanged), its amount, bank senders; `Twins`: one
  payment's SMS and app notification ask once.
- `SmsReceiver.kt` (bank SMS); `PaymentListener.kt` (picked apps' notifications, and noticing one was closed: usage
  events read every 2 s while the screen is on; hosted in the notification listener because Android keeps that running).
- `Notices.kt`: the notifications: plain, small and persistent, each kept (`notices` prefs) until its form is saved or skipped or Dismiss / Didn't pay is tapped: swiped
  away, or lost to a force stop or restart, it is put back silently (`again`; like the owner's MacroDroid setup). `TodayActivity` lists them too. An SMS within 10 minutes of the
  close fills in the same notice. No dot on the app's icon (`setShowBadge(false)`: fixed when a channel is made, so a change needs a new channel id and the old one in `OLD`).
  Bubbles and Android 16's live chips were tried up to 0.8 and dropped by the owner: they covered the screen and left a dot. They keep their own group summary: Android's
  automatic one, tapped, clears every payment in it.
- `FormPage.kt`: the person's form, fetched from Budgy's link (home and Tailscale addresses only) and kept; holds the
  bot token. `FormActivity.kt` shows it, for a notification; `MainActivity` is the same form as the app's front page (the owner's choice: opening Budgy is for logging), which
  empties itself after a save instead of closing, and takes a newer form when nothing is filled in. Nothing but the page and its font may load there.
  The page calls `BudgyApp`: `save`, `close`, `figures` (the strip on top: spent today, safe to spend; a tap is `open("today")`), `open("settings")`, `talk` / `loud` (Hold to speak) and
  `note("bill", soFar)`; the app calls its `budgyFigures()` and `budgyEmpty()`. What is filled in already goes along with a bill or voice note, as the message's own lines. The page and the app
  update separately, so each must work with the other's last version (`app.talk` is how the page tells). There is no "Didn't spend": Back leaves, and the notification has its own Dismiss.
- `Mic.kt`: the recorder, and `heard`: the pop-up after a recording (what the phone heard, the amount, Save). Held in the form, or `VoiceActivity` for a notification's Voice note, which starts by itself.
- `Bell.kt`: port 8768, opened by `PaymentListener` (which Android keeps alive) and by every screen: Budgy on the laptop rings it (`GET /budgy-update`, `phone.push`) as it starts and from Sync to phone; the phone then fetches with its own link.
  The button's ring carries `Budgy-Asked`: with a Budgy screen in front `Cover.kt` takes the whole page (copying, tick, fades), else a "Synced" notification (Android lets no app open a page over another). A ring as Budgy starts only toasts, when the form changed.
  Syncs asked for go through `OneSync.kt` (one at a time, one answer: a second ring joins the first, a tick is never followed by a failure from the same press) and `Refresh.all`, which keeps trying for 12 s over a network that drops; the form in but the figures not is still "Synced" (`FormPage.Mostly`). A new cover takes the old one's place, never on top of it.
  To see it: `adb shell screenrecord` while a stand-in Budgy drops requests, then look at the frames.
  Try it on an emulator: `adb emu redir add tcp:8768:8768`, then `curl http://127.0.0.1:8768/budgy-update`.
- Voice notes and `BillActivity.kt`: a recording (OGG Opus, Android 10+) or a bill's photo, gallery picture or
  PDF, saved by `Notes.kt` as an entry with a `file` (`files/notes`, deleted once sent) and sent by the bot as a voice note or a document (not a photo: Telegram shrinks those). The laptop's
  model reads it. The caption is the person's name, `Date:`, `Sent: voice note | bill`, and what the phone knows (`Amount:`, `Paid to:`, `Alert from:`, `Note:`, the form's `Category:`, `Account:`, `Tags:`, `Share:`; `voice.phone_said` reads it). An amount only the phone heard goes as `Heard:`, which the model is told to ignore.
  `Amount` or `Heard` stands in today's figure until the laptop has read the note; then `glance`'s `notes` carry what it came to.
- `Ears.kt`: that amount from a voice note, on the phone: Android's own speech model reads the recording (Android 13+; English and Hindi about 60 MB each, fetched by Android from Settings >
  Voice notes; no Bengali), `Heard.kt` adds up the money in the words. No model of ours: Cactus' Whistle has no Indian language and Whisper adds about 100 MB; Whisper is the next
  thing to try if a phone has no reader. One recognizer for everything: closing one as another starts cuts that one off.
- `Eye.kt`: the back camera (Camera2), for the QR and for bills.
- `Crop.kt`: finds the bill's four corners without a model (the largest bright, uncoloured four-sided patch, at several brightness levels; better nothing than a wrong cut: skewed shapes and ones along the picture's border are refused) and lays it flat.
  `Paper.kt`: the live outline over the camera, and the picture after it with corners to drag. Cut by itself: photos taken here, and gallery pictures a camera made (EXIF make), not screenshots. Nothing is cut until Save.
  Test: an emulator started with `-camera-back imagefile:bill.jpg` has that picture before its lens (read again each time the camera opens).
- `Update.kt`: new versions from GitHub (`latest.json`: code, name, file, sha256), looked for every 5 hours by the hourly job and on opening. Installed by itself, with no question, while no
  Budgy screen is in sight (Android 12+, once Budgy may install apps); each version is tried once that way, else Today and Settings lead to `UpdateActivity` (the logo, `Bird.kt`, hopping while it looks and filling its ring while it downloads; what is new; the button; it asks GitHub afresh each time it opens, and says "latest version" only right after GitHub answered: a check that failed is kept as `Update.problem`, and Settings says only when it last checked) (the form's settings button turns red, as for anything still off) and what went wrong.
- `Store.kt`: entries, saved before anything is sent. `Sender.kt`: a job that sends the waiting ones, oldest first;
  `deliver` is the only part that knows Telegram. If Telegram takes a message but its answer is lost, it is sent
  again: a double shows up in Review (step 2's ids end that).
- `Visits.kt` (pure, tested): one use of a payment app from Android's usage events. Going out of sight for 4 s ends it, or 60 s
  when only a system prompt came over it. `PaymentListener` feeds it every 2 s, and after a restart goes over the last 10 minutes again (`VisitLog.doneTo`),
  so a payment in progress when the phone killed Budgy is still asked about. `VisitLog`: each visit and why it was or was not asked
  about, shown in Settings > Activity log: look there first when one is missed.
- `Reminders.kt`: the phone's own reminders (text, time, days; no laptop needed) and, once a day at `budgyAt`, Budgy's (rent, paydays, Prefs' reminders)
  from what Budgy last told, over Wi-Fi too (`FormPage.reminders`) or with the figures, whichever is newer: told when each starts to show and again on its day. One exact alarm for whichever is next; `ring` runs on
  every alarm, restart, opening and refresh.
- `Figures.kt`: what the laptop last said (`phone.glance`, `GET /phone/<key>/today`), kept as `figures.json`, and `now()`: that plus the entries made here which
  the laptop has not counted or dropped (told by a hash of the message), so nothing is counted twice, and a new day or month since. `effect`
  must read a message as `voice.phone_spends` does. `Refresh.kt`: asks every hour and on opening; the form too, when its hash in the answer is not ours.
  Budgy sends figures only over Tailscale: asked over Wi-Fi it answers with its Tailscale address, which `FormPage` keeps and tries first from then on, and the day's limit (`FormPage.limit`),
  which stands in while it is newer than the figures: with no laptop in reach the form still says what is safe to spend, by the last limit it was told.
- `Settings`: what is not allowed is on top under "Needs permission", each with Allow; then the theme, "Server" (the app's word for the laptop, everywhere) with connect again (QR) and Sync now as corner buttons, reminders (a plus adds one); "Permissions" unfolds to every one of them, a green tick or a red cross each (`badge`); the version, at the end, opens the update page.
- Wording and icons (the owner's rule): the everyday phrase other apps use ("Needs permission", "Retake", "Discard", "Couldn't check for updates"), never one made up; and the icon everyone knows (back arrow, plus, chevron, download, gear, flash) in place of a word where it is enough, with its `contentDescription`. The main things to do stay text buttons: on Scan bill, Capture, Gallery and PDF (icons there were tried in 0.13 and dropped by the owner).
- `Steps.ways()`: connecting, on the first setup page and in Settings: the link box first, then "or", Scan QR code, Choose from gallery (the owner's
  order). Prefs' Copy link copies the QR's words, so a pasted link works over Tailscale too.
- `ScanActivity.kt`: connecting by the QR in Prefs, with the camera or out of a picture (Android's photo
  picker: no permission, it hands over only the one picked). Once read: a short buzz, the camera off, and a tick saying the form is being copied. Read on the phone by ZXing, the one library. The QR is MacroDroid's too
  (`phone.sync`); its `&away=` is the laptop's Tailscale address, tried first. Test: `./emu.sh nord6 -camera-back virtualscene
  -virtualscene-poster wall=qr.png`, then `adb emu automation play ~/Android/Sdk/emulator/resources/macros/Walk_to_image_room`.
- `Sheet.kt`: Budgy's pop-up and its pieces (`box`, `chips`, `switch`, `tick`; `Clock.kt`: `timeBox`, a clock face). Never use Android's dialogs, lists, dropdowns or pickers (the
  owner's choice, as in the web app); only its permission boxes and photo picker, which cannot be replaced.
- `Screen.kt`: the base of every screen: the theme (System / Light / Dark, `values` and `values-night`, the web app's colours) and the soft-UI pieces
  (`card`, `row`, `choice`; `Soft` draws app.css's `--raised` and `--inset`: a picked tab is raised in a sunk track, a picked chip is sunk; parents must not clip). `TodayActivity` (behind the form's figures), `SettingsActivity`, `SetupActivity` (first run: what is
  still off, one at a time), `Steps.kt` (what must be on, and the page that turns each on), `AddWidget.kt`, `Settings.kt`, `Store.kt`.
- Battery: open App info and say what to look for there, on every phone: Android's own battery page (`VIEW_ADVANCED_POWER_USAGE_DETAIL`) and popup are not
  the ones that count on a maker's Android, and theirs have no public address. No per-maker pages. Theirs may not tell Android either, so "I've allowed it" is believed
  (`Settings.batterySaid`) unless Android says Budgy is restricted.
- `Settings.installed()` opens every app on the phone (seconds): only in a thread. For a few names use `Settings.name()`.
- Font: Outfit (`res/font`, licence in `OFL-Outfit.txt`).

## Identity and signing

- `com.lnjstudios.budgy` is registered with Google (limited distribution) under one key: never change either.
- The key is `~/.android-keys/budgy.jks`, alias `budgy`. Release builds read `BUDGY_KEYSTORE` and
  `BUDGY_KEY_PASSWORD` from `~/.gradle/gradle.properties`; without them the release APK is unsigned.
  `./run.sh apk` builds the one to install by hand; `./run.sh release "what is new"` also makes it a GitHub release (`gh`, logged in; tag `app-v<version>`, with the APK and `latest.json`), for the phones to update
  themselves from `releases/latest/download`. So the repo's latest release must always be an app's: one for anything else needs `--latest=false`. Commits are pushed first. Apps up to 0.14 look at the
  branch `app-release` (one commit, replaced each time), which `run.sh` still fills until every phone is past that. Raise `versionCode` and `versionName` first; always the same key.
- Play Protect blocks an APK opened from a chat, browser or file manager that asks for SMS or notification access. So the first install is by adb, which Prefs > Automation > Automate Phone > Install over Wi-Fi does for anyone (`../budgy/adb.py`); after that Budgy updates itself.
  Never commit the key, its password, or a bot token.
- Debug builds are `com.lnjstudios.budgy.debug`, signed with the debug key, so they sit beside the real
  app. They are not registered: install them with adb.

## Plan

1. Payment SMS, payment app notifications and "GPay closed" -> a notification -> Budgy's existing form
   (`../budgy/phone_form.html` in a WebView) -> saved on the phone -> sent through the current
   Telegram bot, retried when offline. A home-screen button for cash; reminders; today's figures from the laptop.
2. Direct sync over Tailscale, one pairing key per phone. Each entry has a random id and a revision; the
   laptop stores an id once and answers with what it has (On phone / On laptop / In ledger / Dismissed).
   A hash of the last 90 days' ids and revisions catches entries lost when the laptop restores a backup.
3. Voice notes, bill photos (done, over Telegram like the rest until step 2).

## Dropped

Scanning a UPI QR and opening GPay with it (the owner's choice): UPI apps are reported to refuse such links to personal or unverified UPI IDs. No API gives
a person's own payments either; GPay's are for banks and merchants.

## Conventions

- Kotlin (built into the Android Gradle plugin, no separate Kotlin plugin), plain Android views, no
  libraries until one earns its place (so far ZXing's core, for the QR).
- `targetSdk` 36: 37 needs the `ACCESS_LOCAL_NETWORK` permission to reach the local network.
