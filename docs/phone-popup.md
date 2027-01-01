# Payment popups on the phone (Budgy's app, Tasker, MacroDroid)

Every payment asks "what was it?" and posts a short message to the household's Telegram group through a
bot. Budgy reads it like any other note, under the person it names, and it waits in
Spend > Review.

    Koustav
    Date: 2026-12-16 13:52
    Category: Lunch
    Amount: 150
    Account: SBI
    Paid to: RAMESH KUMAR

Only the name (alone on the first line) and `Amount:` are needed. An empty `Category:` is an ignored
popup; it waits for a look. With no date, the day it was sent counts. The older one-line form,
`Koustav | 150 | SBI | RAMESH KUMAR | Lunch`, still works. The name is the person's name in Budgy (the first name will do
when only one person has it). With no account, Budgy uses that person's default account and flags it.

Three apps can do the phone's side; pick one in **Prefs > Automation > Automate Phone**, and keep only that
one on a phone, or a payment asks twice:

- **Budgy's own app**: Install (a QR), allow what it asks for, Sync to phone. It needs nothing below but the
  group and the bot. If Android or Play Protect blocks the download, use **Install over Wi-Fi** beside it: turn on
  the phone's Wireless debugging (Android 11+), tap Pair device with QR code there and scan with the scanner it
  opens (the camera app takes the code for a Wi-Fi network), and Budgy installs it from the computer. Both must be on
  the same Wi-Fi; another phone's hotspot works, the phone's own does not. For a phone
  elsewhere on your Tailscale, type the pairing code instead. Afterwards turn Developer options off again if a bank
  app complains about it.
