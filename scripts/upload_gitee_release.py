#!/usr/bin/env python3
"""Create/reuse a Gitee Release for a git tag and upload a local EXE attachment.

Reads GITEE_TOKEN from the environment (never hardcoded or logged).
Idempotent by default: existing same-name attachments are skipped unless --replace
is passed.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import urllib.request

MAX_ATTACH_MB = 100


def _http_json(method, url, payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads((resp.read() or b"{}").decode("utf-8"))


def _gitee_api(api_base, token, method, path, payload=None):
    sep = "&" if "?" in path else "?"
    url = f"{api_base}{path}{sep}access_token={token}"
    if payload is not None:
        payload = {**payload, "access_token": token}
    return _http_json(method, url, payload=payload)


def _tag_notes(tag):
    try:
        out = subprocess.run(
            ["git", "for-each-ref", "--format=%(contents)", f"refs/tags/{tag}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        return (out.stdout or "").strip()
    except OSError:
        return ""


def _upload_attachment(api_base, token, release_id, filepath, filename):
    url = f"{api_base}/releases/{release_id}/attach_files"
    cmd = [
        "curl.exe" if os.name == "nt" else "curl",
        "-sS",
        "--fail-with-body",
        "--connect-timeout", "30",
        "--max-time", "7200",
        "--speed-limit", "1024",
        "--speed-time", "180",
        "--retry", "3",
        "--retry-delay", "15",
        "--retry-all-errors",
        "-F", f"access_token={token}",
        "-F", f"release_id={release_id}",
        "-F", f"file=@{filepath};filename={filename}",
        url,
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise RuntimeError(f"curl exit {out.returncode}: {(out.stdout or '')[:400]} {(out.stderr or '')[:400]}")
    return json.loads(out.stdout or "{}")


def main():
    parser = argparse.ArgumentParser(description="Upload local EXE to a Gitee Release.")
    parser.add_argument("--tag", required=True, help="Release tag (e.g. v0.7.16)")
    parser.add_argument("--target", default="main", help="Target branch/commitish for new release")
    parser.add_argument("--file", required=True, help="Local asset path (e.g. dist/D4Tools.exe)")
    parser.add_argument("--owner", default="basjava", help="Gitee repository owner")
    parser.add_argument("--repo", default="D4Tools", help="Gitee repository name")
    parser.add_argument("--name", default="", help="Release display title (defaults to tag)")
    parser.add_argument("--body", default="", help="Release notes (defaults to annotated tag message)")
    parser.add_argument("--replace", action="store_true", help="Delete existing same-name attachment before uploading")
    args = parser.parse_args()

    token = os.environ.get("GITEE_TOKEN", "").strip()
    if not token:
        print("ERROR: GITEE_TOKEN environment variable is not set.", file=sys.stderr)
        return 1

    asset_path = Path(args.file)
    if not asset_path.is_file():
        print(f"ERROR: Asset file not found: {asset_path}", file=sys.stderr)
        return 1
    size_mb = asset_path.stat().st_size / (1024 * 1024)
    if size_mb > MAX_ATTACH_MB:
        print(f"ERROR: {asset_path.name} is {size_mb:.1f} MB (exceeds Gitee {MAX_ATTACH_MB} MB limit).", file=sys.stderr)
        return 1

    api_base = f"https://gitee.com/api/v5/repos/{args.owner}/{args.repo}"
    existing = _gitee_api(api_base, token, "GET", "/releases?per_page=100")
    release = next((r for r in (existing or ()) if r.get("tag_name") == args.tag), None)
    if release:
        print(f"Reusing existing Gitee release {args.tag} (id={release['id']})")
    else:
        body = args.body or _tag_notes(args.tag) or f"Release {args.tag}"
        release = _gitee_api(
            api_base,
            token,
            "POST",
            "/releases",
            {
                "tag_name": args.tag,
                "name": args.name or args.tag,
                "body": body,
                "target_commitish": args.target,
            },
        )
        print(f"Created Gitee release {args.tag} (id={release['id']})")

    release_id = release["id"]
    attachments = _gitee_api(api_base, token, "GET", f"/releases/{release_id}/attach_files?per_page=100")
    same_name = [a for a in (attachments or ()) if a.get("name") == asset_path.name]
    if same_name:
        if not args.replace:
            print(f"Attachment '{asset_path.name}' already exists on Gitee release {args.tag}; skip (use --replace to overwrite).")
            return 0
        for att in same_name:
            _gitee_api(api_base, token, "DELETE", f"/releases/{release_id}/attach_files/{att['id']}")
            print(f"Deleted old attachment '{asset_path.name}' (id={att['id']})")

    print(f"Uploading {asset_path.name} ({size_mb:.2f} MB) to Gitee release {args.tag}...")
    result = _upload_attachment(api_base, token, release_id, str(asset_path), asset_path.name)
    if not result.get("id"):
        print(f"ERROR: Upload returned no attachment id: {result}", file=sys.stderr)
        return 1
    print(f"Uploaded {asset_path.name} successfully (id={result['id']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
