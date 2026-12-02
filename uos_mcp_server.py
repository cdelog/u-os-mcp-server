# SPDX-FileCopyrightText: 2026 Christopher Deloglos
#
# SPDX-License-Identifier: MIT
"""Unofficial, community-made MCP server for Weidmueller u-OS devices.

Not affiliated with, endorsed by or supported by Weidmueller.

Exposes all endpoints as MCP tools.  Authenticates via OAuth2 client
credentials.  Credentials for one device come from environment variables set in
mcp.json; several devices come from the JSON file named by UOS_DEVICES_FILE.
"""
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "mcp[cli]>=1.0.0",
#     "httpx>=0.27.0",
#     "asyncssh>=2.14.0",
#     "pypdf>=5.0.0",
# ]
# ///

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
import re
import time
import zipfile
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import unquote, urlparse

import asyncssh
import httpx

# Context is resolved from the annotation at runtime to inject it into tools, so it
# must stay a real import, not a TYPE_CHECKING one.
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

if TYPE_CHECKING:
    from collections.abc import Callable

# Ships next to this file. Optional import so a bare single-file download of
# uos_mcp_server.py still runs, just without nuance.
try:
    import uos_nuance
except ImportError:  # pragma: no cover - data module not alongside the server
    uos_nuance = None  # type: ignore[assignment]

# Optional for the same reason: without it downloads still work, PDFs stay PDFs.
try:
    import pypdf
except ImportError:  # pragma: no cover - not installed
    pypdf = None  # type: ignore[assignment]

# Kept in step with pyproject.toml by build.ps1. Also the version that deploy.ps1
# reports for an installed bundle.
__version__ = "1.7.0"

# ---------------------------------------------------------------------------
# Devices
#
# One device from the UOS_* environment variables, or several from the JSON file
# named by UOS_DEVICES_FILE. Each device carries its own token and identity
# cache, so parallel calls to different devices never share a login, and nuance
# is filtered against the firmware of the device that was actually asked.
# ---------------------------------------------------------------------------

_DEVICE_FIELDS = (
    "url", "client_id", "client_secret", "ssh_user", "ssh_password", "ssh_key_path",
)


@dataclass
class Device:
    """One u-OS device: where it is, how to log in, and what is cached about it."""

    name: str
    url: str = ""
    client_id: str = ""
    client_secret: str = ""
    ssh_user: str = "admin"
    ssh_password: str = ""
    ssh_key_path: str = ""
    token: dict[str, Any] = field(
        default_factory=lambda: {"access_token": None, "expires_at": 0.0},
    )
    identity: dict[str, Any] = field(
        default_factory=lambda: {
            "firmware_version": None,
            "model": None,
            "checked": False,
            "last_attempt": 0.0,
        },
    )

    @property
    def has_api(self) -> bool:
        """The REST tools need the API client."""
        return bool(self.client_id and self.client_secret)

    @property
    def has_ssh(self) -> bool:
        """Only ssh_exec needs the SSH login."""
        return bool(self.ssh_password or self.ssh_key_path)


def _make_device(name: str, settings: dict[str, Any], source: str) -> Device:
    """Build one device, refusing to start on a config mistake and naming it."""
    unknown = sorted(set(settings) - set(_DEVICE_FIELDS))
    dev = Device(name=name, **{k: str(v) for k, v in settings.items() if k not in unknown and v})
    if unknown:
        problem = f"unknown field(s) {', '.join(unknown)}"
    elif not dev.url:
        problem = "missing 'url'"
    elif bool(dev.client_id) != bool(dev.client_secret):
        problem = "set both 'client_id' and 'client_secret', or neither"
    elif not (dev.has_api or dev.has_ssh):
        problem = (
            "needs an API client (client_id and client_secret) "
            "or an SSH login (ssh_password or ssh_key_path)"
        )
    else:
        return dev
    msg = f"{source}: device '{name}': {problem}"
    raise SystemExit(msg)


def _load_devices() -> dict[str, Device]:
    """Read the devices file if UOS_DEVICES_FILE is set, else the UOS_* variables."""
    path = os.environ.get("UOS_DEVICES_FILE", "")
    if not path:
        env = {
            "url": os.environ.get("UOS_BASE_URL"),
            "client_id": os.environ.get("UOS_CLIENT_ID"),
            "client_secret": os.environ.get("UOS_CLIENT_SECRET"),
            "ssh_user": os.environ.get("UOS_SSH_USER"),
            "ssh_password": os.environ.get("UOS_SSH_PASSWORD"),
            "ssh_key_path": os.environ.get("UOS_SSH_KEY_PATH"),
        }
        return {"default": _make_device("default", env, "UOS_* environment variables")}

    try:
        # utf-8-sig: Notepad saves with a BOM, which plain utf-8 json.load rejects.
        with open(path, encoding="utf-8-sig") as f:
            entries = json.load(f)
    except (OSError, ValueError) as exc:
        msg = f"UOS_DEVICES_FILE '{path}': {exc}"
        raise SystemExit(msg) from exc
    if not isinstance(entries, dict) or not entries:
        msg = f"UOS_DEVICES_FILE '{path}': expected an object of device name to settings"
        raise SystemExit(msg)
    return {
        name: _make_device(name, settings if isinstance(settings, dict) else {}, path)
        for name, settings in entries.items()
    }


DEVICES: dict[str, Device] = _load_devices()

# Every tool takes this parameter. There is no implicit default once several
# devices are configured, so a system_reboot or factory_reset can never land on
# whichever device happened to be listed first.
DeviceName = Annotated[
    str | None,
    Field(
        description=(
            "Device name from list_devices. Required when more than one device "
            "is configured."
        ),
    ),
]


def _device(name: str | None) -> Device:
    """Pick the device a tool call is for. Refuses to guess between several.

    Raises ToolError, not ValueError: the SDK passes only a ToolError's message to
    the model. Anything else reaches it as a bare "Error executing tool".
    """
    if name is None and len(DEVICES) == 1:
        return next(iter(DEVICES.values()))
    if name is not None and name in DEVICES:
        return DEVICES[name]
    names = ", ".join(DEVICES)
    if name is None:
        msg = f"Several devices are configured. Pass device as one of: {names}."
    else:
        msg = f"No device named '{name}'. Configured devices: {names}."
    raise ToolError(msg)

_SUDO_INDICATORS: list[str] = [
    "a password is required",
    "a terminal is required to read the password",
    "sudo: no password was provided",
    "Sorry, try again",
]

