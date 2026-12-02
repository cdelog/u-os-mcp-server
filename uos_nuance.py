# SPDX-FileCopyrightText: 2026 Christopher Deloglos
#
# SPDX-License-Identifier: MIT
"""u-OS behavioural nuance that ships with the server.

WHAT BELONGS HERE
-----------------
Rules and traps. Short facts that an AI agent cannot discover from the API, cannot
infer, and has been observed getting wrong -- usually destructively.

WHAT DOES NOT BELONG HERE
-------------------------
Reference data. Part number tables, app catalogues, per-device version matrices,
release notes. Those change with every product and belong in the wiki, which is
maintained. A copy of a table compiled into a server is a copy that silently goes
stale.

The dividing line: rules and traps ship, tables and catalogues link.

THE BAR FOR ADDING AN ENTRY
---------------------------
An observed agent failure. Every entry carries `observed` recording the failure
that earned its place, so a future maintainer can tell which entries are still
load-bearing and which are superstition. Entries with an upper bound in
`applies_to`, or a `review_by` date, are expected to be deleted eventually. This
file is meant to stay short.

SCOPING AN ENTRY
----------------
`applies_to` is a firmware version range. `models` is an optional list of product
types or order codes; omit it for anything that is true of every device. A rule
that names specific hardware needs `models`, because without it the entry fires
everywhere and tells most devices something false about themselves.

HOW IT REACHES THE MODEL
------------------------
Not by hoping the model reads a resource. Entries are keyed to `triggers` and the
server attaches matching ones to tool results at the moment they are relevant, the
same way ssh_exec returns sudo guidance exactly when sudo fails. Entries are also
filtered against the device's actual firmware version, so an agent sees what
applies to the device in front of it rather than a page of maybes.

This module is deliberately self-contained: pure data plus a version predicate and
a renderer, no imports from the server, no third-party dependencies. It can be run
directly to print the document:

    python uos_nuance.py
"""

from __future__ import annotations

import json
import os
import re
import sys

SCHEMA: int = 1
UPDATED: str = "2026-11-24"

# Severity meanings:
#   blocker - proceeding without knowing this can destroy data or brick a device
#   warning - proceeding without knowing this will probably fail or mislead
#   info    - saves the agent a wrong turn, nothing is lost if missed
SEVERITIES: tuple[str, ...] = ("blocker", "warning", "info")

# Trigger keys are topics, not tool names, so renaming a tool does not orphan an
# entry. The server maps its tools onto these.
TRIGGERS: tuple[str, ...] = (
    "system_info",
    "firmware_update",
    "downgrade",
    "factory_reset",
    "reboot",
    "data_hub",
    "app_deployment",
    "support_downloads",
    "app_catalogue",
)

