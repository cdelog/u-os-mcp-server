<!-- SPDX-FileCopyrightText: 2026 Christopher Deloglos -->
<!-- SPDX-License-Identifier: MIT -->

# Changelog

v1.7.0 is the first public release. From here on this is a community project, not
affiliated with or supported by Weidmüller. The entries before it describe how the
tool got to this point.

## Unreleased (v2.0.0)

### Changed

- **Device logins come from the agent, not the MCP config.** The new
  `connect_device` tool takes a device's address, the u-OS username and password,
  and an OAuth2 client if there is one. The server keeps them in memory for the
  session and writes nothing to disk on the PC. Engineers swap devices on one address all day,
  and a config read once at startup could not follow that.
- **Breaking:** `UOS_BASE_URL`, `UOS_CLIENT_ID`, `UOS_CLIENT_SECRET`, `UOS_SSH_USER`,
  `UOS_SSH_PASSWORD`, `UOS_SSH_KEY_PATH` and `UOS_DEVICES_FILE` are no longer read.
  While any of them is set, the "no device connected" error names them, so the agent
  can ask the user to remove them.
- Connecting at an address or under a name already in use replaces that device and
  drops its cached token and firmware details, so nuance never describes the device
  that was unplugged.
- A REST call that gets 401 drops the cached token and asks for a new one, once. A
  token from a swapped-out device used to come back as a bare 401, and a refused
  client as "Error executing tool". Both now say which device refused and what to do.
- `list_devices` reports `ssh` instead of `ssh_login`, since the same login now also
  makes API clients.
- The server sends MCP `instructions` telling the agent to connect devices first.

### Fixed

Seven blind agents (Claude Haiku 4.5 and Sonnet 4.6, GPT-5.3 Codex, DeepSeek, two
flash models and Flint) each ran the server against a real UC20-WL2000-AC and kept a
ledger. Their shared findings:

- **`connect_device` now proves the login against the device** and reports `ssh` and
  `api_client` for what it checked. It used to report `login: true` for any stored
  password, so a wrong password or an unreachable address looked like success and only
  failed several tool calls later. A failed check now raises, naming the device, and
  does not register it.
- **`ssh_exec` runs `sudo` for you.** It feeds the device password to `sudo -S` on
  stdin, so `sudo docker ps` works without the engineer hand-editing sudoers first. The
  guidance that used to tell the user to enable passwordless sudo is gone; a real sudo
  refusal now says the login lacks admin rights.
- **List responses are wrapped as `{"items": [...]}`.** `hub_list_providers` and
  `hub_get_variables` returned a bare JSON array, which the MCP SDK streams as separate
  objects the model reads as unrelated results.
- **A write returns `{"ok": true}`** instead of `null`, so `hub_set_variable` confirms
  it worked.
- **`get_logging_report` saves the archive to a file** under `UOS_DOWNLOAD_DIR` and
  returns its path and SHA-256, like `support_download`. It used to return the gzip
  bytes inline, which came back as mojibake. A bad report ID now explains that the
  resource_id from `get_operation` is needed, not the operation_id.
- **`create_logging_report` 409 carries a hint** to wait and fetch the latest report,
  rather than a bare status with no operation_id to poll.
- **Log entries are unwrapped.** u-OS returns some as `skipped journal entry: {...}`,
  which read as a parse failure in this server; the real message and priority are now
  lifted out.
- **`support_search` validates `types`** against the real Support Center values
  (`Download`, `OnlineDocumentation`, `FAQ`, `VideoTutorial`, `ExternalLink`,
  `Product`) and names them, instead of letting a documented-but-wrong `Documentation`
  reach the API as an opaque HTTP 400.
- Tool text corrected: `ssh_exec` named interfaces `eth-x4..eth-x7`/`usb-x1`, but this
  hardware uses `eth0`/`eth1`/`usb0`; `get_network_config` now says it lists configured
  interfaces only and points at `get_network_state` for the one carrying the
  connection; `get_security_config` notes some firmware has no SSH field; the LED mode
  values are documented.
- A device URL with the default port (`:443` for https, `:80` for http) is normalized
  away, so the same device typed with and without it is one entry, not two.

Known limitation: one server process is shared by every chat in the same MCP client.
Two chats driving the same device can replace each other's connection. Give each device
its own name, or run them against different devices.

### Added