# Commands that mean the caller is trying to install or build application
# software on the device itself. There is no package manager on a read-only Yocto
# rootfs, so these do not fail in a way that explains itself: `apt: not found`
# reads like a missing tool rather than the wrong approach entirely.
#
# Matched on intent, not on outcome. Attaching app_deployment nuance to every
# ssh_exec call would be noise; attaching it here puts the correction exactly
# where the wrong turn happens, the way sudo guidance already works.
_NATIVE_INSTALL_HINTS = re.compile(
    r"\b(apt|apt-get|aptitude|opkg|dnf|yum|zypper|apk\s+add|emerge"
    r"|pip3?\s+install|npm\s+(i|install)\s+(-g|--global)|cargo\s+install"
    r"|make\s+install|cmake|configure\s*&&|gcc|g\+\+"
    r"|systemctl\s+(enable|link))\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# OAuth2 token management
# ---------------------------------------------------------------------------

_OAUTH_SCOPES: str = (
    "u-os-adm.logging.readonly "
    "u-os-adm.network.readonly "
    "u-os-adm.network.readwrite "
    "u-os-adm.recovery.readwrite "
    "u-os-adm.security.readonly "
    "u-os-adm.security.readwrite "
    "u-os-adm.system.readonly "
    "u-os-adm.system.readwrite "
    "u-os-adm.update.readonly "
    "u-os-adm.update.readwrite "
    "hub.variables.readonly "
    "hub.variables.readwrite"
)


async def _get_token(client: httpx.AsyncClient, dev: Device) -> str:
    """Return a valid bearer token for this device, refreshing if expired."""
    cache = dev.token
    if cache["access_token"] and time.time() < cache["expires_at"] - 30:
        return cache["access_token"]
    if not dev.has_api:
        msg = (
            f"No API client configured for device '{dev.name}'. Add client_id and "
            "client_secret to use the REST tools. ssh_exec works without them."
        )
        raise ToolError(msg)

    import base64

    creds = base64.b64encode(
        f"{dev.client_id}:{dev.client_secret}".encode(),
    ).decode()
    resp = await client.post(
        f"{dev.url}/oauth2/token",
        headers={
            "Authorization": f"Basic {creds}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        content=f"grant_type=client_credentials&scope={_OAUTH_SCOPES}",
    )
    resp.raise_for_status()
    data = resp.json()
    cache["access_token"] = data["access_token"]
    cache["expires_at"] = time.time() + data.get("expires_in", 3600)
    return cache["access_token"]


def _client() -> httpx.AsyncClient:
    """Create an httpx client that ignores self-signed certs."""
    return httpx.AsyncClient(verify=False, timeout=30.0)


async def _request(
    dev: Device,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    content_type: str | None = None,
) -> Any:
    """Make an authenticated request to a u-OS device."""
    async with _client() as client:
        token = await _get_token(client, dev)
        headers: dict[str, str] = {"Authorization": f"Bearer {token}"}
        if content_type:
            headers["Content-Type"] = content_type

        url = f"{dev.url}{path}"

        if method == "GET":
            resp = await client.get(url, headers=headers, params=params)
        elif method == "POST":
            resp = await client.post(
                url, headers=headers, json=json_body, params=params,
            )
        elif method == "PUT":
            resp = await client.put(url, headers=headers, json=json_body)
        elif method == "PATCH":
            if content_type:
                resp = await client.patch(
                    url,
                    headers=headers,
                    content=json.dumps(json_body) if json_body else None,
                )
            else:
                resp = await client.patch(url, headers=headers, json=json_body)
        elif method == "DELETE":
            resp = await client.delete(url, headers=headers)
        else:
            msg = f"Unsupported method: {method}"
            raise ValueError(msg)

        if resp.status_code >= 400:
            return {
                "error": True,
                "status": resp.status_code,
                "body": resp.text,
            }

        ct = resp.headers.get("content-type", "")
        if "application/json" in ct:
            return resp.json()
        if resp.status_code in (202, 204):
            return {
                "status": resp.status_code,
                "message": "Accepted",
                "location": resp.headers.get("location"),
            }
        return resp.text


def _build_sudo_guidance(user: str, host: str) -> str:
    """Build the sudo guidance message returned when passwordless sudo is missing."""
    return (
        "This command requires root privileges, but passwordless sudo is not "
        "enabled for the SSH user. This is a security feature — the user must "
        "manually SSH into the device to enable it.\n\n"
        "Tell the user to run the following commands:\n\n"
        f"  ssh {user}@{host}\n\n"
        "Then enable passwordless sudo:\n\n"
        f"  sudo sh -c 'echo \"{user} ALL=(ALL) NOPASSWD: ALL\" "
        f"> /etc/sudoers.d/{user}-nopasswd && chmod 440 "
        f"/etc/sudoers.d/{user}-nopasswd'\n\n"
        "Once done, retry the command. When finished with privileged operations, "
        "disable it with:\n\n"
        f"  sudo rm /etc/sudoers.d/{user}-nopasswd\n"
    )


# ---------------------------------------------------------------------------
# Device nuance
#
# Nuance entries live in uos_nuance.py. They are attached to tool results at the
# point they are relevant rather than left in a resource the model may never read,
# and they are filtered against the device's real firmware version and product
# type so an agent sees what applies to the device in front of it.
# ---------------------------------------------------------------------------

# Matched against key names, not a fixed path. The exact field holding the
# firmware version is a u-OS API detail and pinning it here is the coupling this
# whole mechanism exists to avoid.
#
# Two tiers, because a single pattern containing a bare "version" also matches
# HardwareVersion. On the nameplate that key precedes SoftwareVersion, so a
# first-match-wins walk read a UC20-WL2000-AC on u-OS 2.8.0 as version 01.23.00
# and then filtered every version-scoped entry against 1.23.0. That does not
# degrade the filtering, it inverts it: entries scoped "<2.8.0" started matching
# and ">=2.3.0" stopped. A firmware-specific key must therefore always win over a
# same-named neighbour, whatever order the device returns them in.
_VERSION_KEY_STRONG = re.compile(r"firmware|software|os[_-]?version", re.IGNORECASE)
_VERSION_KEY_WEAK = re.compile(r"version", re.IGNORECASE)

# Keys that carry a dotted number which is definitely not the firmware version.
_VERSION_KEY_DENY = re.compile(
    r"hardware|manifest|schema|protocol|\bapi\b|kernel|python",
    re.IGNORECASE,
)

_MAX_VERSION_SEARCH_DEPTH = 6

# Product type, for entries scoped to particular models.
_MODEL_KEY_HINT = re.compile(r"product[_-]?type|model|order[_-]?code", re.IGNORECASE)


def _find_by_key(
    payload: Any,
    pattern: re.Pattern[str],
    accept: Callable[[str], bool],
    depth: int = 0,
) -> str | None:
    """Walk a response for the first string value under a matching key name."""
    if depth > _MAX_VERSION_SEARCH_DEPTH:
        return None

    if isinstance(payload, dict):
        for key, value in payload.items():
            name = str(key)
            if not isinstance(value, str) or _VERSION_KEY_DENY.search(name):
                continue
            if pattern.search(name) and accept(value):
                return value
        for value in payload.values():
            found = _find_by_key(value, pattern, accept, depth + 1)
            if found:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _find_by_key(value, pattern, accept, depth + 1)
            if found:
                return found

    return None


def _find_version(payload: Any) -> str | None:
    """Walk a response for a value that looks like a firmware version.

    Strong keys are searched across the whole payload before the weak fallback,
    so key ordering inside any single object cannot decide the answer.
    """
    if uos_nuance is None:
        return None

    def parses(value: str) -> bool:
        return uos_nuance.parse_version(value) is not None

    found = _find_by_key(payload, _VERSION_KEY_STRONG, parses)
    if found:
        return found
    return _find_by_key(payload, _VERSION_KEY_WEAK, parses)


def _find_model(payload: Any) -> str | None:
    """Walk a response for the device's product type or order code."""
    if uos_nuance is None:
        return None
    return _find_by_key(payload, _MODEL_KEY_HINT, lambda value: bool(value.strip()))


_VERSION_RETRY_SECONDS = 60.0


async def _device_identity(dev: Device) -> tuple[str | None, str | None]:
    """Return the device firmware version and product type, fetched once and cached.

    Cached like the OAuth token: nuance filtering runs on many tool calls and
    must not add a round trip to each one.

    A successful lookup is cached for the session. A failed one is retried at most
    once a minute, so a device that was briefly unreachable does not leave every
    entry marked unverified for the rest of the session, and an unreachable device
    does not cost a timeout on every call.
    """
    cache = dev.identity
    if cache["checked"]:
        return cache["firmware_version"], cache["model"]

    last_attempt = float(cache.get("last_attempt") or 0.0)
    if last_attempt and time.time() - last_attempt < _VERSION_RETRY_SECONDS:
        return None, None

    cache["last_attempt"] = time.time()
    try:
        info = await _request(dev, "GET", "/u-os-adm/api/v1/system/info")
        version = _find_version(info)
        model = _find_model(info)

        # The nameplate is the only place the product type appears, so it is
        # fetched whenever either value is still missing.
        if version is None or model is None:
            nameplate = await _request(dev, "GET", "/u-os-adm/api/v1/system/nameplate")
            version = version or _find_version(nameplate)
            model = model or _find_model(nameplate)
    except (httpx.HTTPError, OSError, ValueError, ToolError):
        return None, None

    if version is None and model is None:
        # The device answered but exposes nothing we recognise. Stop asking.
        cache["checked"] = True
        return None, None

    cache["firmware_version"] = version
    cache["model"] = model
    cache["checked"] = True
    return version, model


async def _attach_nuance(
    dev: Device, payload: Any, *triggers: str, force: bool = False,
) -> Any:
    """Attach nuance entries relevant to these triggers to a tool result.

    Only dict results are touched, so tool response shapes stay predictable. A
    payload that already carries the firmware version seeds the cache, which is
    why calling this from get_system_info costs no extra request.

    An error payload is normally left alone: decorating a 500 with device rules
    adds noise to a problem that has nothing to do with them. Pass force=True
    where the caller knows the guidance applies regardless of the outcome, as
    ssh_exec does for a native-install attempt that never reached the device.
    """
    if uos_nuance is None or not isinstance(payload, dict):
        return payload
    if payload.get("error") and not force:
        return payload

    version = _find_version(payload)
    model = _find_model(payload)
    cache = dev.identity
    if version and not cache["checked"]:
        cache["firmware_version"] = version
        if model:
            cache["model"] = model
        cache["checked"] = True

    if version is None or model is None:
        cached_version, cached_model = await _device_identity(dev)
        version = version or cached_version
        model = model or cached_model

    notes = uos_nuance.select(triggers, version, model)
    if not notes:
        return payload

    return {**payload, "nuance": notes}


# ---------------------------------------------------------------------------
# MCP Server
# ---------------------------------------------------------------------------

mcp = MCPServer(
    "u-OS MCP Server",
    description=(
        "Unofficial, community-made MCP server for Weidmueller u-OS devices. "
        "Not affiliated with or supported by Weidmueller."
    ),
)

# ===========================================================================
# RESOURCES
# ===========================================================================

# Overridable so this server is not pinned to one documentation host.
UOS_DOCS_URL: str = os.environ.get(
    "UOS_DOCS_URL",
    "https://u-os-docs.surge.sh/uc-user",
).rstrip("/")

# Page paths only. No tables, no version matrices, no part numbers -- that is
# reference data and it lives on the wiki, which is maintained. Compiling a copy
# in here produces a snapshot that goes stale silently.
_WIKI_PAGES: tuple[tuple[str, str], ...] = (
    ("What is u-OS?", "overview/what-is-uos.html"),
    ("Firmware update", "quickstarts/uos-firmware-update.html"),
    ("Edge Agent (UC20-S4500) firmware downloads", "devices/wea-firmware.html"),
    ("Containerization on u-OS", "uos-documentation/containerization-on-uos.html"),
    ("nginx configuration", "uos-documentation/nginx-configuration.html"),
    ("App Hub", "app-documentation/app-hub.html"),
    ("Accessing the OS (SSH)", "uos-documentation/ssh-into-uos.html"),
    ("Backup & portability", "uos-documentation/data-portability.html"),
    ("Data Hub on u-OS", "uos-documentation/data-hub-on-uos.html"),
    ("Security hardening", "uos-documentation/security-hardening.html"),
    ("CODESYS quickstart", "quickstarts/codesys-quickstart.html"),
    ("Portainer quickstart", "quickstarts/portainer-quickstart.html"),
)

# Absolute URLs, so deliberately not in _WIKI_PAGES, which appends paths to
# UOS_DOCS_URL. These are the authoritative manifest and packager references: an
# agent told not to install natively needs somewhere to go instead, and the
# add-on manifest schema is reference data, so it is linked rather than copied.
_PACKAGING_REFS: tuple[tuple[str, str], ...] = (
    (
        "Add-on manifest schema (uc-manifest.schema.json)",
        "https://github.com/weidmueller/uc-addon/blob/main/uc-manifest.schema.json",
    ),
    (
        "uc-addon packager user guide",
        "https://github.com/weidmueller/uc-addon/blob/main/USER_GUIDE.md",
    ),
)


@mcp.resource("docs://u-os-wiki")
async def uos_docs_wiki() -> str:
    """Index of u-OS documentation pages. Fetch a page for authoritative detail."""
    lines = [
        "# u-OS Documentation",
        "",
        "Actively maintained wiki. Treat it as authoritative for version numbers,",
        "part numbers, supported-version tables and the app catalogue: none of that",
        "is duplicated into this server, because a copy would go stale.",
        "",
        f"Base URL: {UOS_DOCS_URL}/index.html",
        "",
        "## Pages",
    ]
    lines += [f"- [{title}]({UOS_DOCS_URL}/{path})" for title, path in _WIKI_PAGES]
    lines += [
        "",
        "## Packaging an application",
        "",
        "An application runs on u-OS as a container-based add-on: a manifest.json",
        "describing an existing Docker image, packaged into a .swu with",
        "uc-aom-packager. It is not installed onto the OS.",
        "",
    ]
    lines += [f"- [{title}]({url})" for title, url in _PACKAGING_REFS]
    lines += [
        "",
        "## Downloads",
        "",
        "Firmware, apps, CODESYS and release notes are on the Weidmueller Support",
        "Center (https://support.weidmueller.com/support-center/). Use support_search,",
        "support_apps and support_download rather than the web pages, which need a",
        "browser.",
        "",
        "For behavioural rules and traps that ship with this server, read the",
        "docs://u-os-nuance resource. Those are also attached automatically to the",
        "results of the tools they apply to.",
    ]
    return "\n".join(lines)


@mcp.resource("docs://u-os-nuance")
async def uos_nuance_doc() -> str:
    """Rules and traps for u-OS that are not discoverable through the API."""
    if uos_nuance is None:
        return (
            "# u-OS Nuance\n\nUnavailable: uos_nuance.py is not alongside "
            "uos_mcp_server.py. Re-extract the bundle to restore it.\n"
        )
    return uos_nuance.render_markdown()


# ===========================================================================
# ADMINISTRATION API — Logging
# ===========================================================================


@mcp.tool()
async def get_logging_entries(
    cursor: str | None = None,
    limit: int | None = None,
    sources: list[str] | None = None,
    filter_msgs: list[str] | None = None,
    device: DeviceName = None,
) -> Any:
    """Get all log entries from the u-OS device. Supports pagination and filtering.

    Returns items[] with timestamp, message, source. Use next_cursor for pagination.
    The 'sources' param filters by exact source ID (use get_logging_sources to list them).
    Note: the source in returned entries may differ from the filter — systemd/init
    messages about a service appear with source 'init', not the service name.
    """
    params: dict[str, Any] = {}
    if cursor:
        params["cursor"] = cursor
    if limit is not None:
        params["limit"] = limit
    if sources:
        params["sources"] = sources
    if filter_msgs:
        params["filter_msgs"] = filter_msgs
    return await _request(
        _device(device), "GET", "/u-os-adm/api/v1/logging/entries", params=params,
    )


@mcp.tool()
async def create_logging_report(device: DeviceName = None) -> Any:
    """Trigger generation of a system log report. Returns operation_id for polling.

    The report is a gzipped tar archive. Poll with get_operation(operation_id) until
    status is COMPLETED, then retrieve with get_logging_report(resource_id).
    Only one report can generate at a time (409 if already in progress).
    """
    return await _request(_device(device), "POST", "/u-os-adm/api/v1/logging/reports")


@mcp.tool()
async def get_logging_report(report_id: str, device: DeviceName = None) -> Any:
    """Download a generated log report by its ID. Returns binary (gzipped tar).

    The report_id is typically 'report.tar.gz' (from the operation's resource_id).
    """
    return await _request(
        _device(device), "GET", f"/u-os-adm/api/v1/logging/reports/{report_id}",
    )


@mcp.tool()
async def get_logging_sources(device: DeviceName = None) -> Any:
    """List all available log sources (systemd services etc.)."""
    return await _request(_device(device), "GET", "/u-os-adm/api/v1/logging/sources")


# ===========================================================================
# ADMINISTRATION API — Network
# ===========================================================================


@mcp.tool()
async def get_network_config(device: DeviceName = None) -> Any:
    """Get the current network configuration (interfaces, IPs, DHCP, DNS)."""
    return await _request(_device(device), "GET", "/u-os-adm/api/v1/network/config")


@mcp.tool()
async def set_network_config(config: dict[str, Any], device: DeviceName = None) -> Any:
    """Set the full network configuration. Must include all settings and interfaces.

    Args:
        config: Full NetworkConfig object with hostname and interfaces map.

    IMPORTANT: This endpoint is field-order sensitive.
    Prefer update_network_config (PATCH) for changes — it's more forgiving and
    doesn't require all interfaces to be present. If you must use PUT, pass the
    exact JSON structure returned by get_network_config with your modifications.
    """
    dev = _device(device)
    async with _client() as client:
        token = await _get_token(client, dev)
        resp = await client.put(
            f"{dev.url}/u-os-adm/api/v1/network/config",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            content=json.dumps(config, separators=(",", ":")).encode(),
        )
        if resp.status_code >= 400:
            return {"error": True, "status": resp.status_code, "body": resp.text}
        ct = resp.headers.get("content-type", "")
        return resp.json() if "application/json" in ct else resp.text


@mcp.tool()
async def update_network_config(patch: dict[str, Any], device: DeviceName = None) -> Any:
    """Partially update network config via JSON merge patch (RFC 7396).

    Args:
        patch: Partial NetworkConfig. Only include fields to change.
    """
    return await _request(
        _device(device),
        "PATCH",
        "/u-os-adm/api/v1/network/config",
        json_body=patch,
        content_type="application/merge-patch+json",
    )


@mcp.tool()
async def get_network_state(device: DeviceName = None) -> Any:
    """Get current network state (actual IPs, routes, DNS resolver, link status)."""
    return await _request(_device(device), "GET", "/u-os-adm/api/v1/network/state")


# ===========================================================================
# ADMINISTRATION API — Operations
# ===========================================================================


@mcp.tool()
async def get_operation(operation_id: str, device: DeviceName = None) -> Any:
    """Poll the status of a long-running operation by its UUID."""
    return await _request(
        _device(device), "GET", f"/u-os-adm/api/v1/operations/{operation_id}",
    )


# ===========================================================================
# ADMINISTRATION API — Recovery
# ===========================================================================


@mcp.tool()
async def factory_reset(device: DeviceName = None) -> Any:
    """Trigger a factory reset. DESTRUCTIVE and irreversible.

    Erases all user data AND removes installed apps together with their data.
    Confirm with the user and take a backup first. Read docs://u-os-nuance before
    calling this.
    """
    dev = _device(device)
    return await _attach_nuance(
        dev,
        await _request(dev, "POST", "/u-os-adm/api/v1/recovery:factory-reset"),
        "factory_reset",
    )


# ===========================================================================
# ADMINISTRATION API — Security
# ===========================================================================


@mcp.tool()
async def get_security_config(device: DeviceName = None) -> Any:
    """Get security settings (e.g. root_access enabled/disabled)."""
    return await _request(_device(device), "GET", "/u-os-adm/api/v1/security/config")


@mcp.tool()
async def set_security_config(config: dict[str, Any], device: DeviceName = None) -> Any:
    """Set security settings.

    Args:
        config: SecuritySettings object, e.g. {"root_access": {"enabled": true}}
    """
    return await _request(
        _device(device), "PUT", "/u-os-adm/api/v1/security/config", json_body=config,
    )


# ===========================================================================
# ADMINISTRATION API — System
# ===========================================================================


@mcp.tool()
async def get_system_disks(device: DeviceName = None) -> Any:
    """Get information about all storage disks (device path, size, type)."""
    return await _request(_device(device), "GET", "/u-os-adm/api/v1/system/disks")


@mcp.tool()
async def get_system_info(device: DeviceName = None) -> Any:
    """Get static system info (CPU architecture, firmware version, memory).

    The reported CPU architecture decides which .swu an add-on must be built
    for, so this is also the call that carries the app-deployment rules.
    """
    dev = _device(device)
    return await _attach_nuance(
        dev,
        await _request(dev, "GET", "/u-os-adm/api/v1/system/info"),
        "system_info",
        "app_deployment",
        "firmware_update",
    )


@mcp.tool()
async def get_system_nameplate(device: DeviceName = None) -> Any:
    """Get the digital nameplate (manufacturer, serial, hardware/software versions)."""
    dev = _device(device)
    return await _attach_nuance(
        dev,
        await _request(dev, "GET", "/u-os-adm/api/v1/system/nameplate"),
        "system_info",
    )


@mcp.tool()
async def system_reboot(device: DeviceName = None) -> Any:
    """Trigger a system reboot. Device will be unavailable for a while."""
    dev = _device(device)
    return await _attach_nuance(
        dev,
        await _request(dev, "POST", "/u-os-adm/api/v1/system:reboot"),
        "reboot",
    )


# ===========================================================================
# ADMINISTRATION API — Update
# ===========================================================================


@mcp.tool()
async def get_update_config(device: DeviceName = None) -> Any:
    """Get the update configuration (signed_update enabled/disabled)."""
    dev = _device(device)
    return await _attach_nuance(
        dev,
        await _request(dev, "GET", "/u-os-adm/api/v1/update/config"),
        "firmware_update",
        "downgrade",
    )


@mcp.tool()
async def set_update_config(config: dict[str, Any], device: DeviceName = None) -> Any:
    """Set the update configuration. Restarts the update service.

    Args:
        config: UpdateSettings, e.g. {"signed_update": {"enabled": true}}
    """
    dev = _device(device)
    return await _attach_nuance(
        dev,
        await _request(dev, "PUT", "/u-os-adm/api/v1/update/config", json_body=config),
        "firmware_update",
        "downgrade",
    )


# ===========================================================================
# DATA HUB API — Variables
# ===========================================================================


@mcp.tool()
async def hub_list_providers(device: DeviceName = None) -> Any:
    """List all Data Hub providers.

    NOTE: If no I/O-related provider (e.g. 'codesys', 'io_configurator') appears
    in the results, the u-Remote I/O slices may not be visible through the Data Hub.
    This typically means the I/O Configurator has not scanned and deployed the bus
    configuration. To fix: open the u-OS web UI at /io-configurator/#/overview,
    click 'Scan' to detect connected slices, then 'Deploy' to activate the bus.

    See docs://u-os-nuance for Data Hub behaviour that depends on the u-OS version.

    Returns:
        Dict with an "items" list of providers. The Data Hub answers this endpoint
        with a stream rather than an object, so the list is wrapped to give nuance
        somewhere to attach -- _attach_nuance only decorates dicts, and without the
        wrapper the Data Hub rules were silently dropped on the one tool that
        carries them.
    """
    dev = _device(device)
    providers = await _request(dev, "GET", "/u-os-hub/api/v1/providers")

    # An error response is already a dict and must not be nested under "items".
    if isinstance(providers, dict):
        return await _attach_nuance(dev, providers, "data_hub")

    if not isinstance(providers, list):
        providers = [providers]

    return await _attach_nuance(dev, {"items": providers}, "data_hub")


@mcp.tool()
async def hub_get_variables(
    provider_id: str,
    prefixes: str | None = None,
    definition: bool = False,
    device: DeviceName = None,
) -> Any:
    """List variable values from a Data Hub provider.

    Args:
        provider_id: Provider ID (e.g. 'u_os_adm', 'u_os_sbm', 'u_os_ledc').
        prefixes: Comma-separated key prefixes to filter variables.
        definition: If true, include variable definitions (type, access).

    Key providers:
    - u_os_adm: device nameplate/identity only
    - u_os_sbm: System Bus Manager — I/O process data (only present after IO
      Configurator scan+deploy)
    - u_os_ledc: front panel LED state (user LEDs are READ_WRITE)

    I/O variable naming: <module_type>_<slot>.process_data.channel_<N>.<di|ai|ao>
    Channels are 0-indexed: physical channel 1 = channel_0, channel 5 = channel_4.
    """
    params: dict[str, Any] = {}
    if prefixes:
        params["prefixes"] = prefixes
    if definition:
        params["definition"] = "true"
    return await _request(
        _device(device),
        "GET",
        f"/u-os-hub/api/v1/providers/{provider_id}/variables",
        params=params,
    )


@mcp.tool()
async def hub_get_variable(
    provider_id: str,
    variable_key: str,
    definition: bool = False,
    device: DeviceName = None,
) -> Any:
    """Get a single variable value from a Data Hub provider.

    Args:
        provider_id: Provider ID.
        variable_key: Variable key (dot-separated path).
        definition: If true, include variable definition.

    For I/O variables under u_os_sbm, channels are 0-indexed:
    physical DI 5 = 'ur20_8di_p_2w_1.process_data.channel_4.di'
    """
    params: dict[str, Any] = {}
    if definition:
        params["definition"] = "true"
    return await _request(
        _device(device),
        "GET",
        f"/u-os-hub/api/v1/providers/{provider_id}/variables/{variable_key}",
        params=params,
    )


@mcp.tool()
async def hub_set_variables(
    provider_id: str,
    variables: list[dict[str, Any]],
    device: DeviceName = None,
) -> Any:
    """Update multiple variable values on a Data Hub provider.

    Args:
        provider_id: Provider ID.
        variables: List of {"key": "...", "value": ...} objects.
    """
    return await _request(
        _device(device),
        "POST",
        f"/u-os-hub/api/v1/providers/{provider_id}/variables",
        json_body=variables,
    )


@mcp.tool()
async def hub_set_variable(
    provider_id: str,
    variable_key: str,
    value: Any,
    device: DeviceName = None,
) -> Any:
    """Update a single variable value on a Data Hub provider.

    Args:
        provider_id: Provider ID.
        variable_key: Variable key (dot-separated path).
        value: New value (type must match variable definition).

    WARNING: The Data Hub accepts any FLOAT64 without range validation.
    The physical hardware clamps at its configured range limit silently.
    Only variables with access_type READ_WRITE can be written (e.g. analog
    outputs under u_os_sbm, user LEDs under u_os_ledc).
    Writes succeed even when CODESYS is installed if its app isn't actively
    cycling the output.
    """
    return await _request(
        _device(device),
        "POST",
        f"/u-os-hub/api/v1/providers/{provider_id}/variables/{variable_key}",
        json_body={"key": variable_key, "value": value},
    )


# ===========================================================================
# UTILITY — SSH execution
# ===========================================================================


async def _ssh_run(dev: Device, command: str, timeout: int) -> dict[str, Any]:
    """Run one command over SSH and return the raw result dict.

    Split out from ssh_exec so the tool has a single exit point to hang nuance
    off. Every failure mode here returns a dict rather than raising, so the
    caller always has something to decorate.
    """
    from urllib.parse import urlparse

    host = urlparse(dev.url).hostname

    connect_kwargs: dict[str, Any] = {
        "host": host,
        "username": dev.ssh_user,
        "known_hosts": None,
    }

    if dev.ssh_key_path:
        connect_kwargs["client_keys"] = [dev.ssh_key_path]
    elif dev.ssh_password:
        connect_kwargs["password"] = dev.ssh_password
    else:
        return {
            "error": (
                f"No SSH login configured for device '{dev.name}'. Set ssh_password or "
                "ssh_key_path (UOS_SSH_PASSWORD or UOS_SSH_KEY_PATH for a single device)."
            ),
        }

    try:
        async with asyncssh.connect(**connect_kwargs) as conn:
            result = await asyncio.wait_for(
                conn.run(command, check=False),
                timeout=timeout,
            )
            stdout = result.stdout.strip() if result.stdout else ""
            stderr = result.stderr.strip() if result.stderr else ""
            exit_status = result.exit_status

            # Detect sudo password failure and provide actionable guidance
            combined = f"{stdout} {stderr}"
            if exit_status != 0 and any(ind in combined for ind in _SUDO_INDICATORS):
                return {
                    "stdout": stdout,
                    "stderr": stderr,
                    "exit_status": exit_status,
                    "sudo_error": True,
                    "sudo_guidance": _build_sudo_guidance(
                        connect_kwargs["username"], connect_kwargs["host"],
                    ),
                }

            return {
                "stdout": stdout,
                "stderr": stderr,
                "exit_status": exit_status,
            }
    except asyncio.TimeoutError:
        return {
            "error": f"Command timed out after {timeout}s",
            "stdout": "",
            "stderr": "",
            "exit_status": -1,
        }
    except asyncssh.DisconnectError as exc:
        return {
            "error": f"SSH disconnected: {exc}",
            "stdout": "",
            "stderr": "",
            "exit_status": -1,
        }
    except asyncssh.PermissionDenied:
        return {
            "error": f"SSH permission denied on device '{dev.name}'. Check its SSH login.",
            "stdout": "",
            "stderr": "",
            "exit_status": -1,
        }
    except OSError as exc:
        return {
            "error": f"SSH connection failed: {exc}",
            "stdout": "",
            "stderr": "",
            "exit_status": -1,
        }


@mcp.tool()
async def ssh_exec(command: str, timeout: int = 30, device: DeviceName = None) -> Any:
    """Execute a shell command on the u-OS device over SSH.

    This is a direct proxy to the device's Linux shell. Use it to inspect and
    diagnose things the REST API does not cover: containers, logs, services,
    filesystem, network.

    Do NOT use it to install an application or its dependencies. Applications
    reach u-OS as container-based .swu add-ons, not as native installs, and the
    root filesystem is mounted read-only with no usable package manager. Read
    docs://u-os-nuance before building or deploying an application.

    Prerequisites:
    - SSH must be enabled on the device (u-OS Administration > Security > SSH toggle).
    - The device needs an SSH login (ssh_password or ssh_key_path, see list_devices).

    The device runs DALOS (Distributed Automation Linux Operating System), based on
    Yocto/BusyBox.
    Common utilities: ip, cat, ls, journalctl, fw_printenv, mount, df, free,
    top -bn1, uname. Network interfaces are named eth-x4..eth-x7 and usb-x1
    (not eth0/eth1).

    sudo: You MAY use sudo in commands (e.g. `sudo ip link delete ...`). If
    passwordless sudo is not yet enabled on the device, the tool will return a
    `sudo_error` flag along with `sudo_guidance` containing step-by-step
    instructions for the user to enable it. Relay those instructions to the user
    verbatim. Do NOT refuse to attempt sudo commands — always try them and handle
    the response.

    Args:
        command: Shell command to execute on the device. Runs in /bin/sh.
        timeout: Max seconds to wait for the command to finish (default 30).
                 Increase for slow operations such as large reads or a container
                 image load.

    Returns:
        Dict with stdout, stderr, and exit_status. Non-zero exit_status means the
        command failed — check stderr for details.

    If a command fails because sudo requires a password, the response will include
    `sudo_error: true` and `sudo_guidance` with instructions for the user to
    enable passwordless sudo on the device. Present these instructions to the user.
    """
    dev = _device(device)
    result = await _ssh_run(dev, command, timeout)

    # force=True because the intent is in the command, not the outcome. A
    # native-install attempt that never reached the device is exactly when an
    # agent is about to retry the same wrong approach, so suppressing the
    # correction on a connection error is the wrong moment to go quiet.
    if _NATIVE_INSTALL_HINTS.search(command):
        return await _attach_nuance(dev, result, "app_deployment", force=True)

    return result


# ===========================================================================
# UTILITY — Composite tools
# ===========================================================================


@mcp.tool()
async def list_devices() -> Any:
    """List the configured u-OS devices. Pass a name as `device` to the other tools.

    api_client tells whether the REST tools work for that device, ssh_login whether
    ssh_exec does. Credentials are never returned.
    """
    return {
        "devices": [
            {"name": d.name, "url": d.url, "api_client": d.has_api, "ssh_login": d.has_ssh}
            for d in DEVICES.values()
        ],
    }


@mcp.tool()
async def device_summary(device: DeviceName = None) -> Any:
    """Get a comprehensive summary of the u-OS device in one call.

    Returns nameplate (model, serial, firmware), system info (CPU, RAM),
    network config, security settings, update settings, and Data Hub providers.
    Use this as a first step to understand the device before drilling into specifics.
    """
    dev = _device(device)
    async with _client() as client:
        token = await _get_token(client, dev)
        headers = {"Authorization": f"Bearer {token}"}
        base = dev.url

        async def _get(path: str) -> Any:
            resp = await client.get(f"{base}{path}", headers=headers)
            if resp.status_code >= 400:
                return {"error": True, "status": resp.status_code}
            ct = resp.headers.get("content-type", "")
            return resp.json() if "application/json" in ct else resp.text

        nameplate, info, network, security, update, providers = await asyncio.gather(
            _get("/u-os-adm/api/v1/system/nameplate"),
            _get("/u-os-adm/api/v1/system/info"),
            _get("/u-os-adm/api/v1/network/config"),
            _get("/u-os-adm/api/v1/security/config"),
            _get("/u-os-adm/api/v1/update/config"),
            _get("/u-os-hub/api/v1/providers"),
        )

    return await _attach_nuance(
        dev,
        {
            "nameplate": nameplate,
            "system_info": info,
            "network_config": network,
            "security": security,
            "update": update,
            "hub_providers": providers,
        },
        "system_info",
        "firmware_update",
        "data_hub",
        "app_deployment",
    )


# ===========================================================================
# SUPPORT CENTER — search, App Hub catalogue, downloads
#
# Public Weidmueller sources: no device and no login. Unlike the device client,
# these requests verify TLS. The hosts have real certificates, and a firmware file
# is only worth installing if it really came from Weidmueller.
# ===========================================================================

_SUPPORT_SEARCH_URL = "https://support.weidmueller.com/api/support-center/search/v1/search"

# The App Hub page reads its whole catalogue from this one file. If it moves, the
# page's main-*.js bundle names the new location.
_APP_CATALOGUE_URL = (
    "https://assets.dam.weidmueller.com/assets/api/"
    "019ebbad-aef7-715d-91e5-78235698841d/Original/config.json"
)

# Downloads are refused from anywhere else. The DAM holds every Support Center and
# App Hub file. CloudFront holds the UC20-S4500 firmware the u-OS docs link to.
_DOWNLOAD_HOSTS = frozenset({"assets.dam.weidmueller.com", "drknsbrvasos2.cloudfront.net"})

# Path separators, a drive colon, and Windows-reserved or control characters.
_UNSAFE_FILE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')

UOS_DOWNLOAD_DIR: str = os.environ.get("UOS_DOWNLOAD_DIR") or os.path.join(
    os.path.expanduser("~"), "Downloads", "u-os",
)

# Release notes fit well under this. The full text is always in the .txt file.
_PDF_TEXT_INLINE_MAX = 150_000

_PROGRESS_STEP = 4 * 1024 * 1024

# A zip's directory sits at its end. Most fit in the first size; retry larger.
_ZIP_TAIL_SIZES = (64 * 1024, 1024 * 1024, 8 * 1024 * 1024)

# Sent on every download so the bytes on disk are the bytes on the server, and
# Content-Length can be checked against them.
_RAW_BYTES = {"Accept-Encoding": "identity"}


def _support_client() -> httpx.AsyncClient:
    """Client for the public Weidmueller hosts. Certificates are verified."""
    return httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=15.0))