ENTRIES: list[dict[str, object]] = [
    {
        "id": "downgrade-requires-factory-reset",
        "applies_to": ">=2.3.0",
        "triggers": ["firmware_update", "downgrade"],
        "severity": "blocker",
        "text": (
            "Downgrading u-OS from 2.3.0 or later requires a factory reset first. "
            "There is no in-place downgrade. A factory reset erases all installed "
            "apps and user data, so back up before starting."
        ),
        "observed": "Agent attempted an in-place downgrade and left the device unusable.",
    },
    {
        "id": "no-direct-version-jumps",
        "applies_to": "*",
        "triggers": ["firmware_update"],
        "severity": "warning",
        "text": (
            "u-OS firmware updates must walk the supported sequence. Direct jumps "
            "between non-adjacent versions are not supported and can fail midway. "
            "Check the firmware update page on the wiki for the current path before "
            "planning a multi-step upgrade -- the tail of the sequence moves with "
            "each release."
        ),
        "observed": "Agent planned a single jump across several minor versions.",
    },
    {
        "id": "codesys-runtime-before-uos-280",
        "applies_to": "<2.8.0",
        "triggers": ["firmware_update"],
        "severity": "blocker",
        "text": (
            "If CODESYS is installed, update the CODESYS Runtime to 4.20.1.0-1 or "
            "later BEFORE updating u-OS to 2.8.0. Updating in the other order "
            "leaves the runtime broken."
        ),
        "observed": "Agent updated u-OS first and the CODESYS application stopped running.",
    },
    {
        "id": "uos-280-withdrawn-on-m3000-m4000",
        "applies_to": "*",
        "models": ["UC20-M3000", "UC20-M4000"],
        "triggers": ["firmware_update"],
        "severity": "warning",
        "text": (
            "u-OS 2.8.0 was withdrawn for UC20-M3000 and UC20-M4000. Do not target "
            "2.8.0 on those models. Confirm the current available version on the "
            "wiki rather than assuming the newest number is installable."
        ),
        "observed": "Agent tried to install a withdrawn release.",
        # Time-bound by nature. Delete once no supported device can still reach it.
        "review_by": "2027-06-01",
    },
    {
        "id": "u-create-web-must-reach-200-first",
        "applies_to": "<2.0.0",
        "triggers": ["firmware_update"],
        "severity": "warning",
        "text": (
            "A device still running u-create web (1.x) must be updated to u-OS "
            "2.0.0 before any later version. It cannot jump straight to a current "
            "release."
        ),
        "observed": "Agent targeted a current release from a 1.x device.",
    },
    {
        "id": "factory-reset-erases-apps-and-data",
        "applies_to": "*",
        "triggers": ["factory_reset"],
        "severity": "blocker",
        "text": (
            "A factory reset removes installed apps and their data as well as "
            "configuration. It is not a soft reset and there is no undo. Confirm "
            "with the user and take a backup first."
        ),
        "observed": "Agent called factory_reset to clear a config problem and lost app data.",
    },
    {
        "id": "apps-are-containers-not-native-installs",
        "applies_to": "*",
        "triggers": ["app_deployment"],
        "severity": "blocker",
        "text": (
            "Application software is not installed onto u-OS. The root "
            "filesystem is a Yocto build mounted read-only, and there is no "
            "usable package manager: apt and pip are absent, and the opkg binary "
            "that does exist has no feeds configured in /etc/opkg. An "
            "application ships as a Docker image declared by a manifest.json, "
            "packaged into a .swu add-on with uc-aom-packager, and installed "
            "through the add-on manager. Use ssh_exec to inspect and diagnose, "
            "never to install an application or its dependencies."
        ),
        "observed": (
            "Agent asked to build an app targeted the OS natively and installed "
            "dependencies over SSH instead of packaging a container. An earlier "
            "wording claimed opkg was absent; the binary is present but "
            "feedless, and an agent that checked would have read the whole rule "
            "as wrong."
        ),
    },
    {
        "id": "swupdate-success-is-not-install-success",
        "applies_to": "*",
        "triggers": ["app_deployment"],
        "severity": "blocker",
        "text": (
            "'SWUPDATE successful !' does not mean the add-on installed. "
            "SWUpdate only unpacks the payload; the add-on manager installs it "
            "afterwards and can still reject it. The only trustworthy signal is "
            "the uc-aom journal: get_logging_entries(sources=['uc-aom']), or "
            "ssh_exec('sudo journalctl -u uc-aom --no-pager -n 50'). Look for "
            "'has been installed via offline installation' against "
            "'installation/update has failed'."
        ),
        "observed": (
            "Agent reported a successful deployment from the SWUpdate output "
            "while the add-on had been rejected."
        ),
    },
    {
        "id": "addon-architecture-must-match-device",
        "applies_to": "*",
        "triggers": ["app_deployment", "system_info"],
        "severity": "blocker",
        "text": (
            "uc-aom-packager export writes one .swu per architecture, all with "
            "the same filename. Installing the wrong one reports success and "
            "then fails in the add-on manager with 'wrong architecture or OS'. "
            "Select by the device's own architecture: aarch64 -> linux-arm64, "
            "x86_64 -> linux-amd64, armv7l -> linux-arm. The manifest's "
            "platform array names device families and does not select the "
            "payload architecture. The source image must publish that "
            "architecture too; a plain docker build publishes only the build "
            "host's, so custom images need a multi-platform push."
        ),
        "observed": (
            "Agent shipped an amd64 package to an aarch64 device and read the "
            "SWUpdate success line as proof it had worked."
        ),
    },
    {
        "id": "io-configurator-readonly-with-codesys",
        "applies_to": ">=2.7.0",
        "triggers": ["data_hub"],
        "severity": "info",
        "text": (
            "The IO Configurator stays available read-only when CODESYS is "
            "installed, so it can still be used to inspect the bus. If no I/O "
            "provider appears in the Data Hub, the bus has not been scanned and "
            "deployed yet."
        ),
        "observed": "Agent concluded I/O was unavailable because CODESYS was installed.",
    },
    {
        "id": "support-products-are-not-device-coverage",
        "applies_to": "*",
        "triggers": ["support_downloads"],
        "severity": "warning",
        "text": (
            "The products on a Support Center result show that a file is published "
            "for those devices, never that it is missing for others. The list holds "
            "at most four entries, and older CODESYS entries list licence products "
            "instead of hardware. To see which devices a CODESYS runtime zip covers, "
            "list its .swu files with support_zip_contents."
        ),
        "observed": (
            "Agent read a runtime zip's two listed products as its full device "
            "coverage and wrote a wrong compatibility rule. The zip held builds for "
            "six devices."
        ),
    },
    {
        "id": "app-catalogue-has-no-minimum-firmware",
        "applies_to": "*",
        "triggers": ["app_catalogue"],
        "severity": "warning",
        "text": (
            "The App Hub catalogue has no minimum u-OS version, and it keeps old app "
            "versions that no longer install or start on current firmware. Before "
            "recommending a version, read the app's release notes on the Support "
            "Center (support_search with the app name and 'Release notes'). Their "
            "device compatibility table gives the minimum u-OS per device."
        ),
        "observed": (
            "Agent recommended an app version from the catalogue that stops starting "
            "after a u-OS upgrade."
        ),
    },
    {
        "id": "codesys-runtime-is-not-in-the-app-hub",
        "applies_to": "*",
        "triggers": ["app_catalogue"],
        "severity": "info",
        "text": (
            "The CODESYS runtime is not in the App Hub catalogue. It ships as one "
            ".swu per device inside Support Center zips: support_search with "
            "'CODESYS Control SL runtime', then support_zip_contents to find the "
            "device's .swu."
        ),
        "observed": "Agent searched the App Hub for CODESYS and reported it unavailable.",
    },
]


