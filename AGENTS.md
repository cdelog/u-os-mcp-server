<!-- SPDX-FileCopyrightText: 2026 Christopher Deloglos -->
<!-- SPDX-License-Identifier: MIT -->

# AGENTS.md

Rules for AI coding agents working on this repository. The README explains what the
project does. This file holds the rules a reviewer cites against a change.

## The project

An unofficial, community-made MCP server for Weidmüller u-OS devices. It is not
affiliated with or supported by Weidmüller.

- `uos_mcp_server.py` is the whole server, one file.
- `uos_nuance.py` is data: the u-OS rules and traps attached to tool results.
- `check_devices.py` and `check_support.py` are offline self-checks. They contact no device and no network.
- `build.ps1` builds the Windows standalone bundle, and `deploy.ps1` installs it.

## Before you call a change done

Run all three. Each must pass.

```powershell
uvx ruff check .
.venv\Scripts\python.exe check_devices.py
.venv\Scripts\python.exe check_support.py
```

Non-trivial logic (a branch, a loop, a parser, a security path) leaves one runnable
check behind, usually a few asserts in one of the check scripts.

## What never goes in

- Credentials, device files, `.kiro/`, `dist/`. Device logins reach the server only
  through `connect_device`, live in its memory, and are never returned by a tool.
- Proprietary or internal Weidmüller information: internal hosts and URLs, internal
  repositories and tooling, unreleased versions, employee names. Public sources
  (weidmueller.com, the Support Center, the u-OS docs, Weidmüller's public GitHub) and
  details anyone can see on a device are fine.
- A Weidmüller copyright. Every file carries `SPDX-FileCopyrightText: 2026 Christopher Deloglos`
  and `SPDX-License-Identifier: MIT`.
- Anything that presents this as an official Weidmüller tool. Keep the README disclaimer
  and the "Unofficial, community-made" server description.

## Code

- Smallest change that solves the problem. Reuse what is in the file before writing
  more. No abstraction with one implementation, no config nobody sets.
- No new dependency for what a few lines can do. A dependency is listed in four places:
  `pyproject.toml`, the script header of `uos_mcp_server.py`, the `uv pip install` line
  in `build.ps1`, and the import checks in `build.ps1` and `deploy.ps1`.
- Raise `ToolError` for anything the model must read. The MCP SDK hides every other
  exception behind "Error executing tool".
- Every device tool takes the `device` parameter. Tools that talk to no device are
  `list_devices` or start with `support_`. `check_devices.py` relies on that.
- The device client skips TLS verification, because u-OS uses self-signed
  certificates. The Support Center client verifies it. Downloads come only over HTTPS
  from the hosts in `_DOWNLOAD_HOSTS`, and a file is kept only once it is complete.
  Don't loosen any of that.

## Nuance

- The bar for a new entry is an observed agent failure, recorded in `observed`.
  Anything readable from the API, or that a competent model infers, stays out.
- Rules and traps ship. Tables and catalogues (version matrices, part numbers, app
  lists) are linked, not copied, because a copy goes stale.
- Scope entries with `applies_to` and, for hardware-specific rules, `models`.
- Every trigger an entry uses must be in `TRIGGERS`. Nothing checks that at runtime.

## Build and release

- `build.ps1 -Version x.y.z` bumps the version in `pyproject.toml`, `uos_mcp_server.py`
  and the README. Keep the README strings `u-OS MCP Server vX.Y.Z` and
  `uos-mcp-server-vX.Y.Z-standalone-win64.zip`, or the bump silently misses them.
- Never run the server from `dist\standalone\`. `deploy.ps1` installs to
  `C:\Tools\uos-mcp-server` and refuses while the server is running, so stop it in
  the MCP client first and reload it after the deploy.
- Add a CHANGELOG entry for every release.

## Writing

Plain, short sentences in code comments, docs and commit messages. No em dashes. Say
why a change exists, not what the diff already shows. One purpose per commit.