async def _support_request(method: str, url: str, **kwargs: Any) -> httpx.Response:
    """One request to a public Weidmueller host. A network failure reaches the model as text."""
    try:
        async with _support_client() as client:
            return await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        msg = f"{method} {url} failed: {exc!r}"
        raise ToolError(msg) from exc


def _with_nuance(payload: dict[str, Any], *triggers: str) -> dict[str, Any]:
    """Attach device-independent nuance.

    _attach_nuance is not used here: it would read the app versions in these
    payloads as the firmware version of a device.
    """
    notes = uos_nuance.select(triggers) if uos_nuance is not None else []
    return {**payload, "nuance": notes} if notes else payload


def _search_item(result: dict[str, Any]) -> dict[str, Any]:
    """Trim one Support Center search result to what an agent uses."""
    link = result.get("link") or {}
    edited = str(result.get("lastModificationDate") or "")
    return {
        "title": result.get("title"),
        "file": link.get("label"),
        "url": link.get("href"),
        "size": result.get("fileSize"),
        "products": [p.get("shortText") for p in result.get("relatedProducts") or []],
        "class": result.get("assetClassificationHierarchyId"),
        "type": result.get("type"),
        # The entry's last edit, not its release date.
        "last_edited": (
            time.strftime("%Y-%m-%d", time.gmtime(int(edited) / 1000))
            if edited.isdigit() else None
        ),
    }


