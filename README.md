<!-- SPDX-FileCopyrightText: 2026 Christopher Deloglos -->
<!-- SPDX-License-Identifier: MIT -->

<a id="readme-top"></a>

[![Contributors][contributors-shield]][contributors-url]
[![Forks][forks-shield]][forks-url]
[![Stargazers][stars-shield]][stars-url]
[![Issues][issues-shield]][issues-url]
[![MIT License][license-shield]][license-url]

<br />
<div align="center">
  <h3 align="center">u-OS MCP Server v1.7.0</h3>

  <p align="center">
    Give any AI assistant direct access to a Weidmüller u-OS controller.
    <br />
    <a href="#usage"><strong>Explore the docs »</strong></a>
    <br />
    <br />
    <a href="https://github.com/cdelog/u-os-mcp-server/issues/new?labels=bug">Report Bug</a>
    &middot;
    <a href="https://github.com/cdelog/u-os-mcp-server/issues/new?labels=enhancement">Request Feature</a>
  </p>
</div>

> [!IMPORTANT]
> **Unofficial, community-made project.** It is not affiliated with, endorsed by or supported by Weidmüller, and Weidmüller is not responsible for it. Report problems with this tool here, not to Weidmüller support. u-OS and Weidmüller are trademarks of Weidmüller Interface GmbH & Co. KG.
>
> Some tools change a device's configuration, reboot it or factory-reset it. Use them at your own risk.

<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#built-with">Built With</a></li>
      </ul>
    </li>
    <li>
      <a href="#getting-started">Getting Started</a>
      <ul>
        <li><a href="#prerequisites">Prerequisites</a></li>
        <li><a href="#installation">Installation</a></li>
      </ul>
    </li>
    <li>
      <a href="#usage">Usage</a>
      <ul>
        <li><a href="#connecting-devices">Connecting devices</a></li>
        <li><a href="#environment-variables">Environment variables</a></li>
        <li><a href="#administration-api-tools">Administration API tools</a></li>
        <li><a href="#variable-data-hub-tools">Variable Data Hub tools</a></li>
        <li><a href="#support-center-tools">Support Center tools</a></li>
        <li><a href="#ssh-shell-proxy">SSH shell proxy</a></li>
        <li><a href="#documentation-and-nuance">Documentation and nuance</a></li>
        <li><a href="#notes">Notes</a></li>
      </ul>
    </li>
    <li><a href="#roadmap">Roadmap</a></li>
    <li>
      <a href="#contributing">Contributing</a>
      <ul>
        <li><a href="#development">Development</a></li>
      </ul>
    </li>
    <li><a href="#license">License</a></li>
    <li><a href="#contact">Contact</a></li>
    <li><a href="#acknowledgments">Acknowledgments</a></li>
  </ol>
</details>



## About The Project

An MCP server for Weidmüller u-OS controllers. It gives an AI assistant five capabilities:

1. **Administration API**: network, security, logging, system info, updates, reboot, factory reset
2. **Variable Data Hub API**: read and write I/O variables, list providers
3. **SSH shell proxy**: run commands on the device's Linux shell without separate SSH setup
4. **Documentation and nuance**: a documentation index plus the rules and traps an agent gets wrong, attached to the tool results they apply to
5. **Support Center and downloads**: search firmware, apps, CODESYS and release notes, list the App Hub catalogue, and download files to the PC, with release-note PDFs converted to text

32 tools in total. You give the agent each device's address and login in the chat, and the server keeps them in memory for the session, so swapping between devices needs no config edit or restart. OAuth2 tokens are cached and refreshed automatically. TLS verification is off for devices, because u-OS uses self-signed certificates on the LAN, and on for the Support Center tools.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

### Built With

