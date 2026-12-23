"""The prompts sent to the models and the JSON each answer must match, kept as plain files here.

    voice.txt / voice.schema.json            a Telegram note (voice, text, bill) -> entries (voice.py)
    bond_files.txt / bond_files.schema.json  bond reports and term sheets -> bond form values (bonds.py)

A prompt is plain text. Lines starting with # are comments, never sent. A line starting with
[name] is sent only when `name` is in `only` (without the [name]). {name} is filled in from the
code; other braces are sent as written. Each file lists its own at the top. Files are read on
every call, so an edit applies to the next note without restarting Budgy.
"""

import json
import re
from pathlib import Path

HERE = Path(__file__).parent
WHEN = re.compile(r"^\[(\w+)\]")


def text(name, only=(), /, **values):
    """The prompt `name`.txt: its [conditional] lines picked by `only`, {placeholders} filled in."""
    kept = []
    for line in (HERE / f"{name}.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        when = WHEN.match(line)
        if when:
            if when[1] not in only:
                continue
            line = line[when.end():]
        kept.append(line)
    body = "\n".join(kept).strip()
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m[1]]) if m[1] in values else m[0], body)


def schema(name):
    """The JSON schema `name`.schema.json the answer must match."""
    return json.loads((HERE / f"{name}.schema.json").read_text(encoding="utf-8"))
