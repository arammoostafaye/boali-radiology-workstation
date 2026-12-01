"""Boali AI 3D Segmentor & Enhancement module — v3.1.0 web port.

PORTED verbatim (math + thresholds identical) from the author's desktop
suite file `boali_ai_3d_segmentor.py` (boali-radiology-suite v3.1.0,
Aram Mostafaei, Boali Hospital Marivan imaging unit). It coordinates:

  1. compute_l3_body_composition — L3 skeletal-muscle / visceral &
     subcutaneous fat areas + Sarcopenia Index (SMI) with the clinical
     bilingual status verdict. Runs on any axial HU slice.
  2. enhance_mesh_with_meshlab — optional PyMeshLab Taubin
     (lambda=0.5, mu=-0.53, volume-conserving) smoothing + quadric
     decimation with boundary preservation. When PyMeshLab is absent the
     service honestly reports the built-in VTK Windowed-Sinc / Taubin
     path in ct3d_mesh as the fallback (identical purpose, no extra
     dependency on the offline Windows bundle).
  3. generate_slicer_python_script — the one-click 3D Slicer cinematic
     volume-rendering bridge script (kept for desktop parity; the web
     service exposes it as a downloadable string).

All thresholds and formulas below are the author's clinical constants —
do NOT tune them without clinical justification.
"""

from __future__ import annotations

import numpy as np