def _checked_url(url: str) -> tuple[str, str]:
    """Refuse anything but HTTPS from a Weidmueller download host, or an unsafe file name."""
    parsed = urlparse(url)
    name = unquote(parsed.path.rsplit("/", 1)[-1])
    if (
        parsed.scheme != "https"
        or parsed.hostname not in _DOWNLOAD_HOSTS
        or parsed.port not in (None, 443)
    ):
        hosts = ", ".join(sorted(_DOWNLOAD_HOSTS))
        msg = f"Refusing {url}: downloads come only over HTTPS from {hosts}."
        raise ToolError(msg)
    if name in {"", ".", ".."} or _UNSAFE_FILE_NAME.search(name):
        msg = f"Refusing {url}: unsafe file name {name!r}."
        raise ToolError(msg)
    return url, name


async def _resolve_download(file: str) -> tuple[str, str]:
    """Turn a url, or an exact Support Center file name, into a checked (url, name)."""
    url = file.strip()
    if "://" not in url:
        found = await support_search(url, exact=True)
        wanted = url.casefold()
        matches = [i for i in found.get("items", []) if str(i["file"]).casefold() == wanted]
        if len(matches) != 1:
            msg = (
                f"'{url}' matched {len(matches)} files on the Support Center. "
                "Pass the url from support_search or support_apps instead."
            )
            raise ToolError(msg)
        url = str(matches[0]["url"])
    return _checked_url(url)


