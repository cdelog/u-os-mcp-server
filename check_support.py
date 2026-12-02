# SPDX-FileCopyrightText: 2026 Christopher Deloglos
#
# SPDX-License-Identifier: MIT
"""Offline self-check for the Support Center tools. No network is contacted.

Run from the repository root:  .venv\\Scripts\\python.exe check_support.py
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import random
import sys
import tempfile
import zipfile

import httpx

os.environ.pop("UOS_DEVICES_FILE", None)
os.environ.update(
    UOS_BASE_URL="https://10.0.0.1",
    UOS_CLIENT_ID="env-id",
    UOS_CLIENT_SECRET="env-secret",
)

import uos_mcp_server as s  # imported after the environment is set, on purpose

DAM = "https://assets.dam.weidmueller.com/assets/api/0000/Original/"


def make_pdf(text: str | None) -> bytes:
    """A one-page PDF, with a line of text or with no text layer at all."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref,
    )
    return bytes(out)


def make_zip() -> bytes:
    """A zip larger than the first tail read, so only its end is fetched."""
    buffer = io.BytesIO()
    noise = random.Random(1).randbytes(200_000)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("u-os-app-codesys-control-UC20-M3000-4.20.1.0-1.swu", noise)
        archive.writestr("u-os-app-codesys-control-UC20-WL2000-AC-4.20.1.0-1.swu", b"swu")
    return buffer.getvalue()


PDF = make_pdf("Hello u-OS")
BLANK_PDF = make_pdf(None)
ZIP = make_zip()
FILES = {
    "notes.pdf": PDF,
    "scan.pdf": BLANK_PDF,
    "firmware.zip": ZIP,
    "app.swu": b"swu payload",
}
CATALOGUE = {"total": 2, "result": [
    {
        "name": "u-os-app-node-red-host", "title": "Node-RED", "version": "4.1.8-1",
        "link": {"label": "nr-wl.swu", "href": DAM + "nr-wl.swu"},
        "relatedProducts": [
            {"productNumber": "1334950000", "shortText": "UC20-WL2000-AC"},
            {"productNumber": "2928020000", "shortText": "UC20-WL2000-AC-CAN"},
        ],
        "vendor": {"name": "Weidmueller Open Source"},
    },
    {
        "name": "u-os-app-u-link", "title": "u-link Remote Access", "version": "1.1.2-1",
        "link": {"label": "ulink-s4500.swu", "href": DAM + "ulink-s4500.swu"},
        "relatedProducts": [{"productNumber": "8000135923", "shortText": "UC20-S4500"}],
    },
]}
searches: list[dict[str, object]] = []
served: list[httpx.Request] = []


def search_result(title: str, file: str) -> dict[str, object]:
    return {
        "title": title,
        "link": {"label": file, "href": DAM + file},
        "relatedProducts": [{"productNumber": "2682630000", "shortText": "IOT-GW30-4G-EU"}],
        "fileSize": 1,
        "lastModificationDate": "1778593056000",
        "assetClassificationHierarchyId": "APPS_ID",
        "type": "Download",
    }


def handler(request: httpx.Request) -> httpx.Response:
    served.append(request)
    url = str(request.url)
    if url == s._SUPPORT_SEARCH_URL:
        body = json.loads(request.content)
        searches.append(body)
        query = body["query"]
        if query == "twice.pdf":
            results = [search_result("A", "twice.pdf"), search_result("B", "twice.pdf")]
        elif query in FILES:
            results = [search_result(f"Title of {query}", query)]
        else:
            results = [
                search_result("u-OS Firmware Version 2.10.0", "UC20-WL2000-AC-FW_u-OS_2.10.0.zip"),
                search_result("u-OS Release Notes", "UC20-WL2000-AC_release-notes.pdf"),
            ]
        return httpx.Response(200, json={"total": len(results), "result": results})
    if url == s._APP_CATALOGUE_URL:
        return httpx.Response(200, json=CATALOGUE)
    name = url.rsplit("/", 1)[-1]
    if name == "short.bin":  # promises 10 bytes, sends 3
        return httpx.Response(200, headers={"content-length": "10"}, content=b"abc")
    if name == "norange.zip":  # ignores Range and would send everything
        return httpx.Response(200, content=ZIP)
    data = FILES.get(name)
    if data is None:
        return httpx.Response(404)
    wanted = request.headers.get("range", "")
    if wanted.startswith("bytes=-"):
        tail = data[-int(wanted[len("bytes=-"):]):]
        start = len(data) - len(tail)
        return httpx.Response(
            206, content=tail,
            headers={"content-range": f"bytes {start}-{len(data) - 1}/{len(data)}"},
        )
    return httpx.Response(200, content=data)


s._support_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
s.UOS_DOWNLOAD_DIR = tempfile.mkdtemp(prefix="uos-support-check-")


def run(coro: object) -> object:
    return asyncio.run(coro)  # type: ignore[arg-type]


def refused(coro: object, *words: str) -> None:
    """Assert the call raises a ToolError whose message contains every word."""
    try:
        run(coro)
    except s.ToolError as exc:
        assert all(w in str(exc) for w in words), f"{words} not in: {exc}"
        return
    raise AssertionError(f"not refused: {words}")


def saved() -> set[str]:
    return set(os.listdir(s.UOS_DOWNLOAD_DIR))


