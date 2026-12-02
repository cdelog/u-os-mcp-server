# SPDX-FileCopyrightText: 2026 Christopher Deloglos
#
# SPDX-License-Identifier: MIT
"""Offline self-check for device configuration. No device or network is contacted.

Run from the repository root:  .venv\\Scripts\\python.exe check_devices.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile

import httpx

os.environ.pop("UOS_DEVICES_FILE", None)
os.environ.update(
    UOS_BASE_URL="https://10.0.0.1",
    UOS_CLIENT_ID="env-id",
    UOS_CLIENT_SECRET="env-secret",
)

import uos_mcp_server as s  # imported after the environment is set, on purpose


def refused(call, *words: str) -> None:
    """Assert the call is refused with a message containing every word."""
    try:
        call()
    except (SystemExit, ValueError, s.ToolError) as exc:
        assert all(w in str(exc) for w in words), f"{words} not in: {exc}"
        return
    raise AssertionError(f"not refused: {words}")


def load(entries: object) -> dict[str, s.Device]:
    """Load a devices file holding these entries."""
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(entries, f)
    os.environ["UOS_DEVICES_FILE"] = f.name
    try:
        return s._load_devices()
    finally:
        del os.environ["UOS_DEVICES_FILE"]
        os.unlink(f.name)


# No devices file: the UOS_* variables are one device, used without naming it.
assert list(s.DEVICES) == ["default"]
assert s._device(None).url == "https://10.0.0.1"

s.DEVICES = load({
    "wea": {
        "url": "https://10.0.0.1", "client_id": "wea-id", "client_secret": "wea-secret",
        "ssh_password": "wea-pw",
    },
    "m4000": {"url": "https://10.0.0.2", "ssh_user": "root", "ssh_password": "m4-pw"},
    "plc": {"url": "https://10.0.0.3", "client_id": "plc-id", "client_secret": "plc-secret"},
})
assert s.DEVICES["m4000"].ssh_user == "root"
assert s.DEVICES["wea"].ssh_user == "admin", "ssh_user default lost"

# Several devices: no guessing, and a wrong name lists the right ones.
refused(lambda: s._device(None), "wea, m4000, plc")
refused(lambda: s._device("plc9"), "plc9", "wea, m4000, plc")
assert s._device("m4000").url == "https://10.0.0.2"

# Config mistakes stop the server and name the device and the problem.
refused(lambda: load({"a": {"client_id": "i", "client_secret": "c"}}), "'a'", "url")
refused(
    lambda: load({"a": {"url": "https://x", "client_id": "i", "ssh_password": "p"}}),
    "'a'", "both 'client_id' and 'client_secret'",
)
refused(lambda: load({"a": {"url": "https://x"}}), "'a'", "API client", "SSH login")
refused(lambda: load({"a": {"url": "https://x", "password": "p"}}), "'a'", "unknown", "password")
refused(lambda: load([]), "expected an object")
os.environ.pop("UOS_BASE_URL")
refused(s._load_devices, "UOS_* environment variables", "url")
os.environ["UOS_BASE_URL"] = "https://10.0.0.1"

# Each device logs in at its own URL with its own client, and keeps its own token.
logins: list[tuple[str, str]] = []


def token_endpoint(request: httpx.Request) -> httpx.Response:
    logins.append((request.url.host, request.headers["authorization"]))
    return httpx.Response(200, json={"access_token": f"tok-{request.url.host}"})


async def get_tokens() -> list[str]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(token_endpoint)) as client:
        wea, plc = s.DEVICES["wea"], s.DEVICES["plc"]
        return [
            await s._get_token(client, wea),
            await s._get_token(client, plc),
            await s._get_token(client, wea),
        ]


assert asyncio.run(get_tokens()) == ["tok-10.0.0.1", "tok-10.0.0.3", "tok-10.0.0.1"]
assert [host for host, _ in logins] == ["10.0.0.1", "10.0.0.3"], "token not cached per device"
assert logins[0][1] != logins[1][1], "both devices logged in with the same client"

# A missing half fails only the tools that need it, and names the device.
refused(lambda: asyncio.run(s._get_token(None, s.DEVICES["m4000"])), "'m4000'", "API client")
no_ssh = asyncio.run(s._ssh_run(s.DEVICES["plc"], "true", 5))
assert "'plc'" in no_ssh["error"] and "ssh_password" in no_ssh["error"], no_ssh

# Nuance is filtered against the firmware of the device that was asked.
nameplate = {"ManufacturerProductType": "UC20-M4000", "SoftwareVersion": "2.8.0"}
noted = asyncio.run(s._attach_nuance(s.DEVICES["wea"], nameplate, "firmware_update"))
assert s.DEVICES["wea"].identity["model"] == "UC20-M4000"
assert s.DEVICES["plc"].identity["checked"] is False, "identity leaked to another device"
if s.uos_nuance is not None:
    ids = [n["id"] for n in noted.get("nuance", [])]
    assert "uos-280-withdrawn-on-m3000-m4000" in ids, ids

# list_devices shows names and URLs, never credentials.
listed = json.dumps(asyncio.run(s.list_devices()))
assert all(name in listed for name in ("wea", "m4000", "plc")), listed
for secret in ("wea-id", "wea-secret", "wea-pw", "m4-pw", "plc-id", "plc-secret"):
    assert secret not in listed, f"list_devices leaked {secret}"

# Every device tool takes the device parameter. list_devices and the Support
# Center tools talk to no device.
tools = asyncio.run(s.mcp.list_tools())
missing = [
    t.name for t in tools
    if t.name != "list_devices" and not t.name.startswith("support_")
    and "device" not in t.input_schema["properties"]
]
assert not missing, f"tools without a device parameter: {missing}"


# Device errors reach the model as text. The SDK hides any exception other than a
# ToolError behind a bare "Error executing tool <name>".
async def call_error(tool: str, args: dict[str, object]) -> str:
    try:
        await s.mcp.call_tool(tool, args)
    except s.ToolError as exc:
        return str(exc)
    raise AssertionError(f"{tool} {args} did not fail")


assert "wea, m4000, plc" in asyncio.run(call_error("get_system_info", {}))
unknown = asyncio.run(call_error("ssh_exec", {"command": "x", "device": "plc9"}))
assert "No device named 'plc9'" in unknown, unknown
assert "'m4000'" in asyncio.run(call_error("get_network_state", {"device": "m4000"}))

sys.stdout.write(f"check_devices: all checks passed ({len(tools)} tools)\n")
