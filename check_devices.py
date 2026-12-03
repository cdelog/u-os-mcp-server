# SPDX-FileCopyrightText: 2026 Christopher Deloglos
#
# SPDX-License-Identifier: MIT
"""Offline self-check for connecting devices. No device or network is contacted.

Run from the repository root:  .venv\\Scripts\\python.exe check_devices.py
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import sys

import httpx

# A config left over from before connect_device. The server must say these are
# ignored, by name, without ever repeating their values.
os.environ["UOS_CLIENT_SECRET"] = "retired-secret"

import uos_mcp_server as s  # imported after the environment is set, on purpose


def refused(call, *words: str) -> str:
    """Assert the call is refused with a message containing every word."""
    try:
        call()
    except (ValueError, s.ToolError) as exc:
        assert all(w in str(exc) for w in words), f"{words} not in: {exc}"
        return str(exc)
    raise AssertionError(f"not refused: {words}")


def connect(**kwargs: object) -> dict:
    return asyncio.run(s.connect_device(**kwargs))


def use_http(handler) -> None:
    """Route every device request through handler instead of the network."""
    s._client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))


# The real verification contacts the device; the registration tests stub it so they
# stay offline. It is tested on its own further down.
real_verify = s._verify_connection


async def fake_verify(dev: s.Device) -> dict:
    checked = {}
    if dev.has_api:
        checked["api_client"] = True
    if dev.has_login:
        checked["ssh"] = True
    return checked


s._verify_connection = fake_verify

# Nothing is connected at startup, and the old variables are named, not trusted.
assert s.DEVICES == {}
retired = refused(lambda: s._device(None), "connect_device", "UOS_CLIENT_SECRET")
assert "retired-secret" not in retired, retired

# Whatever the user typed or pasted becomes scheme://host[:port].
assert s._device_url(" 10.0.0.1 ") == "https://10.0.0.1"
assert s._device_url("https://10.0.0.2/#/dashboard") == "https://10.0.0.2"
assert s._device_url("http://plc.local:8443/x?y") == "http://plc.local:8443"
assert s._device_url("https://admin:pw@10.0.0.9/") == "https://10.0.0.9", "kept a login"
assert s._device_url("https://10.0.0.5:443") == "https://10.0.0.5", "default https port kept"
assert s._device_url("http://10.0.0.5:80") == "http://10.0.0.5", "default http port kept"
assert s._device_url("https://10.0.0.5:8443") == "https://10.0.0.5:8443", "real port lost"
assert s._device_url("https://[fe80::1]:443") == "https://[fe80::1]", "ipv6 default port"
refused(lambda: s._device_url(""), "not a device address")
refused(lambda: s._device_url("ftp://10.0.0.1"), "not a device address")
refused(lambda: s._device_url("10.0.0.1:port"), "not a device address")

# Connecting checks the login it is given, and keeps it out of the result.
refused(lambda: connect(url="10.0.0.1", client_id="only-id"), "both client_id")
refused(lambda: connect(url="10.0.0.1"), "password")
wea = connect(url="10.0.0.1", password="wea-pw", client_id="wea-id", client_secret="wea-sec")
assert wea["device"] == "10.0.0.1", "default name is not the host"
assert wea["api_client"] is True and wea["ssh"] is True, wea
assert "next" not in wea and "replaced" not in wea, wea
m4 = connect(url="10.0.0.2", device="m4000", username="root", password="m4-pw")
assert m4["ssh"] is True and m4["api_client"] is False, m4
assert "create_api_client" in m4["next"], m4
plc = connect(url="https://10.0.0.3", device="plc", client_id="plc-id", client_secret="plc-sec")
assert plc["api_client"] is True and plc["ssh"] is False, plc
assert s.DEVICES["m4000"].username == "root"
assert s.DEVICES["10.0.0.1"].username == "admin", "username default lost"

# Several devices: no guessing, and a wrong name lists the right ones.
refused(lambda: s._device(None), "10.0.0.1, m4000, plc")
refused(lambda: s._device("plc9"), "plc9", "10.0.0.1, m4000, plc")
assert s._device("m4000").url == "https://10.0.0.2"

# Each device logs in at its own URL with its own client, and keeps its own token.
for d in s.DEVICES.values():
    d.token.update(access_token=None, expires_at=0.0)
logins: list[tuple[str, str]] = []


def token_endpoint(request: httpx.Request) -> httpx.Response:
    logins.append((request.url.host, request.headers["authorization"]))
    return httpx.Response(200, json={"access_token": f"tok-{request.url.host}"})


async def get_tokens() -> list[str]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(token_endpoint)) as client:
        first, plc = s.DEVICES["10.0.0.1"], s.DEVICES["plc"]
        return [
            await s._get_token(client, first),
            await s._get_token(client, plc),
            await s._get_token(client, first),
        ]


assert asyncio.run(get_tokens()) == ["tok-10.0.0.1", "tok-10.0.0.3", "tok-10.0.0.1"]
assert [host for host, _ in logins] == ["10.0.0.1", "10.0.0.3"], "token not cached per device"
assert logins[0][1] != logins[1][1], "both devices logged in with the same client"

# A missing half fails only the tools that need it, and names the device.
refused(
    lambda: asyncio.run(s._get_token(None, s.DEVICES["m4000"])), "'m4000'", "create_api_client",
)
no_login = asyncio.run(s._ssh_run(s.DEVICES["plc"], "true", 5))
assert "'plc'" in no_login["error"] and "connect_device" in no_login["error"], no_login

# A list body is wrapped under "items", so the SDK does not stream it as loose
# objects; an empty write body becomes an explicit ack instead of null.
def hub_endpoint(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/oauth2/token":
        return httpx.Response(200, json={"access_token": "tok"})
    if request.method == "GET":
        return httpx.Response(200, json=[{"key": "a"}, {"key": "b"}])
    return httpx.Response(200)


use_http(hub_endpoint)
s.DEVICES["plc"].token.update(access_token="tok", expires_at=9e9)
listed_vars = asyncio.run(s._request(s.DEVICES["plc"], "GET", "/u-os-hub/api/v1/x/variables"))
assert listed_vars == {"items": [{"key": "a"}, {"key": "b"}]}, listed_vars
ack = asyncio.run(s._request(s.DEVICES["plc"], "POST", "/u-os-hub/api/v1/x/y", json_body={"v": 1}))
assert ack == {"status": 200, "ok": True}, ack

# A "skipped journal entry" is unwrapped to its real message and priority, so it
# does not read as a parse failure in this server.
raw = json.dumps({"MESSAGE": "No pending erase.", "PRIORITY": "6", "_TRANSPORT": "kernel"})


def log_endpoint(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/oauth2/token":
        return httpx.Response(200, json={"access_token": "tok"})
    return httpx.Response(200, json={"items": [
        {"message": f"skipped journal entry: {raw}", "source": {"id": "u-os-adm"}},
        {"message": "plain line", "source": {"id": "nginx"}},
    ]})


use_http(log_endpoint)
entries = asyncio.run(s.get_logging_entries(sources=["u-os-adm"], device="plc"))
assert entries["items"][0]["message"] == "No pending erase.", entries["items"][0]
assert entries["items"][0]["priority"] == "6", entries["items"][0]
assert entries["items"][1]["message"] == "plain line", entries["items"][1]

# Nuance is filtered against the firmware of the device that was asked.
nameplate = {"ManufacturerProductType": "UC20-M4000", "SoftwareVersion": "2.8.0"}
noted = asyncio.run(s._attach_nuance(s.DEVICES["10.0.0.1"], nameplate, "firmware_update"))
assert s.DEVICES["10.0.0.1"].identity["model"] == "UC20-M4000"
assert s.DEVICES["plc"].identity["checked"] is False, "identity leaked to another device"
if s.uos_nuance is not None:
    ids = [n["id"] for n in noted.get("nuance", [])]
    assert "uos-280-withdrawn-on-m3000-m4000" in ids, ids

# A swap: a new device at the same address replaces the old one under any name,
# and nothing cached about the old one survives.
swapped = connect(url="https://10.0.0.1/", device="wl2000", password="wl-pw")
assert swapped["replaced"] == ["10.0.0.1"], swapped
assert "10.0.0.1" not in s.DEVICES
assert s.DEVICES["wl2000"].identity["model"] is None, "identity survived the swap"
assert s.DEVICES["wl2000"].token["access_token"] is None, "token survived the swap"
again = connect(url="10.0.0.4", device="wl2000", password="wl-pw")
assert again["replaced"] == ["wl2000"] and s.DEVICES["wl2000"].url == "https://10.0.0.4"

# list_devices shows names and URLs, never credentials.
listed = json.dumps(asyncio.run(s.list_devices()))
assert all(name in listed for name in ("wl2000", "m4000", "plc")), listed
for secret in ("wea-pw", "wea-sec", "m4-pw", "plc-sec", "wl-pw"):
    assert secret not in listed, f"list_devices leaked {secret}"

# Real verification: a bad login raises and names the device, and the device is not
# registered; a good one reports which logins were proven.
async def bad_ssh(dev, command, timeout, stdin=None):
    return {"error": "SSH connection failed: [Errno 11001] getaddrinfo failed", "exit_status": -1}


s._verify_connection = real_verify
s._ssh_run = bad_ssh
before = dict(s.DEVICES)
bad_host = "not-a-device.invalid"
refused(lambda: connect(url=bad_host, password="p"), "Could not log in", bad_host)
assert set(s.DEVICES) == set(before), "a device that failed verification was registered"


async def ok_ssh(dev, command, timeout, stdin=None):
    return {"stdout": "", "stderr": "", "exit_status": 0}


s._ssh_run = ok_ssh
use_http(lambda request: httpx.Response(200, json={"access_token": "tok"}))
proven = asyncio.run(real_verify(s.Device(name="x", url="https://x", password="p", client_id="i",
                                          client_secret="c")))
assert proven == {"api_client": True, "ssh": True}, proven
s._verify_connection = fake_verify

# A token from a device that has since been swapped out answers 401. The cached
# token is dropped and a new one asked for once, and a refused client says why.
calls: list[str] = []


def swapped_out(request: httpx.Request) -> httpx.Response:
    calls.append(request.url.path)
    if request.url.path == "/oauth2/token":
        return httpx.Response(401, json={"error": "invalid_client"})
    return httpx.Response(401)


s.DEVICES["plc"].token.update(access_token="stale", expires_at=9e9)
use_http(swapped_out)
swap_error = refused(
    lambda: asyncio.run(s._request(s.DEVICES["plc"], "GET", "/u-os-adm/api/v1/system/info")),
    "'plc'", "refused API client", "connect_device",
)
assert calls == ["/u-os-adm/api/v1/system/info", "/oauth2/token"], calls
assert "plc-sec" not in swap_error, "error leaked the client secret"

# create_api_client: the password goes to sudo on stdin, never on the command line,
# and the secret goes into the server, never into the result.
for host, expected in (("DESKTOP-AB12", "uos_mcp_desktop_ab12"), ("--", "uos_mcp")):
    s.socket.gethostname = lambda h=host: h
    assert s._api_client_id() == expected, s._api_client_id()
s.socket.gethostname = lambda: "x" * 80 + "-"
assert re.fullmatch(r"[a-z]([a-z0-9_]{0,61}[a-z0-9])?", s._api_client_id()), s._api_client_id()
s.socket.gethostname = lambda: "Engineering-PC"
name = "uos_mcp_engineering_pc"
s._CLIENT_READY_SECONDS = 3

minted = "ab" * 32
ssh_calls: list[tuple[str, str | None]] = []
ssh_replies: list[dict] = []


async def fake_ssh(dev, command: str, timeout: int, stdin: str | None = None) -> dict:
    ssh_calls.append((command, stdin))
    return ssh_replies.pop(0)


def printed(source: str, client: str, secret: str) -> dict:
    out = f"SOURCE={source}\nCLIENT_ID={client}\nCLIENT_SECRET={secret}\n"
    return {"stdout": out, "stderr": "", "exit_status": 0}


s._ssh_run = fake_ssh
token_attempts: list[str] = []
accepted_secrets: set[str] = set()


def iam_endpoint(request: httpx.Request) -> httpx.Response:
    token_attempts.append(base64.b64decode(request.headers["authorization"].split()[1]).decode())
    if len(token_attempts) == 1:  # a 2.12 IAM has not read its folder yet
        return httpx.Response(401, json={"error": "invalid_client"})
    if token_attempts[-1].split(":", 1)[1] in accepted_secrets:
        return httpx.Response(200, json={"access_token": "tok-new"})
    return httpx.Response(401, json={"error": "invalid_client"})


use_http(iam_endpoint)
accepted_secrets.add(minted)
ssh_replies.append(printed("created", name, minted))
made = asyncio.run(s.create_api_client("m4000"))
command, stdin = ssh_calls[-1]
assert command.startswith("sudo -S -p '' sh -c "), command
assert "m4-pw" not in command and stdin == "m4-pw\n", "password not on stdin only"
assert "reuse=1" in command, "first try does not reuse a stored client"
assert f"{s._IAM_CLIENT_DIR}/{name}.json" in command and s._HYDRA_ADMIN in command, command
assert all(scope in command for scope in s._OAUTH_SCOPES.split()), "scope missing"
assert minted not in json.dumps(made), "create_api_client returned the secret"
assert made == {
    "device": "m4000", "client": name, "client_id": name, "api_client": True, "reused": False,
}, made
m4000 = s.DEVICES["m4000"]
assert (m4000.client_id, m4000.client_secret) == (name, minted)
assert token_attempts[-1] == f"{name}:{minted}", "token not asked for with the new client"
assert m4000.token["access_token"] == "tok-new"

# A stored client is reused. One the device no longer accepts is replaced.
ssh_replies.append(printed("reused", "hydra-uuid", minted))
assert asyncio.run(s.create_api_client("m4000"))["reused"] is True
assert len(ssh_calls) == 2, "a working stored client was replaced"
fresh = "cd" * 32
accepted_secrets.add(fresh)
ssh_replies += [
    printed("reused", "hydra-uuid", "deleted-in-web-ui"), printed("created", "new", fresh),
]
replaced = asyncio.run(s.create_api_client("m4000"))
assert "reuse=0" in ssh_calls[-1][0] and replaced["reused"] is False, replaced
assert m4000.client_secret == fresh

# Its failures name the way out, and never echo stdout, which may hold the secret.
ssh_replies.append({"error": "SSH connection failed: refused", "exit_status": -1})
refused(lambda: asyncio.run(s.create_api_client("m4000")), "SSH enabled", "web UI")
ssh_replies.append({"stdout": "", "stderr": "", "exit_status": s._NO_CLIENT_ROUTE})
refused(lambda: asyncio.run(s.create_api_client("m4000")), "no known way", "web UI")
not_admin = "admin is not in the sudoers file"
ssh_replies.append({**printed("created", name, minted), "stderr": not_admin, "exit_status": 1})
sudo_error = refused(lambda: asyncio.run(s.create_api_client("m4000")), "sudoers", "admin rights")
assert minted not in sudo_error, "a failure leaked stdout"
refused(lambda: asyncio.run(s.create_api_client("plc")), "username and password")

# ssh_exec rewrites a sudo command to feed the login password on stdin.
assert s._with_sudo_password("sudo docker ps", "m4-pw") == ("sudo -S -p '' docker ps", "m4-pw\n")
assert s._with_sudo_password("ls /tmp", "m4-pw") == ("ls /tmp", None), "non-sudo rewritten"
assert s._with_sudo_password("a | sudo b", "pw")[0] == "a | sudo -S -p '' b", "piped sudo missed"
assert s._with_sudo_password("sudo x", "")[0] == "sudo x", "rewrote with no password to feed"

# support_search rejects an unknown result type and names the real ones.
refused(
    lambda: asyncio.run(s.support_search("x", types=["Documentation"])),
    "Unknown result type", "OnlineDocumentation",
)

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


assert "m4000, plc, wl2000" in asyncio.run(call_error("get_system_info", {}))
unknown = asyncio.run(call_error("ssh_exec", {"command": "x", "device": "plc9"}))
assert "No device named 'plc9'" in unknown, unknown
assert "not a device address" in asyncio.run(call_error("connect_device", {"url": "ftp://x"}))

sys.stdout.write(f"check_devices: all checks passed ({len(tools)} tools)\n")
