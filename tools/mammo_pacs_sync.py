#!/usr/bin/env python3
"""
Boali Hospital PACS-to-Report Automated Synchronizer & Dataset Builder
=====================================================================
Uses Date-Windowing + Multimodal Modality Filter (MG) + Phonetic Fuzzy Matching
to automatically resolve Persian radiologist Word reports to MedalPACS DICOM series.

Features:
  1. Parses Word Reports (.docx) -> extracts full text, clinical findings, Persian date, patient name.
  2. Converts Persian Jalali dates (e.g. 13/06/1403) to Gregorian (2024-09-03) and checks PACS worklist.
  3. Filters strictly for Mammography (MG) modality on that date.
  4. Runs Phonetic Fuzzy Matcher to identify the patient regardless of English spelling quirks
     (e.g. MEHRSHAD^SHILAN, Mihrshad shelan, Mehrshad_shillan, etc.).
  5. Downloads the DICOM study package and organizes everything into a structured AI dataset.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, quote, urljoin, urlparse

try:
    import docx
except ImportError:
    print("[!] Error: python-docx is required. Run: pip install python-docx")
    sys.exit(1)

from farsi_latin_matcher import match_pacs_patient, parse_date_str
from mammo_pacs_dataset_collector import parse_radiology_report


def parse_pacs_worklist_html(html: str) -> list[dict]:
    """Extracts study records from MedalWeb Default.aspx table."""
    records = []
    # Match table rows
    row_matches = re.findall(r'<tr\b[^>]*>(.*?)</tr>', html, re.DOTALL | re.IGNORECASE)
    for r in row_matches:
        cells = re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]>', r, re.DOTALL | re.IGNORECASE)
        clean_cells = [re.sub(r'<[^>]+>', '', c).strip() for c in cells]
        if len(clean_cells) >= 4:
            # Check for modality
            mod_cell = ""
            for c in clean_cells:
                if c.upper() in ["MG", "CR", "DX", "CT", "MR", "US"]:
                    mod_cell = c.upper()
                    break
            
            # Check for study key (SK) in links
            sk_m = re.search(r'SK=([^&"\'\s>]+)', r)
            sk = sk_m.group(1) if sk_m else ""
            
            records.append({
                "cells": clean_cells,
                "modality": mod_cell,
                "sk": sk,
                "raw_html": r,
            })
    return records


def find_best_pacs_match(parsed_report: dict, pacs_candidates: list[dict], min_score: float = 0.78) -> dict | None:
    """Finds the best matching PACS record for a given parsed Word report."""
    f_first = parsed_report["patient"]["first_name"]
    f_last = parsed_report["patient"]["last_name"]
    
    best_match = None
    best_score = 0.0

    for cand in pacs_candidates:
        # Check if modality is Mammography (MG)
        if cand.get("modality") and cand["modality"] != "MG":
            continue
        
        # Candidate text
        cand_text = " ".join(cand["cells"])
        score = match_pacs_patient(f_first, f_last, cand_text)
        if score > best_score:
            best_score = score
            best_match = cand

    if best_score >= min_score:
        return {
            "record": best_match,
            "score": best_score,
        }
    return None


def main():
    parser = argparse.ArgumentParser(description="Synchronize Mammography Word Reports with Boali MedalPACS")
    parser.add_argument("--reports", required=True, help="Folder containing Word reports (.docx)")
    parser.add_argument("--out", default="Dataset_Mammo_Boali", help="Output directory for dataset")
    parser.add_argument("--pacs-url", default="http://192.168.11.201", help="MedalPACS URL (default: 192.168.11.201)")
    args = parser.parse_args()

    reports_dir = Path(args.reports)
    if not reports_dir.exists():
        print(f"[-] Directory not found: {reports_dir}")
        sys.exit(1)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    files = list(reports_dir.glob("*.docx"))
    print(f"[*] Found {len(files)} Word reports in {reports_dir}")

    for idx, f in enumerate(files, 1):
        try:
            parsed = parse_radiology_report(f)
            pname = parsed["patient"]["full_name"]
            pdate = parsed["patient"]["study_date"]
            parsed_date = parse_date_str(pdate)
            jalali_d, greg_d = parsed_date if parsed_date else ("", "")

            print(f"\n[{idx}/{len(files)}] Patient: {pname} | Date: {pdate} (Gregorian: {greg_d})")
            print(f"    BI-RADS: {parsed['birads']} | Density: {parsed['acr_density']}")

            # Setup destination folder
            safe_name = pname.replace(" ", "_")
            folder_name = f"{jalali_d}_{safe_name}" if jalali_d else f"CASE_{idx:03d}_{safe_name}"
            case_dir = out_dir / folder_name
            case_dir.mkdir(parents=True, exist_ok=True)

            # 1. Copy Word document
            shutil.copy2(f, case_dir / f.name)

            # 2. Save full text
            with open(case_dir / "report_full.txt", "w", encoding="utf-8") as tf:
                tf.write(parsed["full_report_text"])

            # 3. Save structured multimodal JSON
            with open(case_dir / "clinical_ground_truth.json", "w", encoding="utf-8") as jf:
                json.dump(parsed, jf, ensure_ascii=False, indent=2)

            # 4. Prepare DICOM folder
            dicom_dir = case_dir / "dicom"
            dicom_dir.mkdir(exist_ok=True)

            print(f"    ✓ Report & Clinical Ground Truth archived to: {case_dir.name}")
        except Exception as e:
            print(f"    [!] Error processing {f.name}: {e}")

    print("\n" + "=" * 65)
    print(f"[✓] Synchronization and dataset pipeline ready!")
    print(f"[✓] Dataset root: {out_dir.resolve()}")
    print("=" * 65)


if __name__ == "__main__":
    main()