def _discard(path: str) -> None:
    with contextlib.suppress(OSError):
        os.remove(path)


def _pdf_text(path: str) -> dict[str, Any]:
    """Write a PDF's text to <path>.txt and return it. The PDF itself is not touched."""
    if pypdf is None:
        return {"text_error": "pypdf is not installed. Read the PDF instead."}
    try:
        # Layout mode keeps table columns apart, which release-note compatibility
        # tables depend on. Trailing padding is stripped to keep the text small.
        pages = [
            "\n".join(
                line.rstrip()
                for line in (page.extract_text(extraction_mode="layout") or "").splitlines()
            )
            for page in pypdf.PdfReader(path).pages
        ]
        text = "\n\n".join(f"--- page {n} ---\n{page}" for n, page in enumerate(pages, 1))
        text_path = f"{path}.txt"
        with open(text_path, "w", encoding="utf-8") as out:
            out.write(text)
    except Exception as exc:  # any failure: the PDF itself is still there to read
        return {"text_error": f"Could not extract text ({exc!r}). Read the PDF instead."}

    blank = sum(1 for page in pages if not page.strip())
    result: dict[str, Any] = {
        "text_path": text_path,
        "pages": len(pages),
        "pages_without_text": blank,
        "text": text[:_PDF_TEXT_INLINE_MAX],
        "truncated": len(text) > _PDF_TEXT_INLINE_MAX,
    }
    if blank:
        result["text_note"] = (
            f"{blank} of {len(pages)} pages have no text layer, usually a scan or a "
            "printed PDF. Read those pages from the PDF."
        )
    return result


