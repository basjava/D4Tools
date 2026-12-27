#!/usr/bin/env python3
"""Sync a GitHub Release (notes + assets) to the Gitee mirror repo.

Triggered by the sync-to-gitee workflow:
- release published  -> syncs that release
- workflow_dispatch  -> syncs the latest GitHub release (backfill / retry)

Idempotent: existing Gitee release and same-name attachments are reused,
only missing attachments are uploaded, so re-runs are safe.
"""
import json
import os
import sys
import tempfile
import urllib.request
import uuid

GH_REPO = os.environ.get("GITHUB_REPOSITORY", "basjava/D4Tools")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GITEE_OWNER = "zhendou"
GITEE_REPO = "D4Tools"
GITEE_TOKEN = os.environ["GITEE_TOKEN"]
GITEE_API = f"https://gitee.com/api/v5/repos/{GITEE_OWNER}/{GITEE_REPO}"
MAX_ATTACH_MB = 100  # Gitee single-attachment hard limit


def http(method, url, data=None, headers=None, raw=False):
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=3600) as resp:
        body = resp.read()
    return body if raw else json.loads(body or b"{}")


def gh_get(path):
    headers = {"Accept": "application/vnd.github+json"}
    if GH_TOKEN:
        headers["Authorization"] = f"Bearer {GH_TOKEN}"
    return http("GET", f"https://api.github.com{path}", headers=headers)


def gitee(method, path, payload=None):
    sep = "&" if "?" in path else "?"
    url = f"{GITEE_API}{path}{sep}access_token={GITEE_TOKEN}"
    data = None
    headers = {}
    if payload is not None:
        payload = dict(payload, access_token=GITEE_TOKEN)
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    return http(method, url, data=data, headers=headers)


def upload_attachment(release_id, filepath, filename):
    boundary = uuid.uuid4().hex
    with open(filepath, "rb") as f:
        content = f.read()
    parts = []
    for name, value in [("access_token", GITEE_TOKEN), ("release_id", str(release_id))]:
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
        )
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{filename}\"\r\nContent-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + content
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return http(
        "POST",
        f"{GITEE_API}/releases/{release_id}/attach_files",
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def main():
    event_path = os.environ.get("GITHUB_EVENT_PATH", "")
    release = None
    if event_path and os.path.exists(event_path):
        with open(event_path) as f:
            release = json.load(f).get("release")
    if not release:
        release = gh_get(f"/repos/{GH_REPO}/releases/latest")
    tag = release["tag_name"]
    name = release.get("name") or tag
    body = release.get("body") or ""
    print(f"Syncing release {tag} ({name}) to Gitee")

    existing = gitee("GET", "/releases?per_page=100")
    gitee_release = next((r for r in existing if r.get("tag_name") == tag), None)
    if gitee_release:
        print(f"Gitee release already exists: id={gitee_release['id']}")
    else:
        gitee_release = gitee(
            "POST",
            "/releases",
            {
                "tag_name": tag,
                "name": name,
                "body": body,
                "target_commitish": "main",
            },
        )
        print(f"Created Gitee release: id={gitee_release['id']}")
    release_id = gitee_release["id"]

    attachments = gitee("GET", f"/releases/{release_id}/attach_files?per_page=100")
    have = {a.get("name") for a in attachments}
    print(f"Existing Gitee attachments: {sorted(have)}")

    failed = []
    for asset in release.get("assets", []):
        fname, size = asset["name"], asset["size"]
        if fname in have:
            print(f"Skip (already on Gitee): {fname}")
            continue
        if size > MAX_ATTACH_MB * 1024 * 1024:
            print(f"::warning::{fname} is {size/1048576:.1f}MB, over Gitee {MAX_ATTACH_MB}MB limit, skipped")
            continue
        print(f"Downloading {fname} ({size/1048576:.1f}MB) from GitHub...")
        headers = {"Accept": "application/octet-stream"}
        if GH_TOKEN:
            headers["Authorization"] = f"Bearer {GH_TOKEN}"
        data = http("GET", asset["url"], headers=headers, raw=True)
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        try:
            print(f"Uploading {fname} to Gitee...")
            result = upload_attachment(release_id, tmp_path, fname)
            if result.get("id"):
                print(f"Uploaded {fname}: id={result['id']}")
            else:
                failed.append(fname)
                print(f"::error::Upload of {fname} returned no id: {result}")
        except Exception as e:  # keep going with other assets
            failed.append(fname)
            print(f"::error::Upload of {fname} failed: {e}")
        finally:
            os.unlink(tmp_path)

    if failed:
        print(f"::error::Failed attachments: {failed}")
        sys.exit(1)
    print("Release sync done.")


if __name__ == "__main__":
    main()
