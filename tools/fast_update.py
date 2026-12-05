#!/usr/bin/env python3
"""
Boali Fast Direct GitHub Code Synchronizer
==========================================
Instantly downloads modified source files directly from GitHub raw content
in under 3 seconds without parsing huge manifests or touching 1.2 GB release zips.

Usage:
  python tools/fast_update.py
"""

import json
import os
import sys
import urllib.request

REPO = os.environ.get("BOALI_UPDATE_REPO", "arammoostafaye/boali-radiology-workstation")
BRANCH = "main"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def log(msg: str):
    print(f"[*] {msg}", flush=True)


def update_from_github():
    log(f"Checking latest changes from GitHub ({REPO} @ {BRANCH})...")
    commit_api = f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"
    req = urllib.request.Request(
        commit_api,
        headers={"User-Agent": "Boali-Fast-Updater", "Accept": "application/vnd.github+json"},
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        log(f"[!] GitHub API error: {e}")
        return False

    sha = data.get("sha", "")[:8]
    message = data.get("commit", {}).get("message", "").split("\n")[0]
    log(f"Latest commit: {sha} — '{message}'")

    # Read CHANGES.json to ensure ALL modified files are reliably pulled
    changes_url = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/CHANGES.json"
    files_to_sync = []
    try:
        c_req = urllib.request.Request(changes_url, headers={"User-Agent": "Boali-Fast-Updater"})
        with urllib.request.urlopen(c_req, timeout=10) as c_resp:
            c_data = json.loads(c_resp.read().decode("utf-8"))
            files_to_sync = c_data.get("files", [])
    except Exception:
        pass

    if not files_to_sync:
        for f in data.get("files", []):
            fn = f.get("filename")
            if fn and not fn.startswith((".github/", ".git")):
                files_to_sync.append(fn)

    log(f"Found {len(files_to_sync)} files in CHANGES.json to sync. Downloading updates directly...")
    updated_count = 0

    for filename in files_to_sync:
        status = "modified" 

        local_path = os.path.join(ROOT_DIR, *filename.split("/"))
        raw_url = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{filename}"

        if status == "removed":
            if os.path.isfile(local_path):
                os.remove(local_path)
                log(f" - Deleted: {filename}")
            continue

        log(f" - Updating: {filename} ...")
        try:
            r = urllib.request.Request(raw_url, headers={"User-Agent": "Boali-Fast-Updater"})
            with urllib.request.urlopen(r, timeout=15) as u_resp:
                content = u_resp.read()
            os.makedirs(os.path.dirname(local_path), exist_ok=True)
            with open(local_path, "wb") as out_f:
                out_f.write(content)
            updated_count += 1
        except Exception as e:
            log(f"   [!] Failed to download {filename}: {e}")

    log(f"[✓] Fast update complete! {updated_count} files successfully applied.")
    return True


if __name__ == "__main__":
    success = update_from_github()
    if not success:
        sys.exit(1)