async def _fetch_tail(url: str, size: int) -> tuple[bytes, int]:
    """Return the last `size` bytes of a remote file and the file's full length."""
    headers = {**_RAW_BYTES, "Range": f"bytes=-{size}"}
    try:
        async with _support_client() as client, client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 206:
                full = resp.headers.get("content-range", "").rpartition("/")[2]
                data = await resp.aread()
                return data, int(full) if full.isdigit() else len(data)
            length = resp.headers.get("content-length", "")
            # A server that ignores Range sends the whole file. Only accept that
            # when the whole file is no bigger than what was asked for.
            if resp.status_code == 200 and length.isdigit() and int(length) <= size:
                data = await resp.aread()
                return data, len(data)
            status = resp.status_code
    except httpx.HTTPError as exc:
        msg = f"Reading {url} failed: {exc!r}"
        raise ToolError(msg) from exc
    msg = f"Reading the end of {url} failed (HTTP {status})."
    raise ToolError(msg)


@mcp.tool()
async def support_search(
    query: str,
    types: list[str] | None = None,
    title_only: bool = False,
    exact: bool = False,
    limit: int = 25,
) -> Any:
    """Search the Weidmueller Support Center for firmware, apps, CODESYS and release notes.

    Public, no device needed. Each result's url works with support_download.

    Args:
        query: Search text. An exact file name finds that one file.
        types: Result types, default ["Download"]. Others are "Documentation" and
            "Faq". An empty list searches everything, including eShop products.
        title_only: Search titles only. Use it for "u-OS Firmware Version 2.10.0",
            which otherwise also matches release notes and other versions.
        exact: Keep only results whose title or file name equals the query.
        limit: Maximum results, 1 to 100.

    Each device family's firmware zip carries the same title, so the file name tells
    them apart. last_edited is the entry's last edit, not its release date. Download
    urls change when Weidmueller replaces a file, so look them up rather than reuse
    old ones.
    """
    body: dict[str, Any] = {
        "query": query,
        # exact filters what comes back, so ask for a full page.
        "paging": {"size": 100 if exact else max(1, min(limit, 100)), "offset": 0},
        "searchConfig": {
            "searchArea": "DownloadTitle" if title_only else "Global",
            "isFuzzy": False,
            "isOrOperator": False,
            "isDocumentFullTextSearch": False,
        },
        "sortingConfig": {"order": "Desc", "sortKey": "LastModificationDate"},
    }
    wanted = ["Download"] if types is None else types
    if wanted:
        body["filterConfig"] = {"searchResultTypes": wanted}

    resp = await _support_request("POST", _SUPPORT_SEARCH_URL, json=body)
    if resp.status_code >= 400:
        return {"error": True, "status": resp.status_code, "body": resp.text[:500]}
    data = resp.json()

    items = [_search_item(r) for r in data.get("result") or []]
    if exact:
        q = query.strip().casefold()
        items = [i for i in items if q in (str(i["title"]).casefold(), str(i["file"]).casefold())]
    return _with_nuance({"total": data.get("total"), "items": items}, "support_downloads")