# ---------------------------------------------------------------------------
# Version predicate
# ---------------------------------------------------------------------------

# Two-character operators must be tried first so ">=" is not read as ">".
_OPERATORS: tuple[str, ...] = (">=", "<=", "==", "!=", ">", "<")


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """Extract a dotted numeric version from a string.

    Lenient on purpose: device firmware strings carry prefixes and suffixes that
    are not ours to predict, so the first dotted numeric run wins.
    """
    if not text:
        return None
    match = re.search(r"(\d+(?:\.\d+)*)", str(text))
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def _pad(left: tuple[int, ...], right: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Zero-pad the shorter tuple so 2.7 and 2.7.0 compare equal."""
    width = max(len(left), len(right))
    return (
        left + (0,) * (width - len(left)),
        right + (0,) * (width - len(right)),
    )


def version_matches(version: str | None, spec: str) -> bool | None:
    """Test a device version against a spec such as '>=2.3.0' or '>=2.1.0,<2.9.0'.

    Clauses are comma separated and all must hold. A bare version means '>='.

    Returns True or False, or None when the device version is unknown -- the
    caller decides what to do with an unverifiable entry rather than this
    function guessing.
    """
    spec = (spec or "*").strip()
    if spec in ("", "*"):
        return True

    current = parse_version(version)
    if current is None:
        return None

    for raw_clause in spec.split(","):
        clause = raw_clause.strip()
        if not clause:
            continue

        operator = ">="
        remainder = clause
        for candidate in _OPERATORS:
            if clause.startswith(candidate):
                operator = candidate
                remainder = clause[len(candidate):]
                break

        target = parse_version(remainder)
        if target is None:
            continue

        left, right = _pad(current, target)
        if operator == ">=":
            held = left >= right
        elif operator == "<=":
            held = left <= right
        elif operator == ">":
            held = left > right
        elif operator == "<":
            held = left < right
        elif operator == "==":
            held = left == right
        else:
            held = left != right

        if not held:
            return False

    return True


# ---------------------------------------------------------------------------
# Model predicate
# ---------------------------------------------------------------------------


def model_matches(model: str | None, patterns: object) -> bool | None:
    """Test a device product type against an entry's `models` list.

    Matching is a case-insensitive substring test, so 'UC20-M3000' matches a
    product type of 'UC20-M3000' and an order code that embeds it. Order codes are
    accepted as patterns for the same reason.

    Returns True when the entry is unscoped or the model matches, False on a clear
    mismatch, and None when the entry is model-scoped but the device model is
    unknown -- the caller decides what to do with an unverifiable entry rather
    than this function guessing.
    """
    if not patterns:
        return True
    if not isinstance(patterns, list):
        return True
    if not model:
        return None

    haystack = str(model).casefold()
    return any(str(pattern).casefold() in haystack for pattern in patterns)


# ---------------------------------------------------------------------------
# Loading and selection
# ---------------------------------------------------------------------------

_REQUIRED_FIELDS: tuple[str, ...] = ("id", "applies_to", "triggers", "severity", "text")


def _is_valid(entry: object) -> bool:
    """Reject malformed entries rather than letting them reach the model."""
    if not isinstance(entry, dict):
        return False
    if any(field not in entry for field in _REQUIRED_FIELDS):
        return False
    if entry.get("severity") not in SEVERITIES:
        return False
    return isinstance(entry.get("triggers"), list)


def load_entries() -> list[dict[str, object]]:
    """Return the nuance entries, applying an external override if one is set.

    UOS_NUANCE_FILE may point at a JSON file holding either a bare list of
    entries or {"entries": [...]}. Entries sharing an id with a built-in replace
    it; new ids are appended. This exists so a deployed bundle can be corrected
    in the field without waiting for a release.

    A broken override never takes the server down. This is an advisory
    subsystem: on any failure it falls back to the built-in set.
    """
    entries = [entry for entry in ENTRIES if _is_valid(entry)]

    override_path = os.environ.get("UOS_NUANCE_FILE", "").strip()
    if not override_path:
        return entries

    try:
        with open(override_path, encoding="utf-8") as handle:
            loaded = json.load(handle)
    except (OSError, ValueError):
        return entries

    if isinstance(loaded, dict):
        loaded = loaded.get("entries")
    if not isinstance(loaded, list):
        return entries

    by_id = {str(entry["id"]): entry for entry in entries}
    for candidate in loaded:
        if _is_valid(candidate):
            by_id[str(candidate["id"])] = candidate
    return list(by_id.values())


def select(
    triggers: list[str] | tuple[str, ...],
    version: str | None = None,
    model: str | None = None,
) -> list[dict[str, object]]:
    """Return entries matching any of the given triggers, the version and the model.

    An entry whose version or model cannot be verified is still returned, carrying
    version_unverified or model_unverified, because withholding a blocker is worse
    than showing one that may not apply. A clear mismatch on either is dropped.
    """
    wanted = set(triggers)
    selected: list[dict[str, object]] = []

    for entry in load_entries():
        entry_triggers = entry.get("triggers")
        if not isinstance(entry_triggers, list) or not wanted.intersection(entry_triggers):
            continue

        verdict = version_matches(version, str(entry.get("applies_to", "*")))
        if verdict is False:
            continue

        model_verdict = model_matches(model, entry.get("models"))
        if model_verdict is False:
            continue

        item: dict[str, object] = {
            "id": entry["id"],
            "severity": entry["severity"],
            "applies_to": entry["applies_to"],
            "text": entry["text"],
        }
        if entry.get("models"):
            item["models"] = entry["models"]
        if verdict is None:
            item["version_unverified"] = True
        if model_verdict is None:
            item["model_unverified"] = True
        selected.append(item)

    order = {name: index for index, name in enumerate(SEVERITIES)}
    selected.sort(key=lambda item: order.get(str(item["severity"]), len(SEVERITIES)))
    return selected


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_markdown() -> str:
    """Render the nuance set as Markdown.

    Used by the server's resource and by build.ps1 to generate the shipped
    steering file, so the two can never disagree.
    """
    lines: list[str] = [
        "# u-OS Nuance",
        "",
        f"Schema {SCHEMA}, updated {UPDATED}.",
        "",
        "Behavioural rules and traps for u-OS that are not discoverable through the",
        "API. Reference data (part numbers, app catalogue, per-device version",
        "matrices) is deliberately not here -- see the u-OS wiki, which is maintained.",
        "",
    ]

    for severity in SEVERITIES:
        matching = [entry for entry in load_entries() if entry.get("severity") == severity]
        if not matching:
            continue
        lines.append(f"## {severity.capitalize()}")
        lines.append("")
        for entry in matching:
            applies = entry.get("applies_to", "*")
            scope = "all versions" if applies in ("*", "") else f"u-OS {applies}"
            models = entry.get("models")
            if isinstance(models, list) and models:
                scope += ", " + ", ".join(str(name) for name in models) + " only"
            lines.append(f"### {entry['id']}")
            lines.append("")
            lines.append(f"Applies to: {scope}")
            lines.append("")
            lines.append(str(entry["text"]))
            lines.append("")

    return "\n".join(lines)


if __name__ == "__main__":
    # sys.stdout.write rather than print: the project's ruff config bans print (T20).
    sys.stdout.write(render_markdown())
