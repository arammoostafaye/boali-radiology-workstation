#!/usr/bin/env python3
"""
Boali MedalPACS Fast DICOM Downloader (Single Case / Quick Test)
Usage:
  python pacs_mammo_fast_fetch.py --sk "STUDY_KEY_OR_LINK" --out "مسیر_پوشه_dicom"
"""
import argparse, io, os, sys, urllib.request, urllib.parse, zipfile

def download_dicom_package(sk_or_url, out_dir, pacs_base="http://192.168.11.201"):
    sk = sk_or_url
    if "SK=" in sk_or_url:
        sk = sk_or_url.split("SK=")[1].split("&")[0]
    elif "query=" in sk_or_url:
        sk = sk_or_url.split("query=")[1].split("&")[0].replace("=N/A", "")
    sk = urllib.parse.unquote(sk)

    print(f"[*] Connecting to PACS ({pacs_base})...")
    print(f"[*] Target Study Key: {sk}")
    
    download_url = f"{pacs_base.rstrip('/')}/MedalWeb/Download.aspx?SK={urllib.parse.quote(sk)}&mode=0"
    print(f"[*] Downloading ZIP package...")
    
    req = urllib.request.Request(download_url, headers={"User-Agent": "Boali-Workstation"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()

    if data[:4] != b"PK\x03\x04":
        print(f"[!] Warning: Did not receive a valid ZIP file. Server returned {len(data)} bytes.")
        return 0

    os.makedirs(out_dir, exist_ok=True)
    count = 0
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            fn = os.path.basename(info.filename)
            if not fn.lower().endswith((".xml", ".txt", ".exe", ".inf")):
                target = os.path.join(out_dir, fn if fn.lower().endswith(".dcm") else f"{fn}.dcm")
                with z.open(info) as src, open(target, "wb") as dst:
                    dst.write(src.read())
                count += 1
                print(f"  [✓] Extracted: {fn}")

    print(f"\n[✓] Successfully saved {count} DICOM file(s) into: {out_dir}")
    return count

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sk", required=True, help="MedalPACS Study Link or SK token")
    parser.add_argument("--out", required=True, help="Destination folder (e.g. dicom folder of patient)")
    args = parser.parse_args()
    download_dicom_package(args.sk, args.out)