- **`create_api_client`.** Makes the OAuth2 client for the REST tools from the device
  login, so the user no longer creates one in the web UI. It logs in over SSH and runs
  `sudo` with the password on stdin. On u-OS 2.12 and later it writes a machine client
  to the IAM drop-in folder `/var/lib/u-os-iam/oauth-clients`, in the format of
  Weidmüller's public u-os-hub-client-rs deploy script. On earlier releases it calls
  the Ory Hydra admin socket, as the device's own `hydra-client-creator.sh` does.
  Checked live on a UC20-WL2000-AC with u-OS 2.8.0. The secret is generated on the
  device, never appears on a command line, and is not returned.
- The client is named after the PC, and its ID and secret are kept on the device with
  `systemd-creds`, as Weidmüller's scripts keep theirs. Later sessions and parallel
  agents reuse it under a lock, so they don't pile up clients or rotate each other's
  secret. A stored client the device no longer accepts is replaced.

## v1.7.0 — 2026-11-24

### Added

- **Support Center tools.** Four tools that need no device and no login:
  `support_search` (the Support Center search API), `support_apps` (the App Hub
  catalogue, filtered by device or app), `support_download` and
  `support_zip_contents`. Agents used to hand-build Support Center API calls and
  dig the App Hub catalogue URL out of minified JavaScript.
- **Release-note PDFs as text.** `support_download` converts a PDF to text with
  `pypdf` in layout mode, so the device compatibility tables in app release notes
  keep their columns. The text goes to `<name>.pdf.txt` and comes back inline;
  the PDF itself is never touched. Pages with no text layer are counted, so a
  scanned PDF is flagged rather than returned as empty text. `pdf_to_text: false`
  skips conversion.
- **Remote zip listing.** `support_zip_contents` reads only the end of a zip with
  HTTP Range requests. A CODESYS runtime zip holds one `.swu` per device, which
  is the only reliable record of the devices a release covers: search results
  list at most four products. Checked live: the 4.20.1.0-1 zip is about 105 MB
  and listing it took one 64 KB read.
- Nuance entries `support-products-are-not-device-coverage`,
  `app-catalogue-has-no-minimum-firmware` and
  `codesys-runtime-is-not-in-the-app-hub`, on the new triggers
  `support_downloads` and `app_catalogue`.
- `UOS_DOWNLOAD_DIR`, default `Downloads\u-os` in the user folder.
- `docs://u-os-wiki` links the Edge Agent firmware page and points at the new
  tools for downloads.
- `check_support.py`, an offline self-check for the new tools.

### Fixed

- `build.ps1` and `deploy.ps1` failed when Python wrote a warning to stderr during
  verification. cryptography 51 warns that DSA is deprecated when asyncssh imports,
  and Windows PowerShell turns any native stderr line into a terminating error under
  `$ErrorActionPreference = "Stop"`. The probes now run under "Continue" and are
  judged by their exact stdout marker.

### Changed

- `pypdf` is a fourth dependency, bundled by `build.ps1` and checked by
  `deploy.ps1`. The server imports it optionally: without it, downloads still
  work and a PDF comes back with `text_error` instead of text.

### Notes

- The Support Center tools verify TLS. The device tools still don't, because u-OS
  uses self-signed certificates.
- Downloads are refused from any host but `assets.dam.weidmueller.com` and
  `drknsbrvasos2.cloudfront.net`, and from any file name with a path separator,
  a colon or a reserved character. A file is kept only when its size matches
  `Content-Length` and its SHA-256 matches `sha256` if one was given.
- Nothing is installed on a device. Installing a downloaded `.swu` stays a step
  for the user.

---

## v1.6.0 — 2026-11-19

### Added

- **Several devices from one server.** Set `UOS_DEVICES_FILE` to a JSON file with one
  entry per device: `url`, `client_id`, `client_secret`, `ssh_user`, `ssh_password`,
  `ssh_key_path`. Every tool takes a `device` argument, and the new `list_devices`
  tool returns the names, URLs and which logins each device has, never the
  credentials.
- **`check_devices.py`**, an offline self-check for device handling.

### Changed

- With more than one device configured, `device` is required. There is no default
  device, so a destructive tool cannot land on whichever device was listed first.
- Each device keeps its own OAuth token and its own firmware and model cache. Before,
  both were module globals, which only worked because there was one device. Nuance is
  now filtered against the device that was asked.
