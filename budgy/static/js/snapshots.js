// Going back to a snapshot: Budgy as it was just before a file was dropped (a bank statement,
// Wint's report, a CAS). Two sheets, the second a last check, since everything done since goes too.

import { el, api, dayFull } from "./core.js";
import { openSheet, toast } from "./ui.js";

export const snapWhen = (s) => `${dayFull(s.taken_at.slice(0, 10))}, ${s.taken_at.slice(11, 16)}`;

export function goBack(s) {
  const when = snapWhen(s);
  openSheet({
    title: `Go back to before ${s.label}?`,
    submitLabel: "Continue",
    intro: el("div", {},
      el("p", { class: "note", text: `Budgy goes back to how it was on ${when}, just before ${s.label}${s.detail ? ` (${s.detail})` : ""}.` }),
      el("p", { class: "note", style: "margin:10px 0 14px", text: "Everything changed since then goes too, not only what the file did: entries added by hand or from voice notes, bills paid, values typed in Wealth, settings. What is here now is kept as a snapshot first, so this can be undone from Prefs > General > Backup for a week." })),
    fields: [],
    async onSubmit() {
      // After this sheet closes, the last check opens in its place.
      setTimeout(() => lastCheck(s, when));
    },
  });
}

function lastCheck(s, when) {
  openSheet({
    title: "Are you sure?",
    submitLabel: "Yes, go back",
    intro: el("p", { class: "form-error", style: "margin:0 0 14px", text: `Everything done in Budgy after ${when} will be undone.` }),
    fields: [],
    async onSubmit() {
      await api("POST", `/api/snapshots/${s.id}/revert`);
      toast(`Back to ${when}`);
      setTimeout(() => location.reload(), 1200);
    },
  });
}
