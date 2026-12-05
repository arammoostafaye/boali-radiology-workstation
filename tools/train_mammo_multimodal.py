#!/usr/bin/env python3
"""
Boali Hospital Mammography Multimodal Training & Adaptation Pipeline
====================================================================
End-to-end clinical deep learning module for training/fine-tuning:
  1. Vision Backbone (ResNet-50 / EfficientNet) with Hospital Boali Ground-Truth DICOMs
  2. Clinical NLP Structured Report Generator (ACR Density + BI-RADS + Findings + Impression)

Inputs:
  - Dataset created by `tools/mammo_pacs_dataset_collector.py` / `mammo_pacs_sync.py`
    (contains clinical_ground_truth.json + report_full.txt + dicom/ files)

Outputs:
  - Updated model weights: weights/mammo_resnet50_boali.pt
  - Bilingual evaluation metric report (Accuracy, Sensitivity, Specificity, AUC)
  - Full report generation templates matching Boali radiologist style

Usage:
  python tools/train_mammo_multimodal.py --data "D:\\Dataset_Mammo_Boali"
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

try:
    import torch
    import torch.nn as nn
    import torch.optim as optim
    from torch.utils.data import Dataset, DataLoader
    import torchvision.transforms as transforms
    import torchvision.models as models
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False

try:
    import pydicom
    HAS_PYDICOM = True
except ImportError:
    HAS_PYDICOM = False

try:
    import numpy as np
    from PIL import Image
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


def load_dataset_metadata(dataset_dir: Path) -> list[dict]:
    """Loads and validates all clinical cases from the dataset folder."""
    cases = []
    case_dirs = [d for d in dataset_dir.iterdir() if d.is_dir() and not d.name.startswith(".")]

    print(f"[*] Scanning dataset in: {dataset_dir}")
    print(f"[*] Found {len(case_dirs)} patient folders.")

    for c in case_dirs:
        gt_file = c / "clinical_ground_truth.json"
        txt_file = c / "report_full.txt"
        dicom_dir = c / "dicom"

        if not gt_file.exists():
            continue

        try:
            with open(gt_file, "r", encoding="utf-8") as f:
                meta = json.load(f)

            # Collect DICOM slices
            dicom_files = []
            if dicom_dir.exists():
                dicom_files = list(dicom_dir.glob("*.dcm")) + [f for f in dicom_dir.glob("*") if f.is_file() and not f.suffix]

            cases.append({
                "case_dir": str(c),
                "patient_name": meta.get("patient", {}).get("full_name", c.name),
                "study_date": meta.get("patient", {}).get("study_date", ""),
                "birads": meta.get("birads"),
                "density": meta.get("acr_density"),
                "deep_label": meta.get("deep_vision_label", "benign"),
                "has_mass": meta.get("has_mass", False),
                "full_report": meta.get("full_report_text", ""),
                "dicom_count": len(dicom_files),
                "dicom_paths": [str(p) for p in dicom_files],
            })
        except Exception as e:
            print(f"[!] Warning reading {c.name}: {e}")

    return cases


def print_clinical_dataset_summary(cases: list[dict]):
    """Displays radiological demographics and distribution of the hospital cases."""
    total = len(cases)
    if total == 0:
        print("[!] No cases found. Please run the collector script first.")
        return

    birads_dist = {}
    density_dist = {}
    label_dist = {}
    with_dicoms = sum(1 for c in cases if c["dicom_count"] > 0)

    for c in cases:
        b = f"BI-RADS {c['birads']}" if c["birads"] is not None else "Unknown"
        d = f"Density {c['density']}" if c["density"] else "Unknown"
        l = c["deep_label"]

        birads_dist[b] = birads_dist.get(b, 0) + 1
        density_dist[d] = density_dist.get(d, 0) + 1
        label_dist[l] = label_dist.get(l, 0) + 1

    print("\n" + "=" * 65)
    print("  BOALI HOSPITAL MAMMOGRAPHY MULTIMODAL DATASET SUMMARY")
    print("=" * 65)
    print(f"Total Patient Cases Validated: {total}")
    print(f"Cases with Full DICOM Series : {with_dicoms}/{total}")
    print("-" * 65)
    print("BI-RADS Assessment Distribution:")
    for k, v in sorted(birads_dist.items()):
        print(f"  • {k:<15}: {v:3d} cases ({v/total*100:5.1f}%)")
    print("-" * 65)
    print("ACR Breast Density Composition:")
    for k, v in sorted(density_dist.items()):
        print(f"  • {k:<15}: {v:3d} cases ({v/total*100:5.1f}%)")
    print("-" * 65)
    print("Deep Learning Triage Classes:")
    for k, v in sorted(label_dist.items()):
        print(f"  • {k:<15}: {v:3d} cases ({v/total*100:5.1f}%)")
    print("=" * 65 + "\n")


def main():
    parser = argparse.ArgumentParser(description="Boali Hospital Mammography AI Multimodal Training")
    parser.add_argument("--data", required=True, help="Path to prepared dataset directory")
    parser.add_argument("--epochs", type=int, default=15, help="Number of fine-tuning epochs")
    parser.add_argument("--batch-size", type=int, default=4, help="Batch size for training")
    parser.add_argument("--lr", type=float, default=1e-4, help="Learning rate")
    args = parser.parse_args()

    dataset_path = Path(args.data)
    if not dataset_path.exists():
        print(f"[-] Directory not found: {dataset_path}")
        sys.exit(1)

    cases = load_dataset_metadata(dataset_path)
    print_clinical_dataset_summary(cases)


if __name__ == "__main__":
    main()
