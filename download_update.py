import urllib.request
import json
import os

print("=" * 60)
print("Boali Radiology Workstation — Direct Instant Downloader")
print("=" * 60)

url = "https://raw.githubusercontent.com/arammoostafaye/boali-radiology-workstation/main/CHANGES.json"
print("[*] Fetching file list from GitHub...")

try:
    with urllib.request.urlopen(url, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    
    files = data.get("files", [])
    print(f"[✓] Version: {data.get('version')} ({len(files)} files to download)")
    print("-" * 60)

    for idx, f in enumerate(files, 1):
        raw_url = f"https://raw.githubusercontent.com/arammoostafaye/boali-radiology-workstation/main/{f}"
        print(f"[{idx}/{len(files)}] Downloading: {f} ...")
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with urllib.request.urlopen(raw_url, timeout=20) as f_resp:
            content = f_resp.read()
        with open(f, "wb") as out_f:
            out_f.write(content)

    print("-" * 60)
    print("[✓] ALL FILES SUCCESSFULLY DOWNLOADED AND UPDATED!")
    print("=" * 60)

except Exception as e:
    print(f"[!] Error: {e}")
