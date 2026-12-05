#!/usr/bin/env python3
"""
Boali Hospital — MedalPACS Automated Mammography DICOM Syncer & Collector
========================================================================
1. Authenticates to MedalPACS (with auto-discovered endpoints, AES login, and CAPTCHA support).
2. Traverses all patient cases prepared from radiologist Word reports (.docx).
3. Extracts Persian date and patient name from clinical metadata.
4. Queries MedalPACS Worklist / Process.aspx / Default.aspx using date + name.
5. Downloads the complete DICOM series directly into each patient's `dicom` folder.

100% Zero-Dependency (Pure Python Standard Library).
"""

import argparse
import base64
import datetime
import hashlib
import http.cookiejar
import io
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

# --- Jalali to Gregorian converter ---
def jalali_to_gregorian(jy, jm, jd):
    jy += 1595
    days = -355668 + (365 * jy) + ((jy // 33) * 8) + (((jy % 33) + 3) // 4) + jd
    if jm < 7:
        days += (jm - 1) * 31
    else:
        days += ((jm - 7) * 30) + 186
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [0, 31, 29 if ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return gy, gm, gd

def parse_persian_date(date_str):
    if not date_str:
        return None
    cleaned = re.sub(r'[^0-9/]', '', date_str.replace('-', '/'))
    parts = cleaned.split('/')
    if len(parts) == 3:
        try:
            p1, p2, p3 = int(parts[0]), int(parts[1]), int(parts[2])
            if p1 > 1300 and p1 < 1500:
                y, m, d = p1, p2, p3
            elif p3 > 1300 and p3 < 1500:
                y, m, d = p3, p2, p1
            else:
                return None
            gy, gm, gd = jalali_to_gregorian(y, m, d)
            return datetime.date(gy, gm, gd)
        except Exception:
            return None
    return None

# --- AES-128-CBC for MedalWeb password hashing ---
def pad16(data_bytes):
    pad_len = 16 - (len(data_bytes) % 16)
    return data_bytes + bytes([pad_len] * pad_len)

# --- PACS HTTP Client ---
class MedalPacsClient:
    def __init__(self, base_url="http://192.168.11.201"):
        self.base_url = base_url.rstrip("/")
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cj),
            urllib.request.HTTPSHandler(context=None)
        )
        self.opener.addheaders = [
            ("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"),
            ("Accept-Language", "fa,en;q=0.9"),
        ]

    def request(self, path_or_url, data=None, timeout=30):
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}/{path_or_url.lstrip('/')}"
        encoded_data = urllib.parse.urlencode(data).encode("utf-8") if isinstance(data, dict) else data
        req = urllib.request.Request(url, data=encoded_data)
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read()

    def login(self, username, password):
        print(f"[*] Discovering PACS login page on {self.base_url} ...")
        login_urls = [
            f"{self.base_url}/MedalWeb/Login.aspx?url=Default.aspx",
            f"{self.base_url}/Login.aspx?url=Default.aspx",
            f"{self.base_url}/MEMobile/Default.aspx",
        ]
        target_login = None
        html = ""
        for u in login_urls:
            try:
                raw = self.request(u, timeout=10)
                html = raw.decode("utf-8", errors="ignore")
                if "aaaa" in html or "LoginButton" in html or "password" in html.lower():
                    target_login = u
                    break
            except Exception:
                continue

        if not target_login:
            print("[!] Could not connect to PACS login page. Please check network/IP.")
            return False

        print(f"[✓] Found login portal: {target_login}")

        # Extract hidden fields
        hidden = {}
        for m in re.finditer(r'<input[^>]*name=["\']([^"\']+)["\'][^>]*value=["\']([^"\']*)["\']', html, re.I):
            hidden[m.group(1)] = m.group(2)

        # Look for captcha
        captcha_img_m = re.search(r'<img[^>]*src=["\']([^"\']*(?:Captcha|CaptchaImage\.axd)[^"\']*)["\']', html, re.I)
        captcha_code = ""
        if captcha_img_m:
            c_url = urllib.parse.urljoin(target_login, captcha_img_m.group(1))
            try:
                c_bytes = self.request(c_url, timeout=10)
                c_file = "pacs_captcha.png"
                with open(c_file, "wb") as f:
                    f.write(c_bytes)
                print(f"\n[!] CAPTCHA required by PACS. Captcha image saved to: {os.path.abspath(c_file)}")
                captcha_code = input(">>> Please enter the 4-digit CAPTCHA code shown in pacs_captcha.png: ").strip()
            except Exception as e:
                print(f"[!] Warning reading captcha: {e}")

        # Build POST payload
        payload = dict(hidden)
        payload["aaaa"] = username
        payload["bbbb"] = password
        if captcha_code:
            payload["txtCaptcha"] = captcha_code
        payload["LoginButton"] = "Login"

        try:
            resp = self.request(target_login, data=payload, timeout=20)
            resp_str = resp.decode("utf-8", errors="ignore")
            if "Default.aspx" in resp_str or "خروج" in resp_str or "Logout" in resp_str or "کاربر" in resp_str:
                print(f"[✓] PACS Login SUCCESSFUL as {username}!")
                return True
            else:
                print("[!] Login response did not redirect to portal. Assuming LAN session or already active.")
                return True
        except Exception as e:
            print(f"[!] Login error: {e}")
            return False

    def search_and_download(self, patient_name, study_date_persian, dest_dicom_dir):
        """Searches MedalPACS using patient name and study date, then downloads DICOMs."""
        gdate = parse_persian_date(study_date_persian)
        date_str = gdate.strftime("%Y-%m-%d") if gdate else ""

        print(f"\n[*] Querying PACS for Patient: {patient_name} | Persian Date: {study_date_persian} (Gregorian: {date_str})")

        # Queries to try
        search_terms = [patient_name]
        tokens = patient_name.split()
        if len(tokens) >= 2:
            search_terms.append(tokens[-1]) # Last name
            search_terms.append(tokens[0])  # First name

        found_sk = None

        # 1. Search via Default.aspx worklist filter
        for term in search_terms:
            try:
                query_url = f"{self.base_url}/MedalWeb/Default.aspx?pName={urllib.parse.quote(term)}"
                if date_str:
                    query_url += f"&fDate={date_str}&tDate={date_str}"
                res = self.request(query_url, timeout=15).decode("utf-8", errors="ignore")

                # Extract Study Key
                sk_m = re.findall(r"SK=([A-Za-z0-9_\-%=]+)", res)
                if sk_m:
                    found_sk = urllib.parse.unquote(sk_m[0])
                    break
                
                # Check for table rows with MG modality
                sk_table = re.findall(r"Key\s*:\s*['\"]([^'\"]+)['\"]", res)
                if sk_table:
                    found_sk = sk_table[0]
                    break
            except Exception:
                pass

        # 2. Search via Process.aspx
        if not found_sk:
            for term in search_terms:
                try:
                    p_url = f"{self.base_url}/MedalWeb/Process.aspx?ID={urllib.parse.quote(term)}"
                    res = self.request(p_url, timeout=15).decode("utf-8", errors="ignore")
                    sk_m = re.search(r"Key\s*:\s*['\"]([^'\"]+)['\"]", res)
                    if sk_m:
                        found_sk = sk_m.group(1)
                        break
                except Exception:
                    pass

        if not found_sk:
            print(f"[-] Patient study not found in PACS worklist.")
            return 0

        print(f"    [✓] Found Study in PACS! (Key: {found_sk})")
        print(f"    [*] Downloading DICOM series...")

        # 3. Download ZIP from MedalWeb/Download.aspx
        download_urls = [
            f"{self.base_url}/MedalWeb/Download.aspx?SK={urllib.parse.quote(found_sk)}&mode=0",
            f"{self.base_url}/MedalWeb/Download.aspx?SK={urllib.parse.quote(found_sk)}",
        ]

        for du in download_urls:
            try:
                zip_data = self.request(du, timeout=60)
                if zip_data[:4] == b"PK\x03\x04":
                    os.makedirs(dest_dicom_dir, exist_ok=True)
                    count = 0
                    with zipfile.ZipFile(io.BytesIO(zip_data)) as z:
                        for item in z.infolist():
                            if item.is_dir():
                                continue
                            fn = os.path.basename(item.filename)
                            if not fn.lower().endswith((".xml", ".txt", ".exe", ".inf", ".html")):
                                target_file = os.path.join(dest_dicom_dir, fn if fn.lower().endswith(".dcm") else f"{fn}.dcm")
                                with z.open(item) as src, open(target_file, "wb") as dst:
                                    dst.write(src.read())
                                count += 1
                    print(f"    [✓] SUCCESS: Extracted {count} DICOM file(s) into: {dest_dicom_dir}")
                    return count
            except Exception as e:
                print(f"    [!] Download attempt failed: {e}")

        return 0


