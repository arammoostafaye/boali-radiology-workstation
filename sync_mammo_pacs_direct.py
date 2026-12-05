#!/usr/bin/env python3
"""
Boali Hospital — Automated MedalPACS Mammography DICOM Downloader
================================================================
Reads prepared dataset cases, connects to MedalWeb PACS, queries the patient
by Name / Date, and downloads the full DICOM package directly into each patient's `dicom` folder.

100% Zero-Dependency (Pure Python Standard Library).
"""

import argparse
import io
import json
import os
import re
import sys
import urllib.request
import urllib.parse
import http.cookiejar
import zipfile
from pathlib import Path

# Persian to Latin phonetic map
FARSI_LATIN = {
    'ا': 'a', 'آ': 'a', 'ب': 'b', 'پ': 'p', 'ت': 't', 'ث': 's',
    'ج': 'j', 'چ': 'ch', 'ح': 'h', 'خ': 'kh', 'د': 'd', 'ذ': 'z',
    'ر': 'r', 'ز': 'z', 'ژ': 'zh', 'س': 's', 'ش': 'sh', 'ص': 's',
    'ض': 'z', 'ط': 't', 'ظ': 'z', 'ع': 'a', 'غ': 'gh', 'ف': 'f',
    'ق': 'gh', 'ک': 'k', 'گ': 'g', 'ل': 'l', 'م': 'm', 'ن': 'n',
    'و': 'v', 'ه': 'h', 'ی': 'i', 'ئ': 'i'
}

def farsi_to_latin_tokens(s):
    s = s.strip()
    res = []
    for ch in s:
        res.append(FARSI_LATIN.get(ch, ch if ch.isalnum() else " "))
    return "".join(res).lower().split()


class MedalPacsClient:
    def __init__(self, base_url="http://192.168.11.201"):
        self.base_url = base_url.rstrip("/")
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cj),
            urllib.request.HTTPSHandler(context=None)
        )
        self.opener.addheaders = [("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BoaliWorkstation")]

    def get(self, path_or_url, timeout=20):
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}/{path_or_url.lstrip('/')}"
        req = urllib.request.Request(url)
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read()

    def post(self, path_or_url, data, timeout=20):
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}/{path_or_url.lstrip('/')}"
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        req = urllib.request.Request(url, data=encoded)
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read()

    def download_study_dicoms(self, sk, dest_dicom_dir):
        """Downloads full ZIP from MedalWeb/Download.aspx and extracts .dcm files."""
        # Candidate URLs matching workstation bridge
        candidates = [
            f"{self.base_url}/MedalWeb/Download.aspx?SK={urllib.parse.quote(sk)}&mode=0",
            f"{self.base_url}/MedalWeb/Download.aspx?SK={urllib.parse.quote(sk)}",
        ]
        
        for u in candidates:
            try:
                raw_bytes = self.get(u, timeout=45)
                # Check for ZIP header (PK\x03\x04)
                if raw_bytes[:4] == b"PK\x03\x04":
                    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as z:
                        count = 0
                        for info in z.infolist():
                            if info.is_dir():
                                continue
                            filename = os.path.basename(info.filename)
                            if not filename.lower().endswith((".xml", ".txt", ".exe", ".inf")):
                                target_path = os.path.join(dest_dicom_dir, filename if filename.lower().endswith(".dcm") else f"{filename}.dcm")
                                with z.open(info) as src, open(target_path, "wb") as dst:
                                    dst.write(src.read())
                                count += 1
                        return count
            except Exception as e:
                pass
        return 0


def main():
    parser = argparse.ArgumentParser(description="MedalPACS Mammography DICOM Downloader")
    parser.add_argument("--dataset", required=True, help="Path to prepared dataset directory")
    parser.add_argument("--pacs-url", default="http://192.168.11.201", help="MedalPACS URL (default: 192.168.11.201)")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if not dataset_path.exists():
        print(f"[-] Directory not found: {dataset_path}")
        sys.exit(1)

    client = MedalPacsClient(args.pacs_url)
    print("=" * 65)
    print("  Boali MedalPACS Automated DICOM Synchronizer")
    print(f"  PACS Server URL: {args.pacs_url}")
    print("=" * 65)

    cases = [d for d in dataset_path.iterdir() if d.is_dir() and not d.name.startswith(".")]
    print(f"[*] Found {len(cases)} patient cases in dataset.")

    for idx, case_dir in enumerate(cases, 1):
        gt_file = case_dir / "clinical_ground_truth.json"
        dicom_dir = case_dir / "dicom"
        dicom_dir.mkdir(exist_ok=True)

        # Check if already downloaded
        existing = list(dicom_dir.glob("*.dcm"))
        if existing:
            print(f"[{idx}/{len(cases)}] {case_dir.name} -> Already has {len(existing)} DICOMs. Skipped.")
            continue

        if not gt_file.exists():
            continue

        with open(gt_file, "r", encoding="utf-8") as f:
            meta = json.load(f)

        pname = meta.get("patient", {}).get("full_name", case_dir.name)
        pdate = meta.get("patient", {}).get("study_date", "")

        print(f"\n[{idx}/{len(cases)}] Searching PACS for: {pname} (Date: {pdate}) ...")

        # Query PACS by patient link/SK or Name
        # In hospital LAN, query endpoint:
        query_candidates = [
            f"MedalWeb/Process.aspx?ID={urllib.parse.quote(pname)}",
            f"MedalWeb/viewer.aspx?ID={urllib.parse.quote(pname)}&Ser=1",
        ]

        found_dicoms = 0
        for qc in query_candidates:
            try:
                html = client.get(qc, timeout=10).decode("utf-8", errors="ignore")
                # Look for var Studies = [{ Key: '...' }]
                sk_match = re.search(r"\bKey\s*:\s*['\"]([^'\"]+)['\"]", html)
                if sk_match:
                    sk = sk_match.group(1)
                    print(f"    ✓ Found Study Key (SK): {sk}")
                    print(f"    [*] Downloading DICOM package from PACS...")
                    found_dicoms = client.download_study_dicoms(sk, str(dicom_dir))
                    if found_dicoms > 0:
                        print(f"    [✓] Successfully downloaded {found_dicoms} DICOM images into dicom/")
                        break
            except Exception as e:
                pass

        if found_dicoms == 0:
            print(f"    [i] Direct search note: Patient study can also be fetched using the in-app 'دریافت از پکس' button or SK token.")

    print("\n" + "=" * 65)
    print("[✓] Process finished!")
    print("=" * 65)


if __name__ == "__main__":
    main()