- **Tasker**: [its project](#with-tasker), written by Budgy.
- **MacroDroid**: the rest of this page.

The MacroDroid side is one export, `Budgy.mdr`: six macros, one scene and four variables
([what's in it](#whats-in-budgymdr)). Import it, then [make it yours](#make-it-yours): which payment
apps it watches, when it reminds you.

> The patterns were tried on typical SBI, Axis and UPI app wording, not on every bank's alerts.
> MacroDroid's menu names below may differ a little in your version.

## 0. The group (once)

The bot needs somewhere to post, and Budgy must read the same place, so popups need a **group**
(Saved Messages is yours alone; a bot cannot post there).

1. In Telegram, make a new group: you alone, or with your partner so both phones post there and both can
   ask for `/report`.
2. In Budgy: **Prefs > Automation > Telegram > Log in**, and pick that group by its invite link (the
   group's info > Invite link). Already reading Saved Messages? Change the chat to the group there.

## 1. The bot (once)

1. In Telegram, open **@BotFather**, send `/newbot`, name it, and keep the token private: anyone with
   it can post as the bot.
2. Add the bot to the group Budgy reads. It needs no admin rights.
3. In Budgy: **Prefs > Automation > Automate Phone** (open it with the arrow), Set up beside Telegram bot, paste the token.
4. Get the group's id: `uv run python -c "from budgy import connections as c; print(c.get('telegram', 'chat_id'))"`
5. Test it in a browser. The message should appear in the group, then in Review after Sync. Dismiss it there.

       https://api.telegram.org/bot<TOKEN>/sendMessage?chat_id=<ID>&text=Koustav%0ACategory: Test%0AAmount: 1%0AAccount: Cash

## 2. Import the macros

1. Keep your MacroDroid export as `budgy-content/Budgy.mdr` in Budgy's data folder (`~/.local/share/budgy/`).
2. In Budgy: **Prefs > Automation > Automate Phone > Set up MacroDroid**. Scan its QR on the phone (or
   Download here) and import the file in MacroDroid. Budgy refreshes the form scene in it on every
   download: the page loader, and the scene's colour (`#22262E`, the page's, which MacroDroid paints the
   status bar with).
3. **Sync to phone** for the person, and scan its QR on their phone (Google Lens or the camera), then
   open the link. The form arrives with their accounts, categories, usual day and the bot's token.

A MacroDroid export can hold the bot token in plain text, and the sync link fetches it: keep both private.

### With Tasker

1. Group and bot as above, then **Set up Tasker**: scan its QR on the phone (same Wi-Fi) and download `Budgy.prj.xml`.
2. In Tasker, hold the house at the bottom left > **Import Project**, and pick the file from Download.
3. Press the tick at the top and allow what Tasker asks for: SMS, notifications, and accessibility (it notices GPay closing).
4. **Sync to phone**, and scan that QR with the phone's camera.

| Profile | What it does |
|---|---|
| **Budgy bank message** | An SMS that matches [the payment regex](#the-payment-regex): a notification "Budgy heard from *bank*", tapped it opens the form filled in |
| **Budgy payment app closed** | GPay closed: "Made any payments?". For other apps hold the GPay condition > Edit, and tick yours |
| **Budgy commute** | "Commute today?" at 10:00, Monday to Friday: change the time and days in its conditions |
| **Budgy tapped** | Opens the form from those notifications |
| **Budgy update**, **Budgy close** | The same HTTP requests as MacroDroid's `budgy-update` and `budgy-close`, on port 8080 |

For cash, add Tasker's **Task Shortcut** widget with the task **Budgy add a spend**. Unlike the MacroDroid macro,
the Tasker one also reads SMS from people in your contacts. The form is kept in `%BUDGY_PAGE`, this phone's link in
`%BUDGY_LINK` and the message in `%BUDGY_ALERT`: keep those names, the scene **Budgy form** and the two request paths.
Tried on Tasker 6.7 on an Android emulator, not yet with a real bank SMS or GPay.

### What's in Budgy.mdr

Everything sits in the **Budgy** category in MacroDroid.

| Macro | Trigger | What it does |
|---|---|---|
| **Budgy-Notification_Watchdog** | SMS received from a non-contact, matching the payment regex below | Puts the SMS in `alert`, then a notification "Budgy heard from: *bank*". Tap it to open the form, filled in; Dismiss drops it |
| **Budgy-AppClose_Watchdog** | GPay closed | A notification "Used GPay · Made any payments?" that opens the form. Catches payments with no SMS |
| **Budgy-Commute** | A timer, 10:00 on the days ticked | A notification "Commute today?" that opens the form (and comes back if dismissed) |
| **Budgy-Quick_Add** | Home-screen widget button (the Budgy logo) | Opens an empty form, for cash or anything else on the spot |
| **Budgy-Update** | HTTP Server Request `budgy-update` | Fetches the person's latest form from Budgy over Wi-Fi ([below](#updating-over-wi-fi)) |
| **Budgy-Terminator** | HTTP Server Request `budgy-close` | Hides the form and clears `alert`: the page calls it when you save or skip, since a page cannot close itself |

| Scene and variables | |
|---|---|
| **Budgy form** | The full-screen scene holding the form's web view |
| `alert` | The payment text the form reads the amount, payee and bank from (empty: a blank form) |
| `budgy_link` | This phone's own update link, saved from the QR |
| `budgy_new`, `budgy_page` | The form being fetched, and the form in use |

Each notification has its own ID (1001 to 1004) with "Overwrite existing" on, so one payment that fires
twice (GPay's PIN page counts as leaving GPay, then the SMS comes) shows one notification, not two.

## Make it yours

**Rename the macros freely.** Keep these names as they are, because Budgy and the page look for them:
the scene **Budgy form**, the HTTP identifiers `budgy-update` and `budgy-close`, and the variables `alert`,
`budgy_link`, `budgy_new` and `budgy_page`.

### Watch your payment apps, not GPay

**Budgy-AppClose_Watchdog** fires when GPay is closed. To watch Paytm, PhonePe, BHIM, CRED or your bank's
app instead (or as well):

1. Open the macro, tap its trigger **Application Launched/Closed**.
2. Keep **Closed**, then **Select applications**: untick GPay, tick the apps you pay with. Several at once is fine.
3. Save. The notification names whichever app was closed (`{app_name}`), so it needs no change.

Closing an app is not proof of a payment, which is why this one asks ("Made any payments?") instead of
opening the form straight away.

### Any SMS app works

**Budgy-Notification_Watchdog** reads incoming SMS themselves, not the notification of a messages app,
so it works the same with Google Messages, Samsung Messages, Truecaller or any other. Nothing to change.
It only reads SMS from **non-contacts** (banks), so a family member's "paid 500" text stays out.

Its first action sets `alert` to the sender, a new line, then the message:

    {sms_name}
    {sms_message}

The form reads the amount and payee from the message, and the sender (like `JD-SBIUPI-S`) tells it
which account. If the form opens empty after a bank SMS, check that this action is not disabled
(greyed out); exports before 23 December 2026 shipped it disabled.

### Alerts that come as notifications, not SMS

From 1 January 2027 banks may stop SMS for UPI payments of ₹500 or less, and some apps only notify. Make
one small payment from each app you use, and look in Android's **Notification history** for which apps
show the amount. For those:

1. Add a trigger to **Budgy-Notification_Watchdog**: **Notification Received**, *Select applications*
   (Paytm, PhonePe, your bank's app; not your messages app, since the SMS trigger has those), text
   matching the same regex with **Use regex** on.
2. Make its Set Variable `alert` use `{not_title}` and `{notification}` for that trigger (an If on
   `{trigger}` tells the two apart), or put it in a copy of the macro, one per trigger.

If no app shows the amount, the App Closed watchdog above is the fallback.

### The payment regex

Both triggers use this, with **Use regex** and ignore case on:

    (?is)^(?!.*\b(otp|requested|due|will be|mandate|failed|declined|reversed|refund|refunded|cashback|received from|paid you|sent you|nach|ecs|autopay|auto-pay)\b).*\b(debit|debited|paid|sent|spent|deducted)\b.*$

It skips OTPs, collect requests, bill and pre-debit reminders, failed or reversed payments, refunds,
money coming in, and NACH / ECS / autopay debits (those are commitments, paid from Plan). If your bank
words a payment differently, add its word to the last group, like `|withdrawn`. If promotional SMS get
through, add a constraint that the sender does not end in `-P` (TRAI's mark for promotions; banks'
alerts end in `-S` or `-T`).

### The reminder and the widget

- **Budgy-Commute:** change the time and days in its timer trigger, or its text in the notification
  action. Copy it for other daily habits (a lunch reminder at 14:00).
- **Budgy-Quick_Add:** on the home screen add MacroDroid's **Custom** widget and pick the Budgy button
  (the coloured widgets are fixed-colour buttons; Shortcut Launched is not listed there). Its image is a
  PNG of `budgy/static/logo.svg`, kept inside the export.

## 3. The form

The page does the rest: reads the amount, shop and bank out of `alert`, offers the usual amount and
account for each category, and Save posts to the group. "Add more" posts and clears the form for the
next one (not after an alert: that is one payment). "Didn't spend" posts nothing, and neither does a
form closed without Save. (In Budgy's own app there is no "Didn't spend": press Back.)

Without the sync, paste it by hand: **Prefs > Automation > Automate Phone**, Sync to phone, Copy HTML,
then in the **Budgy form** scene's Web View choose HTML and paste. The scene editor may draw the page
half empty (no buttons); press the eye at the top to see the real one. Copy it again after changing
accounts, categories or the usual day.

Once Save and "Didn't spend" close the form (Budgy-Terminator works), turn off "Close scene on back
press/swipe" in the scene's options. Not before: if the close macro is wrong, Back is the way out.
Android lets no app block Home.

### Updating over Wi-Fi

While Budgy runs, port 8767 on the laptop serves each person's form behind a secret link, and nothing
else. The phone must be on the same Wi-Fi. If the laptop's firewall is on, let the phones through, for
example `sudo ufw allow from 192.168.0.0/16 to any port 8767`. Give the laptop a fixed address in the
router, or the link changes with it.

**Budgy-Update** does this on the phone:
- With a `link` from the QR, it saves it as `budgy_link`.
- If `budgy_link` is not a home-network address on port 8767, it stops: any web page open on the phone
  can call localhost, and this keeps it from swapping the form. The check:
  `^http://(192\.168|10|172\.(1[6-9]|2\d|3[01]))(\.\d{1,3}){2,3}:8767/phone/[\w-]+$`
- It fetches the link into `budgy_new`, and only when that starts with `BUDGY:` does it become
  `budgy_page` ("Phone form updated."). Otherwise it says the form was not updated (is Budgy running, on
  this Wi-Fi?). A failed fetch never replaces the form you have.

Budgy also starts it by itself: it calls `http://<phone>:8080/budgy-update`, without a link, so the
macro fetches with the link it saved. Budgy remembers the address each phone last fetched its form
from, and since each phone's link is its own, two phones on one Wi-Fi each get their own form. If the
router hands a phone new addresses, give it a name on its row in Prefs (**set a name**): one your
router's DNS or Tailscale knows. Budgy sends the new form each time it starts, when it changed since
the phone last fetched it (unchanged: nothing is sent, and the terminal says so). It waits 5 seconds for
the phone to answer and 30 for the macro to fetch, then gives up and says so on the row. **Sync to
phone** does it at once and shows a tick once the phone has fetched (it waits up to 90 seconds, then
offers Try again). The HTTP Server Request trigger must take requests from other devices on the Wi-Fi,
not only the phone itself.

## 4. Keep it alive (each phone)

- Allow notification access, SMS access, display over other apps, and usage access (for App Closed) when asked.
- Set MacroDroid's battery use to **Unrestricted** and allow auto-start. Xiaomi, Realme, Oppo and
  Vivo phones stop it otherwise, without telling you.

One payment can bring two alerts (the SMS and the app closing): save the first, press "Not a spend" on
the second (the skip button's name when the form came from an alert). Once this runs, do not also send voice notes for UPI payments, or they count twice.