class BoaliAI3DSegmentor:
    """Unified medical AI 3D segmentation and surface-enhancement coordinator."""

    ORGAN_PRESETS = {
        "bone": {"name": "اسکلت و استخوان‌ها (Skeleton & Bones)", "hu_range": (150, 2000), "color": (0.85, 0.75, 0.65)},
        "body_comp": {"name": "ترکیب بدنی و عضلات L3 (Body Composition)", "hu_range": (-190, 150), "color": (0.8, 0.2, 0.2)},
        "kidneys": {"name": "سیستم ادراری و کلیه‌ها (Kidneys & Urinary)", "hu_range": (30, 280), "color": (0.3, 0.7, 0.9)},
        "lungs": {"name": "ریه‌ها و مجاری تنفسی (Lungs & Airways)", "hu_range": (-950, -400), "color": (0.4, 0.8, 0.4)},
        "vessels": {"name": "آئورت و عروق بزرگ (Angio / Contrast Vessels)", "hu_range": (120, 450), "color": (0.9, 0.1, 0.1)},
    }

    def __init__(self):
        self.has_pymeshlab = self._check_pymeshlab()

    # ------------------------------------------------------------------ deps
    @staticmethod
    def _check_pymeshlab() -> bool:
        try:
            import pymeshlab  # noqa: F401  (optional wheel, not in the offline bundle)
            return True
        except ImportError:
            return False

    # -------------------------------------------------- L3 body composition
    @staticmethod
    def compute_l3_body_composition(axial_slice_hu: np.ndarray, pixel_spacing_mm: float = 0.7) -> dict:
        """L3 body composition & sarcopenia indices (author's clinical math):

        - Skeletal Muscle Area (SMA, HU: -29 to +150)
        - Adipose tissue area (HU: -190 to -30)
        - Estimated Skeletal Muscle Index (SMI) for a 170 cm reference height
        """
        pixel_area_cm2 = (float(pixel_spacing_mm) / 10.0) ** 2

        muscle_mask = (axial_slice_hu >= -29) & (axial_slice_hu <= 150)
        muscle_area_cm2 = float(np.sum(muscle_mask) * pixel_area_cm2)

        fat_mask = (axial_slice_hu >= -190) & (axial_slice_hu <= -30)
        fat_area_cm2 = float(np.sum(fat_mask) * pixel_area_cm2)

        smi = muscle_area_cm2 / (1.70 ** 2)
        sarcopenia_risk = (
            "نرمال (Intact Muscle Mass)"
            if smi > 50.0
            else "خطر سارکوپنی و آتروفی عضلانی (Sarcopenia Alert)"
        )

        return {
            "muscle_area_cm2": round(muscle_area_cm2, 2),
            "fat_area_cm2": round(fat_area_cm2, 2),
            "smi_index": round(smi, 2),
            "sarcopenia_status": sarcopenia_risk,
        }

    # -------------------------------------------------- PyMeshLab Taubin
    def enhance_mesh_with_meshlab(self, stl_in_path: str, stl_out_path: str,
                                  taubin_steps: int = 12, decimate_faces: int = 120000) -> bool:
        """PyMeshLab Taubin smoothing (non-shrinking) + quadric decimation.

        Eliminates CT terracing / stair-step artifacts while preserving sharp
        anatomical edges. Falls back to the built-in VTK Windowed-Sinc +
        Taubin repair in engines/ct3d_mesh.py when PyMeshLab is missing."""
        if not self.has_pymeshlab:
            return False
        try:
            import pymeshlab
            ms = pymeshlab.MeshSet()
            ms.load_new_mesh(stl_in_path)

            # 1. clean non-manifold vertices & duplicate faces
            ms.meshing_remove_duplicate_faces()
            ms.meshing_remove_unreferenced_vertices()

            # 2. Taubin smoothing: lambda > 0 (shrink), mu < 0 (expand back)
            #    -> net volume conserved
            ms.apply_coord_taubin_smoothing(stepsmoothnum=taubin_steps, lambda_val=0.5, mu_val=-0.53)

            # 3. decimation with boundary preservation
            if decimate_faces and ms.current_mesh().face_number() > decimate_faces:
                ms.meshing_decimation_quadric_edge_collapse(
                    targetfacenum=decimate_faces, preserveboundary=True)

            ms.save_current_mesh(stl_out_path)
            return True
        except Exception:
            return False

    # -------------------------------------------------- 3D Slicer bridge
    @staticmethod
    def generate_slicer_python_script(dicom_dir: str, out_script_path: str, preset: str = "CT-Bone") -> str:
        """Automated 3D Slicer headless/interactive cinematic VR loader script."""
        script = f'''# 3D Slicer Automated Headless / Interactive Scene Loader
# Generated by Boali Radiology Suite (web port)
import slicer

dicom_dir = r"{dicom_dir}"
loadedNodes = slicer.util.loadVolume(dicom_dir)

# Enable Volume Rendering
volRenLogic = slicer.modules.volumerendering.logic()
displayNode = volRenLogic.CreateDefaultVolumeRenderingNodes(loadedNodes)
displayNode.SetVisibility(True)

# Apply Medical Preset
presetNode = volRenLogic.GetPresetsScene().GetFirstNodeByName("{preset}")
if presetNode:
    displayNode.GetVolumePropertyNode().Copy(presetNode)

# Reset 3D View
layoutManager = slicer.app.layoutManager()
threeDWidget = layoutManager.threeDWidget(0)
threeDView = threeDWidget.threeDView()
threeDView.resetCamera()
print("Boali Slicer 3D View Initialized!")
'''
        with open(out_script_path, "w", encoding="utf-8") as f:
            f.write(script)
        return out_script_path


_SEGMENTOR = BoaliAI3DSegmentor()


def body_composition_on_slice(axial_slice_hu: np.ndarray, pixel_spacing_mm: float) -> dict:
    """Service entry: L3 composition + bilingual framing for the web UI."""
    res = _SEGMENTOR.compute_l3_body_composition(axial_slice_hu, pixel_spacing_mm)
    res["smi_threshold"] = 50.0
    res["note_fa"] = (
        "شاخص توده عضلانی اسکلتی (SMI) بر اساس ارتفاع مرجع ۱۷۰ سانتی‌متر — "
        "مقادیر زیر ۵۰ سی‌ام‌مربع بر مترمربع به‌عنوان خطر سارکوپنی گزارش می‌شود."
    )
    res["note_en"] = (
        "Skeletal Muscle Index referenced to a 170 cm height; SMI < 50 cm2/m2 "
        "is flagged as sarcopenia risk (author's clinical threshold)."
    )
    return res


def pymeshlab_available() -> bool:
    return _SEGMENTOR.has_pymeshlab