# Search: the request mirrors the Support Center app, results are trimmed.
found = run(s.support_search("u-OS Firmware Version 2.10.0", title_only=True, exact=True))
body = searches[-1]
assert body["searchConfig"]["searchArea"] == "DownloadTitle", body
assert body["filterConfig"] == {"searchResultTypes": ["Download"]}, body
assert body["paging"]["size"] == 100, "exact must ask for a full page"
assert [i["title"] for i in found["items"]] == ["u-OS Firmware Version 2.10.0"], found
item = found["items"][0]
assert item["url"].startswith(DAM) and item["products"] == ["IOT-GW30-4G-EU"], item
assert item["last_edited"] == "2026-05-12", item
assert "support-products-are-not-device-coverage" in [n["id"] for n in found["nuance"]]

run(s.support_search("anything", types=[], limit=500))
assert "filterConfig" not in searches[-1] and searches[-1]["paging"]["size"] == 100
assert searches[-1]["searchConfig"]["searchArea"] == "Global"

# App Hub catalogue: filter by device name or article number, and by app.
apps = run(s.support_apps(product="UC20-WL2000-AC-CAN"))
assert [a["name"] for a in apps["items"]] == ["u-os-app-node-red-host"], apps
assert run(s.support_apps(product="8000135923"))["items"][0]["file"] == "ulink-s4500.swu"
assert run(s.support_apps(product="UC20-WL2000"))["items"] == [], "device match must be exact"
assert [a["title"] for a in run(s.support_apps(app="NODE-red"))["items"]] == ["Node-RED"]
notes = [n["id"] for n in apps["nuance"]]
assert "app-catalogue-has-no-minimum-firmware" in notes, notes
assert "codesys-runtime-is-not-in-the-app-hub" in notes, notes

# Downloads come only over HTTPS from Weidmueller hosts, with safe file names.
before = len(served)
refused(s.support_download("http://assets.dam.weidmueller.com/x.pdf"), "Refusing")
refused(s.support_download("https://example.com/x.pdf"), "Refusing")
refused(s.support_download("https://assets.dam.weidmueller.com:8443/x.pdf"), "Refusing")
refused(s.support_download(DAM + "..%2F..%2Fevil.exe"), "unsafe file name")
refused(s.support_download(DAM + "c%3Aevil.exe"), "unsafe file name")
refused(s.support_download(DAM), "unsafe file name")
assert len(served) == before and saved() == set(), "a refused download touched the network or disk"

# A complete download is kept byte for byte, an incomplete or wrong one is not.
got = run(s.support_download(DAM + "app.swu", sha256=hashlib.sha256(b"swu payload").hexdigest()))
assert got["sha256_verified"] and got["size"] == len(b"swu payload"), got
with open(got["path"], "rb") as f:
    assert f.read() == b"swu payload"
assert "text" not in got, "only PDFs are converted"
bad = run(s.support_download(DAM + "notes.pdf", sha256="00" * 32))
assert bad["error"] and "expected" in bad["message"], bad
try:
    short = run(s.support_download(DAM + "short.bin"))
    assert short["error"] and "3 of 10" in short["message"], short
except s.ToolError:
    pass  # httpx may reject the short body itself. Either way nothing may be kept.
missing = run(s.support_download(DAM + "missing.pdf"))
assert missing["error"] and missing["status"] == 404, missing
assert saved() == {"app.swu"}, f"a failed download left files behind: {saved()}"

# A file name resolves through an exact search, and must match exactly one file.
by_name = run(s.support_download("app.swu", pdf_to_text=False))
assert by_name["url"] == DAM + "app.swu", by_name
refused(s.support_download("twice.pdf"), "matched 2 files")

# A PDF is kept untouched and its text goes next to it.
pdf = run(s.support_download(DAM + "notes.pdf"))
with open(pdf["path"], "rb") as f:
    assert f.read() == PDF, "the PDF on disk differs from the one served"
assert pdf["sha256"] == hashlib.sha256(PDF).hexdigest()
assert "Hello u-OS" in pdf["text"] and pdf["pages"] == 1 and pdf["pages_without_text"] == 0, pdf
assert pdf["truncated"] is False and "text_note" not in pdf, pdf
with open(pdf["text_path"], encoding="utf-8") as f:
    assert f.read() == pdf["text"]
scan = run(s.support_download(DAM + "scan.pdf"))
assert scan["pages_without_text"] == 1 and "text_note" in scan, scan
raw = run(s.support_download(DAM + "scan.pdf", pdf_to_text=False))
assert "text" not in raw and "text_path" not in raw, raw

# A zip's file list comes from its end alone.
listing = run(s.support_zip_contents(DAM + "firmware.zip"))
assert [e["name"] for e in listing["entries"]] == [
    "u-os-app-codesys-control-UC20-M3000-4.20.1.0-1.swu",
    "u-os-app-codesys-control-UC20-WL2000-AC-4.20.1.0-1.swu",
], listing
assert listing["size"] == len(ZIP), listing
ranges = [r.headers.get("range") for r in served if str(r.url).endswith("firmware.zip")]
assert ranges == ["bytes=-65536"], f"expected one tail read, got {ranges}"
refused(s.support_zip_contents(DAM + "norange.zip"), "HTTP 200")
refused(s.support_zip_contents(DAM + "app.swu"), "not a readable zip")

sys.stdout.write("check_support: all checks passed\n")