- A device needs a URL and at least one login. The API client is no longer required on
  its own: a device with only an SSH login loads, and the REST tools for it return an
  error naming the device.
- The server checks device settings at startup and exits with the device and field
  named. A missing `UOS_BASE_URL` used to surface as a bare `KeyError`.

### Notes

- Without `UOS_DEVICES_FILE` the server behaves as before: the `UOS_*` variables are a
  single device named `default`, and tools work without a `device` argument. Existing
  MCP configs need no change.

---

## v1.5.1 — 2026-09-25

### Fixed

- **`apps-are-containers-not-native-installs` contained a false claim.** The text
  said there was "no apt, no opkg, no pip on the device". On a UC20-WL2000-AC the
  `opkg` binary is present at `/usr/bin/opkg`. The conclusion was right and the
  reason was wrong, which is the worse failure of the two: an agent that checked
  would have found opkg in one command and had grounds to discard the entire rule,
  including the part about add-ons.

  Replaced with what the device actually shows: the root filesystem is mounted
  read-only (`/dev/mmcblk1p8 on / type ext4 (ro,relatime)`), `apt` and `pip` are
  absent, and `/etc/opkg/opkg.conf` carries no feed entries, so the opkg that exists
  cannot install anything. Every one of those is verifiable from the shell, so an
  agent checking the claim now confirms it instead of refuting it.

### Notes

- Only reachable by testing on hardware. The claim was plausible, self-consistent,
  and had passed every offline check, including a build probe that asserts the entry
  loads and fires. Nothing short of running the command on a device would have
  caught it.
- The rest of the v1.5.0 validation held: the packaging correction fires on a real
  `apt-get: command not found` (exit 127), successful diagnostics stay clean, and
  the sudo path still takes priority over the packaging nuance after the `_ssh_run`
  refactor.

---

## v1.5.0 — 2026-09-25

Everything here came out of running v1.4.0 against a live UC20-WL2000-AC on
u-OS 2.8.0. The new app-deployment steering worked; three older defects did not.

### Fixed

- **Version filtering was inverted, not merely wrong.** `_find_version` matched key
  names against a single pattern containing a bare `version`, which also matches
  `HardwareVersion`. On the nameplate that key precedes `SoftwareVersion`, so a
  first-match-wins walk read a device on u-OS 2.8.0 as version `01.23.00` and then
  filtered every version-scoped entry against 1.23.0. `device_summary` duly
  reported the `<2.8.0` CODESYS-runtime blocker and the `<2.0.0` u-create-web
  warning on a 2.8.0 device, while suppressing the `>=2.3.0` downgrade blocker that
  actually applied. Detection is now two-tier: keys naming firmware or software are
  searched across the whole payload before a bare `version` is considered, and keys
  naming hardware, manifest, schema, protocol, API, kernel or python are excluded
  outright. `get_system_info` was unaffected, which is why this survived the v1.4.0
  checks.
- **`hub_list_providers` never attached its nuance.** The Data Hub answers that
  endpoint with a stream, so `_request` returned a list and `_attach_nuance`'s
  dict guard dropped it without a word. `io-configurator-readonly-with-codesys` is
  the only entry wired to `data_hub`, so it had never once fired on the tool that
  carries it, including on devices with CODESYS installed.
- **`ssh_exec` went quiet on connection failure.** A native-install command that
  could not reach the device returned an error payload, and `_attach_nuance` skips
  those, so the packaging correction was suppressed at the exact moment an agent is
  about to retry the same wrong approach. The intent is in the command, not the
  outcome, so this path now forces attachment.

### Added

- **`models` on a nuance entry**: an optional list of product types or order codes,
  matched case-insensitively as a substring. `uos-280-withdrawn-on-m3000-m4000` was
  firing on every device, telling a UC20-WL2000-AC not to target 2.8.0 when 2.8.0 is
  current and correct for it. Model-scoped entries now reach only the hardware they
  describe. As with `applies_to`, an entry whose model cannot be confirmed is still
  shown, marked `model_unverified`.
- Build verification covers both predicates: firmware-key precedence over
  `HardwareVersion`, the deny list, model scoping in both directions, and the
  specific 2.8.0 filtering that shipped broken. Detection lives in the server
  rather than the nuance module, so it gets its own probe.