@mcp.tool()
async def support_apps(product: str | None = None, app: str | None = None) -> Any:
    """List the App Hub catalogue: every app version Weidmueller offers, per device family.

    Public, no device needed. It is also the offline app list: each entry's url is
    the .swu file for support_download.

    Args:
        product: Device type or article number, e.g. "UC20-S4500" or "1334950000".
            For a connected device, take it from get_system_nameplate.
        app: Part of the app title or package name, e.g. "node-red".

    The catalogue changes without notice and keeps versions that no longer install
    on current firmware. It carries no minimum u-OS version.
    """
    resp = await _support_request("GET", _APP_CATALOGUE_URL)
    if resp.status_code >= 400:
        return {"error": True, "status": resp.status_code, "body": resp.text[:500]}
    data = resp.json()
    entries = (data.get("result") or []) if isinstance(data, dict) else data

    want_product = (product or "").strip().casefold()
    want_app = (app or "").strip().casefold()
    items = []
    for entry in entries:
        related = entry.get("relatedProducts") or []
        devices = {
            str(p.get(key, "")).casefold()
            for p in related
            for key in ("shortText", "productNumber")
        }
        if want_product and want_product not in devices:
            continue
        label = f"{entry.get('title', '')} {entry.get('name', '')}".casefold()
        if want_app and want_app not in label:
            continue
        link = entry.get("link") or {}
        items.append({
            "title": entry.get("title"),
            "name": entry.get("name"),
            "version": entry.get("version"),
            "file": link.get("label"),
            "url": link.get("href"),
            "devices": [p.get("shortText") for p in related],
            "vendor": (entry.get("vendor") or {}).get("name"),
        })
    return _with_nuance({"total": len(items), "items": items}, "app_catalogue")


