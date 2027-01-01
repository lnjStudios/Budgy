"""The Tasker project for a phone: the same jobs as the MacroDroid macros (docs/phone-popup.md), as the .prj.xml
Tasker imports. Budgy writes it itself, so nobody has to keep an export; it holds no link and no token.

It answers at the same two addresses MacroDroid does (`budgy-update` and `budgy-close` on port 8080), so the
sync QR, the pushes and the form's own closing work with either app. Codes and argument order were read from
Tasker's own exports (6.x).
"""

from xml.sax.saxutils import escape

from . import phone

NAME = "Budgy.prj.xml"
SCENE = "Budgy form"
CLOSED = "Made any payments?"
HEARD = "Budgy heard from "
COMMUTE = "Commute today?"
GPAY = ("com.google.android.apps.nbu.paisa.user", "GPay")

# What a payment message looks like, and what only mentions one (docs/phone-popup.md explains the words).
PAYMENT = (r"(?is)^(?!.*\b(otp|requested|due|will be|mandate|failed|declined|reversed|refund|refunded|cashback|received from"
           r"|paid you|sent you|nach|ecs|autopay|auto-pay)\b).*\b(debit|debited|paid|sent|spent|deducted)\b.*$")

# The scene's page. Tasker lets a page it holds itself read its variables, so the form is never pasted into
# text Tasker would rewrite; once read, it writes itself over this page, as phone.SCENE_LOADER does.
LOADER = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<style>body { margin: 0; background: #22262e; color: #eef1f5; font: 17px/1.4 system-ui, sans-serif; }
p { padding: 60px 26px; text-align: center; }</style>
</head>
<body>
<p id="say"></p>
<script>
(() => {
  const read = (name) => { const v = global(name); return !v || v === "undefined" || v.startsWith("\\u0025") ? "" : v; };
  const page = read("BUDGY_PAGE").trim();
  if (!page.startsWith("%s")) {
    document.getElementById("say").textContent = "No form yet. In Budgy on the laptop: Prefs, Automation, Automate Phone, Sync to phone. Scan its code with this phone.";
    return;
  }
  const bytes = Uint8Array.from(atob(page.slice(%d)), (c) => c.charCodeAt(0));
  const quiet = (text) => text.replace(/&/g, "&amp;").replace(/</g, "&lt;");
  const html = new TextDecoder().decode(bytes).replace("{v=alert}", () => quiet(read("BUDGY_ALERT")));
  addEventListener("DOMContentLoaded", () => { document.open(); document.write(html); document.close(); });
})();
</script>
</body>
</html>
""" % (phone.MARK, len(phone.MARK))


def _args(*values):
    """An action's or event's arguments in order: text, numbers, or XML already made (a tuple)."""
    out = []
    for i, v in enumerate(values):
        if isinstance(v, tuple):
            out.append(v[0] % f"arg{i}")
        elif isinstance(v, int):
            out.append(f'<Int sr="arg{i}" val="{v}"/>')
        else:
            out.append(f'<Str sr="arg{i}" ve="3">{escape(v)}</Str>' if v else f'<Str sr="arg{i}" ve="3"/>')
    return "".join(out)


# Tasker's comparisons: * and / patterns, regexes, whether it has a value.
LIKE, NOT_LIKE, REGEX, NOT_REGEX, NOT_SET = 2, 3, 4, 5, 13


def _if(variable, op, value=""):
    return (f'<ConditionList sr="if"><Condition sr="c0" ve="3"><lhs>{variable}</lhs><op>{op}</op>'
            f"<rhs>{escape(value)}</rhs></Condition></ConditionList>")


def _do(code, *values, when="", on_error=False):
    """One action, before it has its place in a task. `on_error`: the task goes on when it fails."""
    return lambda n: f'<Action sr="act{n}" ve="7"><code>{code}</code>{"<se>false</se>" if on_error else ""}{_args(*values)}{when}</Action>'


def _set(name, value, when=""):
    return _do(547, name, value, 0, 0, 0, 3, 0, when=when)


def _clear(name):
    return _do(549, name, 0, 0)


def _flash(words):
    return _do(548, words, 0, 1, "", "", "", "", "", "", 1, "", 1, 0, "", 0, "")


BUNDLE = ('<Bundle sr="%s"><Vals sr="val"/></Bundle>',)
ICON = ('<Img sr="%s" ve="2"><nme>mw_action_account_balance_wallet</nme></Img>',)


def _notify(title, text, category):
    """A notification that stays until tapped or swiped off; the same title replaces itself."""
    return _do(523, title, text, ICON, 0, 0, 3, 0, 0, 0, "", "", category)


OPEN = _do(130, "Budgy open form", 100, "", "", "", 0, 0, "", 0)
FULL_SCREEN = 7        # "Activity, No Bar"


def _tasks():
    """Name -> its actions, in order."""
    forget = [_do(779, t, 0, on_error=True) for t in (COMMUTE, CLOSED)]
    return {
        "Budgy open form": [
            _do(49, SCENE, on_error=True),      # one left from before would show the alert it had then
            _do(47, SCENE, FULL_SCREEN, 100, 100, 0, 0, 0, 0, 0, 0, 0),
        ],
        "Budgy add a spend": [_clear("%BUDGY_ALERT"), OPEN],
        # A bank's message waiting unanswered must not fill in the form another notification opened.
        "Budgy tapped": [_do(549, "%BUDGY_ALERT", 0, 0, when=_if("%evtprm2", NOT_LIKE, HEARD + "*")), OPEN],
        "Budgy bank message": [
            _do(137, 0, "", when=_if("%evtprm3", NOT_REGEX, PAYMENT)),
            _set("%BUDGY_ALERT", "%evtprm2\n%evtprm3"),
            _notify(HEARD + "%evtprm2", "%evtprm3", "Budgy payments"),
        ],
        "Budgy payment app closed": [_notify(CLOSED, "Tap to log it", "Budgy payments")],
        "Budgy commute": [_notify(COMMUTE, "Tap to log it", "Budgy reminders")],
        "Budgy update": [
            # Any page open on the phone can call localhost: only a link to a home address is ever kept.
            _set("%BUDGY_LINK", "%link", when=_if("%link", REGEX, phone.SAFE_LINK % phone.LINK_PORT)),
            _do(137, 0, "", when=_if("%BUDGY_LINK", NOT_SET)),
            _do(339, BUNDLE, 0, "%BUDGY_LINK", "", "", "", "", "", 15, 0, 0, 0, 1, on_error=True),
            _do(37, when=_if("%http_data", LIKE, phone.MARK + "*")),
            _set("%BUDGY_PAGE", "%http_data"),
            _flash("Phone form updated."),
            _do(43),
            _flash("The form was not updated. Is Budgy running, on this Wi-Fi?"),
            _do(38),
        ],
        "Budgy close form": [_do(49, SCENE, on_error=True), _clear("%BUDGY_ALERT"), *forget],
    }


def _http(path):
    return ('<Event sr="con0" ve="2"><code>2089</code><pri>0</pri>' + _args(BUNDLE, phone.PHONE_PORT, "GET", path, "OK", 30, 0, "") + "</Event>")


def _profiles():
    """(name, what starts it, task run as it starts, task run as it ends)."""
    package, label = GPAY
    return [
        ("Budgy bank message", '<Event sr="con0" ve="2"><code>7</code><pri>0</pri>' + _args(2, "", "") + "</Event>", "Budgy bank message", None),
        ("Budgy payment app closed", f'<App sr="con0" ve="2"><flags>2</flags><label0>{label}</label0><pkg0>{package}</pkg0></App>', None, "Budgy payment app closed"),
        ("Budgy commute", '<Time sr="con0"><fh>10</fh><fm>0</fm><th>10</th><tm>0</tm></Time><Day sr="con1">'
         + "".join(f"<wday{i}>{d}</wday{i}>" for i, d in enumerate((2, 3, 4, 5, 6))) + "</Day>", "Budgy commute", None),
        # Only Budgy's own notifications: Tasker may show others for other projects.
        ("Budgy tapped", '<Event sr="con0" ve="2"><code>2000</code><pri>0</pri>' + _args(('<App sr="%s"/>',), f"{HEARD}*/{CLOSED}/{COMMUTE}") + "</Event>", "Budgy tapped", None),
        ("Budgy update", _http("/budgy-update*"), "Budgy update", None),
        ("Budgy close", _http("/budgy-close"), "Budgy close form", None),
    ]


def project():
    """The file to import, as bytes."""
    tasks = _tasks()
    ids = {name: 1100 + i for i, name in enumerate(tasks)}
    out, kept = [], []
    for i, (name, start, enter, leave) in enumerate(_profiles()):
        kept.append(1000 + i)
        runs = (f"<mid0>{ids[enter]}</mid0>" if enter else "") + (f"<mid1>{ids[leave]}</mid1>" if leave else "")
        out.append(f'<Profile sr="prof{1000 + i}" ve="2"><cdate>0</cdate><edate>0</edate><flags>8</flags><id>{1000 + i}</id>{runs}<nme>{name}</nme>{start}</Profile>')
    out.append(f'<Project sr="proj0" ve="2"><cdate>0</cdate><name>Budgy</name><pids>{",".join(map(str, kept))}</pids>'
               f'<scenes>{SCENE}</scenes><tids>{",".join(map(str, ids.values()))}</tids></Project>')
    wide, tall = 1080, 2400        # Tasker fits it to the phone by <dmetric>
    out.append(f'<Scene sr="scene{SCENE}"><cdate>0</cdate><edate>0</edate><heightLand>-1</heightLand><heightPort>{tall}</heightPort>'
               f'<nme>{SCENE}</nme><widthLand>-1</widthLand><widthPort>{wide}</widthPort>'
               f'<WebElement sr="elements0" ve="2"><flags>4</flags><geom>0,0,{wide},{tall},-1,-1,-1,-1</geom>'
               + _args("Form", 2, LOADER, 1, 1, 0, 1, 1)
               + '<RectElement sr="background"><flags>4</flags><geom>-1,-1,-1,-1,-1,-1,-1,-1</geom>'
               + _args("", 0, "", "", 0, "#FF22262E", 0, 0) + "</RectElement></WebElement>"
               + '<PropertiesElement sr="props">' + _args(1, 0, "#FF22262E", 0, SCENE, "", ('<Img sr="%s" ve="2"/>',), "") + "</PropertiesElement></Scene>")
    for name, actions in tasks.items():
        out.append(f'<Task sr="task{ids[name]}"><cdate>0</cdate><edate>0</edate><id>{ids[name]}</id><nme>{name}</nme><pri>100</pri>'
                   + "".join(a(n) for n, a in enumerate(actions)) + "</Task>")
    return (f'<TaskerData sr="" dvi="1" tv="6.3.13"><dmetric>{wide}.0,{tall}.0</dmetric>' + "\n".join(out) + "</TaskerData>\n").encode()