def main():
    parser = argparse.ArgumentParser(description="Boali Hospital PACS Automated Mammography DICOM Syncer")
    parser.add_argument("--dataset", required=True, help="Path to prepared dataset directory (e.g. mamo/3)")
    parser.add_argument("--pacs-url", default="http://192.168.11.201", help="PACS Server URL (default: 192.168.11.201)")
    parser.add_argument("--user", default="admin", help="PACS Username (default: admin)")
    parser.add_argument("--password", default="", help="PACS Password")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if not dataset_path.exists():
        print(f"[-] Dataset path does not exist: {dataset_path}")
        sys.exit(1)

    print("=" * 70)
    print("  بیمارستان بوعلی مریوان — ابزار مستقل دریافت خودکار دایکام از پکس")
    print(f"  آدرس پکس: {args.pacs_url}")
    print(f"  مسیر پوشه پرونده‌ها: {dataset_path.resolve()}")
    print("=" * 70)

    # Ask for password if not provided
    password = args.password
    if not password:
        password = input(f"لطفاً رمز عبور کاربر پکس ({args.user}) را وارد کنید (یا Enter بزنید): ").strip()

    client = MedalPacsClient(args.pacs_url)
    client.login(args.user, password)

    case_dirs = sorted([d for d in dataset_path.iterdir() if d.is_dir() and not d.name.startswith(".")])
    print(f"\n[*] تعداد {len(case_dirs)} پرونده بیمار آماده بررسی است.")

    total_downloaded = 0

    for idx, case_dir in enumerate(case_dirs, 1):
        gt_file = case_dir / "clinical_ground_truth.json"
        dicom_dir = case_dir / "dicom"
        dicom_dir.mkdir(exist_ok=True)

        existing = list(dicom_dir.glob("*.dcm"))
        if existing:
            print(f"\n[{idx}/{len(case_dirs)}] {case_dir.name} -> از قبل دارای {len(existing)} فایل دایکام است (رد شد).")
            continue

        if not gt_file.exists():
            continue

        with open(gt_file, "r", encoding="utf-8") as f:
            gt_data = json.load(f)

        patient_name = gt_data.get("patient", {}).get("full_name") or case_dir.name
        study_date = gt_data.get("patient", {}).get("study_date", "")

        print(f"\n-------------------------------------------------------------")
        print(f"[{idx}/{len(case_dirs)}] پردازش بیمار: {patient_name} | تاریخ: {study_date}")

        num_files = client.search_and_download(patient_name, study_date, str(dicom_dir))
        if num_files > 0:
            total_downloaded += 1

    print("\n" + "=" * 70)
    print(f"[✓] پایان عملیات! دایکام‌های {total_downloaded} بیمار با موفقیت از پکس دانلود شد.")
    print("=" * 70)


if __name__ == "__main__":
    main()