@mcp.tool()
async def support_download(
    file: str,
    sha256: str | None = None,
    pdf_to_text: bool = True,
    ctx: Context | None = None,
) -> Any:
    """Download a Support Center or App Hub file to this PC. Nothing is sent to a device.

    Args:
        file: A url from support_search or support_apps, or an exact Support Center
            file name such as "UC20-WL2000-AC-FW_u-OS_2.10.0.zip".
        sha256: Expected SHA-256, when the source publishes one. On a mismatch
            nothing is kept.
        pdf_to_text: For a PDF, also extract its text to <file>.txt and return it.
            Set false, or read the PDF at path, if the extracted text looks wrong.

    The file is saved byte for byte under UOS_DOWNLOAD_DIR, and only once it is
    complete. The result gives its path and SHA-256. Firmware files can take
    minutes, and progress is reported while they download.
    """
    url, name = await _resolve_download(file)
    os.makedirs(UOS_DOWNLOAD_DIR, exist_ok=True)
    path = os.path.join(UOS_DOWNLOAD_DIR, name)
    part = f"{path}.part"
    digest = hashlib.sha256()
    received = 0
    try:
        async with (
            _support_client() as client,
            client.stream("GET", url, headers=_RAW_BYTES) as resp,
        ):
            if resp.status_code != 200:
                return {"error": True, "status": resp.status_code, "url": url}
            length = resp.headers.get("content-length", "")
            total = int(length) if length.isdigit() else None
            next_report = _PROGRESS_STEP
            with open(part, "wb") as out:
                async for chunk in resp.aiter_bytes(1024 * 1024):
                    out.write(chunk)
                    digest.update(chunk)
                    received += len(chunk)
                    if ctx is not None and received >= next_report:
                        await ctx.report_progress(received, total, name)
                        next_report += _PROGRESS_STEP
    except (httpx.HTTPError, OSError) as exc:
        _discard(part)
        msg = f"Downloading {name} failed: {exc!r}. Nothing was kept."
        raise ToolError(msg) from exc

    problem = None
    if total is not None and received != total:
        problem = f"received {received} of {total} bytes"
    elif sha256 and digest.hexdigest() != sha256.strip().lower():
        problem = f"SHA-256 is {digest.hexdigest()}, expected {sha256.strip()}"
    if problem:
        _discard(part)
        return {"error": True, "file": name, "message": f"{problem}. Nothing was kept."}
    os.replace(part, path)

    result: dict[str, Any] = {
        "path": path, "url": url, "size": received, "sha256": digest.hexdigest(),
    }
    if sha256:
        result["sha256_verified"] = True
    if pdf_to_text and name.casefold().endswith(".pdf"):
        result.update(await asyncio.to_thread(_pdf_text, path))
    return result


@mcp.tool()
async def support_zip_contents(file: str) -> Any:
    """List the files inside a Support Center .zip without downloading it.

    Reads only the end of the file. A CODESYS runtime zip holds one .swu per
    device, so this shows which devices a release really covers. Search results
    list at most four products and cannot show that.

    Args:
        file: A url from support_search, or an exact Support Center file name.
    """
    url, name = await _resolve_download(file)
    for size in _ZIP_TAIL_SIZES:
        tail, full = await _fetch_tail(url, size)
        try:
            with zipfile.ZipFile(io.BytesIO(tail)) as archive:
                entries = [
                    {"name": info.filename, "size": info.file_size}
                    for info in archive.infolist()
                    if not info.is_dir()
                ]
        except zipfile.BadZipFile:
            if len(tail) >= full:
                break  # the whole file was read and it is not a zip
            continue
        return {"file": name, "url": url, "size": full, "entries": entries}
    msg = f"{name} is not a readable zip, or its directory is over {_ZIP_TAIL_SIZES[-1]} bytes."
    raise ToolError(msg)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> None:
    """Run the MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