### Changed

- **`hub_list_providers` returns `{"items": [...]}`** instead of a bare stream. This
  is a visible response-shape change for that one tool; it is what gives nuance
  somewhere to attach. An error response is still returned unnested.
- `_device_version` became `_device_identity`, returning firmware version and
  product type as a pair from the same cached lookup, so model filtering costs no
  extra round trip.
- `ssh_exec`'s SSH handling moved into `_ssh_run`, leaving the tool a single exit
  point. Behaviour is unchanged; it means every failure mode can be decorated
  consistently rather than five return sites each deciding for themselves.
- `build.ps1` strips `__pycache__` from the bundle before packing. Verification
  imports `uos_nuance`, and the compiled copy was being shipped next to the source
  file that users are explicitly invited to edit.

### Notes

- The live run also confirmed the v1.4.0 entries against real hardware: `armv7l`
  maps to `linux-arm` as documented, `uc-aom` is a valid logging source, and
  `get_logging_entries(sources=['uc-aom'])` returns the add-on journal in the
  vocabulary the entry tells an agent to look for.
- `reboot` remains a declared trigger with no entries. Reserved, not broken.

---

## v1.4.0 — 2026-09-25

### Added

- **`app_deployment` nuance trigger** and three entries covering how an application
  actually reaches u-OS. Asked to build an app, agents targeted the OS natively and
  installed dependencies over SSH. There is no package manager on a read-only Yocto
  rootfs, so nothing about that failure explains itself: `apt: not found` reads like
  a missing tool rather than the wrong approach entirely. The entries state that an
  application ships as a container-based `.swu` add-on, that
  `SWUPDATE successful !` is not proof of installation and the `uc-aom` journal is,
  and that a `.swu` must match the device architecture because the wrong one
  installs "successfully" and then fails in the add-on manager.
- **Reactive attachment on `ssh_exec`**: a command that looks like a native install
  or build (`apt`, `opkg`, `pip install`, `npm install -g`, `make install`, `cmake`,
  `gcc`, `systemctl enable`, and similar) returns the `app_deployment` nuance with
  its result. Matched on the command, not the outcome, so the correction arrives on
  the first attempt rather than after a confusing error. Inspection and diagnosis
  commands, including `docker` and `journalctl`, are untouched.
- **Packaging references in `docs://u-os-wiki`**: the add-on manifest schema and the
  `uc-addon` packager user guide. Prohibition without an alternative gets ignored,
  and the manifest schema is reference data, so it is linked rather than copied.

### Changed

- `ssh_exec` is documented as a tool for inspecting and diagnosing, with an explicit
  instruction not to install applications or their dependencies with it. The
  `timeout` note previously offered "package installs" as an example of a slow
  operation to raise the timeout for, which told the model that installing over SSH
  was an expected use of the tool.
- `get_system_info` also carries `app_deployment` now. The CPU architecture it
  reports is what decides which `.swu` an add-on must be built for, so the
  architecture rule belongs on that result.
- `device_summary` carries `app_deployment`, so the rules land on the orientation
  call the tool description already recommends as a first step.

### Fixed

- Build verification now asserts that no nuance entry references a trigger outside
  `TRIGGERS`. Trigger names are not validated at runtime, so a typo made an entry
  dead with no error anywhere. The reverse check is deliberately absent: a declared
  trigger with no entries yet is reserved, not broken, which is currently true of
  `reboot`.

---

## v1.3.0 — 2026-09-18

### Added

- **`uos_nuance.py`**: the u-OS rules and traps that have to ship with the server,
  as data rather than prose buried in docstrings. Entries carry a version
  predicate (`applies_to`), topic `triggers`, a severity, and an `observed` field
  recording the failure that earned the entry its place.
- **Just-in-time surfacing**: matching entries are attached to tool results at the
  point they are relevant, rather than left in a resource the model may never
  read. `factory_reset` returns the destructive-action warning with its result,
  `get_update_config` returns the upgrade rules, and so on. Same mechanism
  `ssh_exec` already used to return sudo guidance when sudo fails.
- **Version filtering**: entries are matched against the device's real firmware
  version, read once and cached like the OAuth token. An entry whose version
  cannot be confirmed is still returned, marked `version_unverified`, because
  withholding a blocker is worse than showing one that may not apply.