* [Python](https://www.python.org/) 3.10 or later
* [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
* [HTTPX](https://www.python-httpx.org/)
* [AsyncSSH](https://asyncssh.readthedocs.io/)
* [pypdf](https://pypdf.readthedocs.io/)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## Getting Started

### Prerequisites

* A u-OS device reachable over HTTPS from the PC that runs the server, and its login (user and password).
* For the REST tools, an OAuth2 client on the device. The agent can make one from the login with `create_api_client`, which needs SSH enabled on the device. Otherwise create one in the u-OS web UI: go to Settings, then OAuth2, and create a client with the `client_credentials` grant type. Grant all `u-os-adm.*` and `hub.*` scopes.
* For `ssh_exec`: SSH enabled on the device (u-OS Administration, Security, SSH toggle).
* Windows, for the standalone bundle. To run from source on any OS, [uv](https://docs.astral.sh/uv/getting-started/installation/).

The Support Center tools need none of the above. They only need Internet access.

### Installation

#### Standalone bundle (no install required)

1. Download `uos-mcp-server-v1.7.0-standalone-win64.zip` from the [latest release](https://github.com/cdelog/u-os-mcp-server/releases/latest) and unzip it wherever you keep tools:

   ```
   C:\Tools\uos-mcp-server\
       uos-mcp-server.exe <- point your MCP client at this
       python\            <- bundled Python runtime
       uos_mcp_server.py  <- the server (readable, editable)
       uos_nuance.py      <- shipped u-OS rules and traps (readable, editable)
       run.bat            <- fallback launcher
       README.md
       steering\          <- generated, for clients that support steering
   ```

   Put that folder anywhere you like. `uos-mcp-server.exe` works out where it lives and finds the runtime next to itself, so no paths are baked in.

2. Add the server to your MCP config (Kiro: `.kiro/settings/mcp.json`, VS Code: equivalent):

   ```json
   {
     "mcpServers": {
       "u-os": {
         "command": "C:\\Tools\\uos-mcp-server\\uos-mcp-server.exe"
       }
     }
   }
   ```

   One path, no `args`, no `env`. No Python install, no uv, no pip. The bundled runtime has everything. Device addresses and logins come from the chat, see [Connecting devices](#connecting-devices).

If a client rejects the executable for any reason, invoke the interpreter directly instead:

```json
"command": "C:\\Tools\\uos-mcp-server\\python\\python.exe",
"args": ["-E", "-s", "-u", "C:\\Tools\\uos-mcp-server\\uos_mcp_server.py"]
```

`-E -s` stop a Python installation already on the machine from leaking `PYTHONHOME` or `PYTHONPATH` into the bundled runtime. `-u` unbuffers stdio, which MCP uses as its transport. `uos-mcp-server.exe` applies all three for you.

There is also `run.bat`, which does the same thing. Prefer the `.exe`: some MCP clients refuse to spawn `.bat` or `.cmd` files without a shell.

#### Run from source

Requires [uv](https://docs.astral.sh/uv/getting-started/installation/). Replace the command and args with:

```json
"command": "uv",
"args": ["run", "C:\\path\\to\\uos_mcp_server.py"]
```

`uv run` installs the dependencies on first launch.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## Usage

Tell the agent which device to use and how to log in, then start with `device_summary`. It gives the model the nameplate, system info, network, security, update settings and Data Hub providers in one call.

### Connecting devices

The server holds no device settings. Give the agent the address and login in plain words:

> Connect to the M4000 at 192.168.1.101, user admin, password `...`, and make it an API client.

The agent calls `connect_device` with the address and login, then `create_api_client` for the REST tools.

| Tool | Description |
|------|-------------|
| `connect_device` | Connect a device for this session: its address, the u-OS login, and an OAuth2 client if you already have one. It checks the login against the device |
| `create_api_client` | Make an OAuth2 client for the REST tools from the device login, over SSH |
| `list_devices` | The connected devices and which logins each has. It never returns credentials |

- `connect_device` contacts the device to check the login, so a wrong password or an unreachable address fails there with a clear message, not three tool calls later. Its result reports `ssh` and `api_client` for the logins it proved.
- The server reads no device settings from the MCP config and writes none to disk on the PC. Logins stay in its memory until the MCP client stops it, so a new session connects again.
- No tool returns a password or secret. They do appear in the `connect_device` call itself, which your MCP client may log, so treat the chat history the way you treated the old config file.
- Every device tool takes a `device` argument: the name given to `connect_device`, by default the device's address. With more than one device connected it is required, so a `system_reboot` or `factory_reset` never lands on a device by default.
- To swap devices, connect again. Connecting at an address or under a name already in use replaces that device and drops its cached token and firmware details. If a device is swapped without telling the agent, the next REST call says the device at that address refused the client, and the agent connects again.
- Calls to different devices can run in parallel. Each device keeps its own token, and nuance is filtered against that device's own model and firmware.
- One server process is shared by every chat in the same MCP client. Two chats driving the same device can replace each other's connection; give each device its own name, or point them at different devices.

#### Making the API client

`create_api_client` saves you making the OAuth2 client in the web UI. It logs in over SSH with the device login, runs `sudo` with the same password, and adds a machine client the way Weidmüller's own scripts do:

| u-OS | How the client is added |
|------|-------------------------|
| 2.12 and later | A file in the IAM drop-in folder `/var/lib/u-os-iam/oauth-clients`, in the format of Weidmüller's public [deploy script](https://github.com/weidmueller/u-os-hub-client-rs/blob/main/examples/scripts/build_and_deploy_hub_examples_on_device.sh). The IAM stores only the secret's hash. |
| Earlier releases (checked on 2.8.0) | A call to the Ory Hydra admin socket `/run/hydra/admin.sock`, as the device's own `/usr/sbin/hydra-client-creator.sh` does. The client appears in the web UI like one made there. |

- It needs SSH enabled on the device (u-OS Administration, Security) and a user with admin rights.
- The client is named `uos_mcp_<this PC's name>` and gets the `u-os-adm.*` and `hub.variables.*` scopes the REST tools ask for.
- Its ID and secret are kept on the device in `/etc/credstore.encrypted/uos_mcp_<this PC's name>.creds`, encrypted with `systemd-creds` and the device's host key, as Weidmüller's scripts keep theirs. Later sessions and parallel agents on the same PC reuse that client, so clients don't pile up and no session rotates another's secret. Two PCs sharing a device get separate clients. If the stored client stops working, for example after you delete it in the web UI, the next call makes a new one.
- The secret stays in the server and is not returned. To use a client in another tool as well, create it in the web UI.

Without SSH, create the client in the web UI as described under [Prerequisites](#prerequisites) and give the agent its ID and secret along with the address.

The documented REST route for clients, `POST /u-os-iam/api/v1/auth/clients`, can't make the first one: it needs a token with `u-os-iam.write`, and the only documented way to get a token is a client you already have.

#### Why the login goes through a tool

A config file suits one fixed device. When devices swap on one address all day, the user knows which device is in front of them and the config doesn't. A tool call works in every MCP client.

The MCP specification forbids asking for passwords with a form [elicitation](https://modelcontextprotocol.io/specification/2025-11-25/client/elicitation). Its URL mode, added in the 2025-11-25 revision, has the user type a secret into a page the server serves, so it never passes through the model. That is the better route for secrets once your clients support it. Until then, `connect_device` takes secrets in and no tool hands them back.

### Environment variables

| Variable | Required | Description |
|----------|----------|-------------|
| `UOS_DOCS_URL` | No | Documentation base URL (default: the u-OS beta wiki) |
| `UOS_NUANCE_FILE` | No | JSON file overriding or extending the shipped nuance set |
| `UOS_DOWNLOAD_DIR` | No | Where `support_download` saves files (default: `Downloads\u-os` in your user folder) |

Upgrading from 1.x: delete `UOS_BASE_URL`, `UOS_CLIENT_ID`, `UOS_CLIENT_SECRET`, `UOS_SSH_USER`, `UOS_SSH_PASSWORD`, `UOS_SSH_KEY_PATH` and `UOS_DEVICES_FILE` from your MCP config, and the devices file if you had one. The server ignores them, and while they are set its "no device connected" error tells the agent so.

### Administration API tools

| Tool | Description |
|------|-------------|
| `device_summary` | All core device info in one call (nameplate, CPU, network, security, update config, hub providers) |
| `get_system_nameplate` | Digital nameplate (model, serial, firmware version) |
| `get_system_info` | CPU architecture, RAM, firmware |
| `get_system_disks` | Storage devices |
| `get_network_config` | Network configuration |
| `get_network_state` | Live network state (actual IPs, routes, link status) |
| `set_network_config` | Replace full network config (field-order sensitive, prefer PATCH) |
| `update_network_config` | Partial network update via JSON merge patch (RFC 7396) |
| `get_security_config` | Security settings (root access, SSH toggle) |
| `set_security_config` | Update security settings |
| `get_update_config` | Update/signed-update settings |
| `set_update_config` | Change update settings |
| `get_logging_entries` | Log entries (paginated, filterable by source) |
| `get_logging_sources` | List log sources (systemd services) |
| `create_logging_report` | Trigger log report generation (tar.gz) |
| `get_logging_report` | Download a generated report |
| `get_operation` | Poll long-running operation status |
| `system_reboot` | Reboot the device (takes ~2 minutes) |
| `factory_reset` | Erase all user data. Destructive. |

### Variable Data Hub tools

| Tool | Description |
|------|-------------|
| `hub_list_providers` | List all Data Hub providers, as `{"items": [...]}` |
| `hub_get_variables` | List variables from a provider (with optional prefix filter) |
| `hub_get_variable` | Read a single variable |
| `hub_set_variables` | Write multiple variables |
| `hub_set_variable` | Write a single variable |

If no I/O provider (`u_os_sbm`) appears, the I/O Configurator hasn't scanned and deployed yet. Open the u-OS web UI at `/io-configurator/#/overview`, click Scan, then Deploy.

Variable naming for I/O: `<module_type>_<slot>.process_data.channel_<N>.<di|ai|ao>`. Channels are 0-indexed: physical channel 1 = `channel_0`.

### Support Center tools

These talk to Weidmüller's public download sources, not to a device, so they take no `device` argument and need no login. They verify TLS.

| Tool | Description |
|------|-------------|
| `support_search` | Search the Support Center for firmware, apps, CODESYS and release notes. `title_only` and `exact` give one firmware version for every device family. |
| `support_apps` | The App Hub catalogue (the offline app list), filtered by device or app |
| `support_download` | Download a file to the PC. Release-note PDFs are also converted to text. |
| `support_zip_contents` | List the files inside a remote zip without downloading it, e.g. which devices a CODESYS runtime zip carries |

Nothing is installed on a device. Installing a downloaded `.swu` stays a deliberate step for the user.

How `support_download` treats files:

- Downloads come only over HTTPS from `assets.dam.weidmueller.com` and `drknsbrvasos2.cloudfront.net`. Anything else is refused before a request is made.
- The file is written to `<name>.part` and renamed only when its size matches the server's `Content-Length`, and its SHA-256 matches `sha256` if one was passed. A failed download leaves nothing behind.
- The result always carries the file's path and SHA-256.
- A PDF is never modified. With `pdf_to_text` (the default), its text goes to `<name>.pdf.txt` next to it and is returned inline, page by page, in layout mode so table columns stay apart. `pages_without_text` counts pages with no text layer, such as scans, and the result then says to read the PDF. Pass `pdf_to_text: false` to skip conversion.

### SSH shell proxy

The `ssh_exec` tool runs commands directly on the device's Linux shell. No separate SSH client setup, no key exchange dance, no "how do I SSH into u-OS" questions.

#### Prerequisites

1. SSH must be enabled on the device (u-OS Administration, Security, SSH toggle).
2. The agent needs the device login, passed to `connect_device`.

#### What you can do

- Inspect files: `cat`, `ls`, `df -h`, `free -m`, `top -bn1`
- Network diagnostics: `ip addr`, `ip link`, `ip route`, `ping`
- OS info: `uname -a`, `cat /etc/os-release`, `fw_printenv`
- Service status: `systemctl status <service>`
- Container management (with sudo): `sudo docker ps`, `sudo docker logs <name>`

#### What you cannot do: install an application

This is a shell for inspecting and diagnosing, not for installing. The root filesystem is a Yocto build mounted read-only, and there is no usable package manager: `apt` and `pip` are absent, and the `opkg` binary that does exist ships with no feeds configured. An application reaches u-OS as a container-based `.swu` add-on: a `manifest.json` describing an existing Docker image, packaged with `uc-aom-packager` and installed through the add-on manager.

That distinction is worth stating precisely rather than loosely. An earlier version of this rule simply said there was no `opkg`, which is false on hardware, and a rule an agent can disprove in one command is a rule it will discard wholesale.

Models reach for a native install anyway, because that is what a Linux box usually wants. So when a command looks like one, `ssh_exec` attaches the `app_deployment` nuance to its result, the same way it returns sudo guidance when sudo fails. `apt-get: not found` reads like a missing tool rather than the wrong approach entirely, and that is exactly the moment the correction is worth something.

#### sudo

`ssh_exec` runs `sudo` for you: it feeds the device password to `sudo -S` on stdin, so a command like `sudo docker ps` works without any passwordless-sudo setup. If the login genuinely cannot use sudo, the result carries `sudo_error` saying the user lacks admin rights. Always try the sudo command rather than refusing.

#### Device specifics

- DALOS (Yocto-based Linux, as `/etc/os-release` reports it), not Debian/Ubuntu. No apt.
- Interface names vary by device. The UC20-WL2000-AC on u-OS 2.8.0 uses `eth0`, `eth1` and `usb0`. Run `ip -br link` for the real names rather than assuming.
- Kernel: 6.6 PREEMPT_RT. CPU architecture varies (armv7l on the UC20-WL2000-AC); `get_system_info` reports it, and it decides which `.swu` an add-on needs.

### Documentation and nuance

Two resources, with a deliberate split between them.

`docs://u-os-wiki` is an index of documentation pages. Version numbers, part numbers, supported-version tables and the app catalogue are **not** duplicated into this server. That is reference data, it changes with every product, and a copy compiled into a server is a copy that goes stale without anyone noticing. Point `UOS_DOCS_URL` elsewhere if your documentation lives somewhere else. The index also links the add-on manifest schema and the packager user guide, so an agent told not to install natively has somewhere to go instead.

`docs://u-os-nuance` is the part that has to ship: short behavioural rules and traps that an agent cannot discover from the API and has been observed getting wrong. For example, downgrading u-OS 2.3.0 or later requires a factory reset first, and there is no API call that reveals that.

The dividing line is **rules and traps ship, tables and catalogues link.**

#### How nuance reaches the model

Not by hoping it reads a resource. Entries carry triggers, and the server attaches the matching ones to tool results at the point they become relevant. It's the same mechanism `ssh_exec` uses to return sudo guidance exactly when sudo fails. Calling `factory_reset` returns the destructive-action warning alongside the result, `get_update_config` returns the upgrade rules, and `get_system_info` returns the architecture rule, because the CPU architecture it reports is what decides which `.swu` an add-on has to be built for.

Most triggers fire on every call to the tools they are wired to. `app_deployment` on `ssh_exec` is the exception: it fires only when the command looks like a native install, because attaching packaging rules to every shell command would be noise.

Entries are also filtered against the device in front of the agent, not the product line: `applies_to` is a firmware version range and `models` is an optional list of product types or order codes. Both are read once and cached together. An entry whose version or model cannot be confirmed is still shown, marked `version_unverified` or `model_unverified`, because withholding a blocker is worse than showing one that may not apply.

Scoping by model is not cosmetic. Before it existed, a note saying u-OS 2.8.0 was withdrawn for the UC20-M3000 and M4000 fired on every device, which on a UC20-WL2000-AC means telling the user not to install the release that is current and correct for it.

Version detection deliberately does not hardcode an API path, so it matches on key names instead. That has one trap worth knowing if you extend it: a pattern loose enough to catch `SoftwareVersion` also catches `HardwareVersion`, and on the nameplate the hardware key comes first. Firmware-specific keys are therefore searched across the whole payload before a bare `version` is considered, with hardware, manifest, schema, protocol, API, kernel and python keys excluded outright. Getting this wrong does not soften the filtering, it inverts it.

#### Editing the nuance set

Everything lives in `uos_nuance.py`, as data. It ships in the bundle as plain text, so a deployed install can be corrected in place without a rebuild. Each entry records the observed failure that earned its place, so entries can be pruned later rather than accumulating forever. The bar for a new entry is an observed agent failure.

An entry needs `id`, `applies_to`, `triggers`, `severity` and `text`. Add `models` when the rule is about particular hardware, and leave it off when the rule is true of every device. Anything that names a product type in its text and not in `models` will be shown to devices it does not describe.

To patch without touching the bundle, point `UOS_NUANCE_FILE` at a JSON file. Entries sharing an `id` with a built-in replace it, and new ids are appended. A malformed override never takes the server down. It falls back to the built-in set.

`steering/u-os-nuance.md` in the bundle is generated from `uos_nuance.py` during the build, for clients that support steering files. Nothing depends on it. The server carries the same content itself.

### Notes

- Credentials reach the server only through `connect_device` and stay in its memory. They are never in source, config or on disk.
- `set_network_config` (PUT) is field-order sensitive. Prefer `update_network_config` (PATCH) for partial changes.
- `device_summary` runs six API calls in parallel to give the model a full picture in one shot.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## Roadmap

- [x] Administration API, Data Hub and SSH tools
- [x] Several devices from one server
- [x] Device logins from the agent, with the API client made from the login
- [x] Nuance attached to the tool results it applies to
- [x] Support Center search and downloads, with release-note PDFs as text
- [ ] URL-mode elicitation for passwords, so they never pass through the model
- [ ] Firewall tools (`get_firewall_config`, `get_firewall_active_config`): the Administration API exposes them read-only, and the server ships none yet
- [ ] Cache the App Hub catalogue between calls
- [ ] Read an app's manifest from its `.swu` without downloading it
- [ ] Background downloads, for clients that time out on large firmware files

See the [open issues](https://github.com/cdelog/u-os-mcp-server/issues) for proposed features and known issues.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## Contributing

Issues and pull requests are welcome. For anything bigger than a small fix, open an issue first so we can agree on the approach. The project rules are in [`AGENTS.md`](AGENTS.md), which AI coding agents read on their own.

1. Fork the project
2. Create your feature branch (`git checkout -b feature/my-change`)
3. Commit your changes (`git commit -m 'Add my change'`)
4. Push to the branch (`git push origin feature/my-change`)
5. Open a pull request

### Development

```
uos_mcp_server.py   <- the server, single file, the thing that matters
uos_nuance.py       <- shipped u-OS rules and traps, pure data plus a predicate
AGENTS.md           <- project rules for AI coding agents
check_devices.py    <- offline self-check for device handling
check_support.py    <- offline self-check for the Support Center tools
launcher\           <- C# source for uos-mcp-server.exe, compiled during build
build.ps1           <- bump version, build portable bundle, produce release zip
deploy.ps1          <- install a built bundle to its runtime location
dist\               <- gitignored in full
    standalone\     <- BUILD STAGING. assembled bundle. never run from here
    uos-mcp-server-v<ver>-standalone-win64.zip   <- the deliverable, attached to each GitHub release
```

Before a pull request, run the checks with the dev venv's Python. Both run offline.

```powershell
uvx ruff check .
.venv\Scripts\python.exe check_devices.py
.venv\Scripts\python.exe check_support.py
```

#### Build and deploy

```powershell
.\build.ps1 -Version "1.2.0"   # bumps version, assembles dist\standalone\, makes the zip
.\deploy.ps1                    # installs dist\standalone\ to C:\Tools\uos-mcp-server
```

`build.ps1` needs [uv](https://docs.astral.sh/uv/getting-started/installation/) and 7-Zip on PATH. It downloads a trimmed portable CPython, installs the four dependencies into it, compiles the launcher, verifies both the imports and a live MCP handshake through the launcher, and zips the result.

The launcher is compiled with the .NET Framework `csc.exe` that ships inside Windows, so it adds no build prerequisite and produces a ~7 KB dependency-free exe.

The runtime lives **outside** this repo, at `C:\Tools\uos-mcp-server` by default. That separation is deliberate. When the MCP server ran directly out of `dist\standalone\`, every rebuild tried to delete a directory whose DLLs the running server had open. The build would fail, or leave an orphaned `dist\standalone-old-<pid>\` folder behind. Keeping the runtime at an external prefix means a build never touches files that are in use.

`deploy.ps1` options:

| Option | Effect |
|--------|--------|
| *(none)* | Install `dist\standalone\` to `C:\Tools\uos-mcp-server` |
| `-FromZip` | Install from the release zip instead, exactly as an external user receives it |
| `-Target <path>` | Install somewhere else |
| `-Force` | Deploy even if something is running from the target |

The deploy moves the old install aside, copies the new one in, then verifies it by importing the dependencies with the *deployed* interpreter. If either step fails it puts the previous install back, so a bad deploy does not leave you without a working server.

Disable the u-OS MCP server in your client before deploying over a live install, or the copy will fail on locked files. `deploy.ps1` checks for this and refuses rather than half-overwriting the runtime.

#### Why the launcher is hand-rolled

`pip` and `uv` can generate a `uos-mcp-server.exe` from a `[project.scripts]` entry point. Those generated launchers are unusable here: each embeds an **absolute** path to the interpreter that existed at install time. Build in a temp directory, zip, extract to `C:\Tools`, and the launcher fails with `uv trampoline failed to canonicalize script path`.

`launcher\launcher.cs` resolves its own module path at runtime instead, so the bundle stays movable. For the same reason `build.ps1` deletes `python\Scripts\` from the bundle: everything in there is one of those absolute-path trampolines and none of it works once shipped.

### Top contributors:

<a href="https://github.com/cdelog/u-os-mcp-server/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=cdelog/u-os-mcp-server" alt="contrib.rocks image" />
</a>

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## License

Distributed under the MIT License. See [`LICENSE`](LICENSE) for more information.

The standalone bundle also ships Python and third-party packages under their own licenses, each in `python\Lib\site-packages\*.dist-info`. Among them: pypdf (BSD-3-Clause), AsyncSSH (EPL-2.0 or GPL-2.0-or-later) and certifi (MPL-2.0).

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## Contact

Christopher Deloglos, [@cdelog](https://github.com/cdelog)

Project Link: [https://github.com/cdelog/u-os-mcp-server](https://github.com/cdelog/u-os-mcp-server)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



## Acknowledgments

* [Model Context Protocol](https://modelcontextprotocol.io/) and its [Python SDK](https://github.com/modelcontextprotocol/python-sdk)
* [python-build-standalone](https://github.com/astral-sh/python-build-standalone), the portable runtime in the bundle
* Weidmüller's public [u-OS API specifications](https://github.com/weidmueller/u-os-hub-api) and [add-on packager documentation](https://github.com/weidmueller/uc-addon)
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



[contributors-shield]: https://img.shields.io/github/contributors/cdelog/u-os-mcp-server.svg?style=for-the-badge
[contributors-url]: https://github.com/cdelog/u-os-mcp-server/graphs/contributors
[forks-shield]: https://img.shields.io/github/forks/cdelog/u-os-mcp-server.svg?style=for-the-badge
[forks-url]: https://github.com/cdelog/u-os-mcp-server/network/members
[stars-shield]: https://img.shields.io/github/stars/cdelog/u-os-mcp-server.svg?style=for-the-badge
[stars-url]: https://github.com/cdelog/u-os-mcp-server/stargazers
[issues-shield]: https://img.shields.io/github/issues/cdelog/u-os-mcp-server.svg?style=for-the-badge
[issues-url]: https://github.com/cdelog/u-os-mcp-server/issues
[license-shield]: https://img.shields.io/github/license/cdelog/u-os-mcp-server.svg?style=for-the-badge
[license-url]: https://github.com/cdelog/u-os-mcp-server/blob/main/LICENSE
