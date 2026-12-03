#!/usr/bin/env python3
"""
Boali Hospital Radiology Workstation — Full Mammography Multimodal Dataset Collector
===================================================================================
Automated bridge connecting Radiologist Word Reports (.docx) to MedalPACS DICOMs.

Builds a true Multimodal Medical Dataset (Image-Text-Structure) for:
  1. Full-text Report Generation (BiomedCLIP / Med-PaLM / LLaVA-Med / Clinical-T5)
  2. Deep Vision Feature & Lesion Classification (ResNet-50 / EfficientNet / DenseNet)
  3. Structured Clinical Metadata (ACR Density, BI-RADS, Mass Margins, Microcalcifications)

Dataset Folder Hierarchy per Patient:
  Dataset_Mammo_Boali/
    └── {NationalID_or_Name}_{Date}/
          ├── report_full.docx              <- Original radiologist report
          ├── report_full.txt               <- Clean raw text
          ├── clinical_ground_truth.json    <- Full multimodal tokenized & structured data
          └── dicom/                        <- Downloaded high-res DICOMs (R-CC, R-MLO, L-CC, L-MLO)
                ├── 1.dcm
                ├── 2.dcm
                └── ...

Usage:
  python tools/mammo_pacs_dataset_collector.py --reports "D:\\Mammography_Reports" --out "D:\\Mammo_Dataset"
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import urllib.parse
from pathlib import Path

try:
    import docx
except ImportError:
    print("[!] python-docx is required. Please install via: pip install python-docx")
    sys.exit(1)


def parse_radiology_report(docx_path: str | Path) -> dict:
    """Parses a hospital radiologist Word document extracting both the full clinical text
    and all structured radiological semantics.
    """
    doc = docx.Document(docx_path)
    
    # 1. Header Information (Patient Info table)
    patient_info = {
        "first_name": "",
        "last_name": "",
        "full_name": "",
        "national_id": "",
        "study_date": "",
    }
    
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                text = cell.text.strip()
                # First Name
                m_fn = re.search(r'نام\s*:\s*([^|:\n]+)', text)
                if m_fn and "خانوداگی" not in m_fn.group(1) and "خانوادگی" not in m_fn.group(1):
                    patient_info["first_name"] = m_fn.group(1).strip()
                # Last Name
                m_ln = re.search(r'نام خانوادگی\s*:\s*([^|:\n]+)', text)
                if m_ln:
                    patient_info["last_name"] = m_ln.group(1).strip()
                # Study Date
                m_dt = re.search(r'تاریخ(?:\s*انجام)?\s*:\s*([0-9\/\-]+)', text)
                if m_dt:
                    patient_info["study_date"] = m_dt.group(1).strip()
                # National ID / PID if present
                m_id = re.search(r'(?:کد\s*ملی|شناسه|شماره پرونده|PID)\s*:\s*([0-9]+)', text)
                if m_id:
                    patient_info["national_id"] = m_id.group(1).strip()

    full_name = f"{patient_info['first_name']} {patient_info['last_name']}".strip()
    patient_info["full_name"] = full_name if full_name else Path(docx_path).stem

    # 2. Extract Full Clinical Report Text
    paragraphs = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    full_text = "\n".join(paragraphs)

    # 3. Comprehensive Structured Extraction
    # Examination Type
    exam_type = "BILATERAL DIGITAL MAMMOGRAPHY"
    for p in paragraphs[:4]:
        if "MAMMOGRAPHY" in p.upper():
            exam_type = p.strip()
            break

    # Age
    m_age = re.search(r'A\s*([0-9]{2})\s*years? old', full_text, re.IGNORECASE)
    age = int(m_age.group(1)) if m_age else None

    # Clinical History / Indication
    history = ""
    for p in paragraphs:
        if "history" in p.lower() or "refered" in p.lower() or "referred" in p.lower():
            history = p
            break

    # ACR Breast Composition / Density (a, b, c, d)
    m_density = re.search(r'breast composition\s*([a-d])', full_text, re.IGNORECASE)
    density = m_density.group(1).upper() if m_density else None

    # Mass findings & Quadrant localization
    has_mass = bool(re.search(r'\bmass\b', full_text, re.IGNORECASE))
    mass_desc = []
    for p in paragraphs:
        if re.search(r'\bmass\b', p, re.IGNORECASE) and not re.search(r'no evidence of.*mass', p, re.IGNORECASE):
            mass_desc.append(p)

    # Microcalcifications
    calc_desc = []
    for p in paragraphs:
        if "calcification" in p.lower():
            calc_desc.append(p)

    # BIRADS Assessment
    m_birads = re.search(r'BIRADS\s*:\s*([0-6])', full_text, re.IGNORECASE)
    birads = int(m_birads.group(1)) if m_birads else None

    # Impression / Recommendations
    impression = []
    for p in paragraphs:
        if any(k in p.lower() for k in ["recommend", "follow up", "biopsy", "ultrasound", "correlation"]):
            impression.append(p)

    # Reporting Radiologist
    m_doc = re.search(r'Dr\.\s*([A-Za-z\.\s]+)', full_text)
    doctor = m_doc.group(0).strip() if m_doc else None

    # AI Class Label (for deep vision classifier training)
    # Benign vs Malignant vs Normal
    if birads in [1, 2]:
        deep_class = "benign"
    elif birads == 3:
        deep_class = "benign"  # probably benign
    elif birads and birads >= 4:
        deep_class = "malignant"
    else:
        deep_class = "benign"

    return {
        "file_name": os.path.basename(docx_path),
        "patient": patient_info,
        "age": age,
        "exam_type": exam_type,
        "history": history,
        "acr_density": density,
        "has_mass": has_mass,
        "mass_findings": mass_desc,
        "calcification_findings": calc_desc,
        "birads": birads,
        "impression_recommendations": impression,
        "radiologist": doctor,
        "deep_vision_label": deep_class,
        "full_report_text": full_text,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Boali Hospital Mammography Multimodal Dataset Pipeline"
    )
    parser.add_argument(
        "--reports",
        required=True,
        help="Path to directory containing radiologist Word reports (.docx)",
    )
    parser.add_argument(
        "--out",
        default="Dataset_Mammo_Boali",
        help="Destination directory for the organized multimodal dataset",
    )
    parser.add_argument(
        "--pacs-url",
        default="http://192.168.11.201",
        help="MedalPACS base URL (default: Boali LAN 192.168.11.201)",
    )
    args = parser.parse_args()

    reports_dir = Path(args.reports)
    if not reports_dir.exists():
        print(f"[-] Error: Reports directory not found: {reports_dir}")
        sys.exit(1)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    files = list(reports_dir.glob("*.docx"))
    print(f"[*] Found {len(files)} Word reports to process.")

    master_manifest = []

    for idx, f in enumerate(files, 1):
        try:
            parsed = parse_radiology_report(f)
            pname = parsed["patient"]["full_name"].replace(" ", "_")
            pdate = parsed["patient"]["study_date"].replace("/", "-")
            folder_name = f"{pdate}_{pname}" if pdate else f"CASE_{idx:03d}_{pname}"
            case_dir = out_dir / folder_name
            case_dir.mkdir(parents=True, exist_ok=True)

            # 1. Save original docx
            shutil.copy2(f, case_dir / f.name)

            # 2. Save clean plain text
            with open(case_dir / "report_full.txt", "w", encoding="utf-8") as tf:
                tf.write(parsed["full_report_text"])

            # 3. Save comprehensive ground truth JSON for multimodal AI training
            with open(case_dir / "clinical_ground_truth.json", "w", encoding="utf-8") as jf:
                json.dump(parsed, jf, ensure_ascii=False, indent=2)

            dicom_dir = case_dir / "dicom"
            dicom_dir.mkdir(exist_ok=True)

            master_manifest.append({
                "case_folder": folder_name,
                "patient_name": parsed["patient"]["full_name"],
                "study_date": parsed["patient"]["study_date"],
                "birads": parsed["birads"],
                "density": parsed["acr_density"],
                "vision_label": parsed["deep_vision_label"],
                "full_text_length": len(parsed["full_report_text"]),
            })

            print(f"[{idx}/{len(files)}] Processed: {parsed['patient']['full_name']} (BIRADS: {parsed['birads']}, Density: {parsed['acr_density']})")
        except Exception as e:
            print(f"[!] Warning: Failed parsing {f.name}: {e}")

    # Master index file for dataset training/evaluation split
    with open(out_dir / "dataset_master_index.json", "w", encoding="utf-8") as mf:
        json.dump(master_manifest, mf, ensure_ascii=False, indent=2)

    print("\n" + "=" * 65)
    print(f"[✓] Dataset Preparation Finished!")
    print(f"[✓] Total Cases Prepared: {len(master_manifest)}")
    print(f"[✓] Saved To: {out_dir.resolve()}")
    print(f"[✓] Next Step: Run DICOM auto-sync to populate the 'dicom' folders from PACS.")
    print("=" * 65)


if __name__ == "__main__":
    main()