- **`docs://u-os-nuance`** resource rendering the whole set.
- **`UOS_NUANCE_FILE`**: point at a JSON file to override entries by `id` or add
  new ones, so a deployed bundle can be corrected without a rebuild. A malformed
  override falls back to the built-in set instead of failing the server.
- **`UOS_DOCS_URL`**: documentation base URL is no longer pinned in the source.

### Changed

- `docs://u-os-wiki` is now an index of pages. The firmware upgrade sequence, the
  part-number-to-minimum-version table and the release-specific warnings that were
  compiled into the server have been removed: reference data changes with every
  product, and a copy inside a server goes stale silently. The rules those notes
  carried were kept, as nuance entries.
- The version-pinned claim about the IO Configurator under u-OS 2.7 has moved out
  of the `hub_list_providers` docstring and into the nuance set, where it carries
  the version range it actually applies to.
- `steering/u-os-nuance.md` is generated from `uos_nuance.py` during the build,
  replacing the hand-maintained `steering/u-os-docs-reference.md` that held a
  second copy of the same facts. Two copies of a volatile table will drift; one
  generated artifact cannot.
- Build verification now validates the nuance set. A malformed set fails quietly
  at runtime and simply stops shipping rules, which is worse than a loud failure
  during the build.

### Notes

- The bar for a new nuance entry is an observed agent failure. Anything readable
  from the API, or that a competent model infers, does not go in. Entries with an
  upper bound in `applies_to` or a `review_by` date are expected to be deleted.

---

## v1.2.0 — 2026-09-18

### Added

- **`uos-mcp-server.exe` launcher**: MCP clients now need a single path and no
  `args`. The launcher resolves the bundled interpreter relative to its own
  location, so the bundle folder can be dropped anywhere and still work. Built
  during packaging with the .NET Framework `csc.exe` included in Windows, so it
  adds no build prerequisite.
- **`deploy.ps1`**: installs a built bundle to a runtime location outside the
  repository (default `C:\Tools\uos-mcp-server`). Refuses to overwrite a running
  server, verifies the deployed copy by importing dependencies with the deployed
  interpreter and driving an MCP handshake through the launcher, and restores the
  previous install if either check fails.

### Changed

- The server is now launched with `-E -s -u`. `-E` and `-s` stop a Python
  installation on the host from leaking `PYTHONHOME`/`PYTHONPATH`/user
  site-packages into the bundled runtime; `-u` unbuffers the stdio transport.
- `dist\standalone\` is build staging only and is no longer tracked in git. The
  runnable copy belongs at an external prefix. Running the server from inside the
  repo caused every rebuild to fail on files the running server held open.
- `build.ps1` verification now drives a real MCP `initialize` through the launcher
  in addition to checking imports.

### Removed

- `python\Scripts\` is stripped from the bundle. Every executable in it was a
  console-script trampoline with the build-time interpreter path baked in, so all
  of them failed with `uv trampoline failed to canonicalize script path` once the
  bundle was extracted anywhere else.

### Fixed

- `build.ps1` no longer orphans `dist\standalone-old-<pid>\` directories. Cleanup
  of a locked staging folder was dispatched to a background job that routinely
  outlived the script; it is now synchronous and reports when it cannot finish.

---

## v1.1.0 — 2026-08-19

### Added

- **sudo support with guided enablement**: The `ssh_exec` tool now detects when a
  command fails due to missing passwordless sudo and returns structured guidance
  (`sudo_error` flag + `sudo_guidance` text) with step-by-step instructions for the
  user to enable and later disable it on the device.

### Changed

- `ssh_exec` docstring updated to explicitly encourage AI models to attempt `sudo`
  commands rather than refusing preemptively. The tool handles the error case and
  provides actionable instructions.

### Notes

- Enabling passwordless sudo requires a one-time manual SSH session to the device.
  This is intentional — it keeps the security decision in human hands while still
  allowing full automation once enabled.

---

## v1.0.0 — 2026-08-18

Initial release.

- OAuth2 client credentials authentication with automatic token refresh
- Full u-OS Administration API coverage (network, system, security, updates, logging)
- Data Hub provider and variable read/write
- SSH command execution proxy (`ssh_exec`)
- `device_summary` convenience tool
- `docs://u-os-wiki` resource with firmware upgrade paths and documentation links
- Steering file with u-OS documentation reference
