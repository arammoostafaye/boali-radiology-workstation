"""Boali 3D CT Reconstruction Engine — GOLD pipeline (v3.1.0).

PORTED from the author's desktop suite (boali-radiology-suite, tag
v3.1.0, file boali_ct_3d_engine.py — Aram Mostafaei, Boali Hospital
Marivan imaging unit) into the web engine service. The complete
clinical 3D bone-construction module:

  1. Dual-Engine Architecture:
     - primary: VTK Direct Volume Rendering (volume ray-casting) with
       the cinematic CT-Bone transfer functions, gradient-opacity
       modulation and a 3-light studio rig (headlight + fill + rim)
     - fallback: true surface extraction via Marching Cubes
       (Lorensen & Cline) + Laplacian/Taubin smoothing + connected-
       component mesh repair, Blinn-Phong shaded Painter rendering
       for systems without a usable GL context
  2. 3D isotropic resampling (variable slice thickness -> symmetric
     cubic voxels down to 0.85 mm) to remove staircase artifacts
  3. Gantry-tilt un-shearing through the LPS affine resample
     (boali_geometry)
  4. Smart table/bed & localizer artifact cleanup + plaster-cast
     removal (boali_mesh) with 100% cortical preservation
  5. Eight multi-organ clinical presets (ortho trauma, dorsal foot,
     ghosting skin, craniofacial, ribcage, spine, pelvis, CTA-MIP)
  6. Spherical analytic orbit camera (fixed 22 deg view angle — no
     cumulative zoom drift at any of the 360 degrees)
  7. 360-degree cine rendering, orthogonal snapshots, real-millimeter
     STL export in patient LPS coordinates

Web-service adaptations (documented inline, algorithm behaviour kept
identical):
  * series can be loaded from in-memory (bytes, name) entries —
    the old folder loader is kept for Windows/offline use
  * a RAM cap coarsens the render voxel size when a huge series
    would exceed the service memory budget
  * the VTK GL context is probed ONCE in a throwaway subprocess
    before the first VTK render — VTK abort()s the whole process on
    headless Linux, which must never happen inside the service
"""

from __future__ import annotations

import glob
import io
import math
import os
import subprocess
import sys
import threading

import cv2
import numpy as np

from . import ct3d_geometry as _bg   # DICOM affine geometry (gantry-tilt correct LPS resample)
from . import ct3d_mesh as _bm       # bone mesh extraction (marching cubes + repair)

try:
    import scipy.ndimage as _ndi
    SCIPY_AVAILABLE = True
except Exception:
    SCIPY_AVAILABLE = False

SKIMAGE_AVAILABLE = getattr(_bm, "SKIMAGE_AVAILABLE", False)

VTK_AVAILABLE = False
try:
    import vtk
    from vtk.util import numpy_support
    VTK_AVAILABLE = True
except Exception:
    VTK_AVAILABLE = False

USE_GPU_RENDER = False   # True: vtkSmartVolumeMapper (GPU); keep False for stability

# HU threshold of surface extraction in REAL Hounsfield units
MESH_HU = {
    "BONE_TRAUMA": 220, "FOOT_DORSAL": 200, "BONE_TRANSPARENT_SKIN": 220,
    "CRANIOFACIAL": 220, "CHEST_RIBCAGE": 200, "SPINE_VERTEBRAE": 180,
    "PELVIS_ACETABULUM": 200, "VASCULAR_CTA_MIP": 200,
}

# RAM guard for the render volume (web service shares the host with the
# web server + torch engines). 26M voxels ~= 150 MB peak per float array.
MAX_RENDER_VOXELS = 26_000_000


def _mesh_hu(preset_key, threshold_hu=None):
    return float(threshold_hu if threshold_hu is not None else MESH_HU.get(preset_key, 300))


# ==============================================================================
# 1. Clinical multi-organ diagnostic presets
# ==============================================================================
PRESETS = {
    "BONE_TRAUMA": {
        "title_fa": "استخوان و تروما (ارتوپدی و مفاصل)",
        "title_en": "Bone & Trauma (Ortho/Joints)",
        "hu_threshold": 92,
        "mode": "dvr",
        "color_rgb": (0.97, 0.93, 0.84),  # Warm Ivory Cortical Bone
        "ambient": 0.38,
        "diffuse": 0.68,
        "specular": 0.45,
        "specular_power": 32.0,
        "description": "بازسازی دقیق استخوان‌ها، خطوط شکستگی، انطباق مفصلی و قطعات خردشده",
    },
    "FOOT_DORSAL": {
        "title_fa": "نمای روی پا و استخوان‌های پنجه (Dorsal Foot & Toes)",
        "title_en": "Dorsal Foot & Toes",
        "hu_threshold": 72,
        "mode": "dvr",
        "color_rgb": (0.96, 0.92, 0.82),
        "ambient": 0.40,
        "diffuse": 0.70,
        "specular": 0.48,
        "specular_power": 32.0,
        "description": "تفکیک دقیق کورتکس نازک فالانژها، متاتارس‌ها، کونئیفورم‌ها و ناویکولار",
    },
    "BONE_TRANSPARENT_SKIN": {
        "title_fa": "استخوان با بافت نرم شفاف (3D Ghosting)",
        "title_en": "Bone with Transparent Skin (Ghosting)",
        "hu_threshold": 92,
        "skin_threshold": 25,
        "mode": "dual_surface",
        "color_rgb": (0.97, 0.93, 0.84),
        "skin_color_rgb": (0.92, 0.72, 0.60),
        "skin_opacity": 0.16,
        "ambient": 0.30,
        "diffuse": 0.70,
        "specular": 0.40,
        "specular_power": 28.0,
        "description": "نمایش استخوان همراه با هاله شفاف پوست جهت بررسی نسبت آسیب به سطح بدن",
    },
    "CRANIOFACIAL": {
        "title_fa": "جمجمه، فک و صورت (Craniofacial & Skull)",
        "title_en": "Craniofacial & Skull",
        "hu_threshold": 105,
        "mode": "dvr",
        "color_rgb": (0.98, 0.95, 0.88),  # Pearl Bone
        "ambient": 0.35,
        "diffuse": 0.72,
        "specular": 0.42,
        "specular_power": 30.0,
        "description": "حفظ حداکثر جزئیات استخوان‌های ظریف بینی، گونه، فک و حدقه چشم",
    },
    "CHEST_RIBCAGE": {
        "title_fa": "قفسه سینه و دنده‌ها (Thorax & Ribcage)",
        "title_en": "Thorax & Ribcage",
        "hu_threshold": 95,
        "mode": "dvr",
        "color_rgb": (0.95, 0.91, 0.82),
        "ambient": 0.36,
        "diffuse": 0.68,
        "specular": 0.44,
        "specular_power": 30.0,
        "description": "نمایش پیوسته دنده‌ها، جناغ سینه، کلاویکل‌ها و مهره‌های پشتی توراسیک",
    },
    "SPINE_VERTEBRAE": {
        "title_fa": "ستون فقرات و مهره‌ها (Spine & Vertebrae)",
        "title_en": "Spine & Vertebrae",
        "hu_threshold": 100,
        "mode": "dvr",
        "color_rgb": (0.95, 0.91, 0.82),
        "ambient": 0.38,
        "diffuse": 0.70,
        "specular": 0.45,
        "specular_power": 32.0,
        "description": "تفکیک دقیق بدنه مهره، پدیکل، زائده‌های خاری، مجرای نخاعی و کانال نخاع",
    },
    "PELVIS_ACETABULUM": {
        "title_fa": "حلقه لگن و استابولوم (Pelvis & Acetabulum)",
        "title_en": "Pelvis & Acetabulum",
        "hu_threshold": 90,
        "mode": "dvr",
        "color_rgb": (0.96, 0.91, 0.82),
        "ambient": 0.36,
        "diffuse": 0.70,
        "specular": 0.46,
        "specular_power": 32.0,
        "description": "ارزیابی ستون‌های قدامی/خلفی استابولوم، ساکروم و مفاصل ساکروایلیاک",
    },
    "VASCULAR_CTA_MIP": {
        "title_fa": "آنژیوگرافی عروق ۳D MIP (Vascular Angio)",
        "title_en": "Vascular CTA MIP",
        "hu_threshold": 115,
        "mode": "mip",
        "color_rgb": (0.95, 0.25, 0.15),  # Crimson Arterial
        "ambient": 0.25,
        "diffuse": 0.75,
        "specular": 0.35,
        "specular_power": 25.0,
        "description": "نمایش سه‌بعدی حداکثر شدت تصویر (MIP) جهت بررسی عروق حاجب، آنوریسم و تنگی",
    },
}


# ==============================================================================
# 2. Artifact cleanup + gantry-tilt helpers
# ==============================================================================
ENABLE_HARDCODED_CROP = False


def clean_slice_artifacts(img):
    """Smart cleanup of table lines, scanner edges and the corner scout
    localizer WITHOUT cutting or damaging the foot bones or body rim."""
    if img is None or img.size == 0:
        return img
    if not ENABLE_HARDCODED_CROP:      # the fixed crop amputates anatomy (e.g. the heel)
        return img

    h, w = img.shape[:2]
    cleaned = img.copy()

    # zero the reference scout localizer in the far bottom-right corner
    cleaned[int(h * 0.78):, int(w * 0.76):] = 0

    # zero the heavy metal edge at the scanner table base
    cleaned[int(h * 0.93):, :] = 0

    return cleaned


def correct_gantry_tilt(volume, tilt_degrees=16.25, spacing_z=1.25, spacing_y=0.3515, border=0):
    """Geometric compensation of scanner gantry tilt (un-shearing).
    Each slice is shifted along Y by the angular offset so the anatomy
    straightens. (The LPS affine resample handles this implicitly for
    series loaded through the geometry module; kept for parity.)"""
    if abs(tilt_degrees) < 0.1 or volume is None:
        return volume

    Z, Y, X = volume.shape
    tilt_rad = math.radians(tilt_degrees)
    shift_per_slice = math.tan(tilt_rad) * (spacing_z / spacing_y)

    corrected = np.zeros_like(volume)
    for z in range(Z):
        shift_y = (z - Z / 2.0) * shift_per_slice
        M = np.float32([[1, 0, 0], [0, 1, -shift_y]])
        corrected[z] = cv2.warpAffine(volume[z], M, (X, Y),
                                      borderMode=cv2.BORDER_CONSTANT, borderValue=float(border))

    return corrected


# ==============================================================================
# VTK offscreen probe — VTK abort()s (SIGABRT, not an exception) when the GL
# context cannot be created (headless Linux without X/EGL). Probe ONCE in a
# throwaway subprocess so the engine service can never be killed by it.
# ==============================================================================
_VTK_PROBE_CACHE: bool | None = None
_VTK_PROBE_LOCK = threading.Lock()

_VTK_PROBE_CODE = r"""
import sys
try:
    import vtk
    ren = vtk.vtkRenderer()
    rw = vtk.vtkRenderWindow()
    rw.SetOffScreenRendering(1)
    rw.AddRenderer(ren)
    rw.SetSize(32, 32)
    rw.Render()
    rw.Finalize()
except BaseException:
    sys.exit(3)
sys.exit(0)
"""


def vtk_offscreen_ok() -> bool:
    """True when VTK can actually render offscreen in THIS environment."""
    global _VTK_PROBE_CACHE
    if not VTK_AVAILABLE:
        return False
    if _VTK_PROBE_CACHE is not None:
        return _VTK_PROBE_CACHE
    with _VTK_PROBE_LOCK:
        if _VTK_PROBE_CACHE is not None:
            return _VTK_PROBE_CACHE
        try:
            r = subprocess.run(
                [sys.executable, "-c", _VTK_PROBE_CODE],
                capture_output=True, timeout=90,
            )
            _VTK_PROBE_CACHE = (r.returncode == 0)
        except Exception:
            _VTK_PROBE_CACHE = False
    return _VTK_PROBE_CACHE


# ==============================================================================
# 3. The main Boali 3D reconstruction engine class
# ==============================================================================
class Boali3DReconstructor:
    """Boali Hospital clinical 3D CT processing & rendering engine.
    Parallel VTK volume ray-casting + offline marching-cubes pipelines."""

    def __init__(self, target_resolution=(512, 512), output_size=(800, 800)):
        self.target_res = target_resolution
        self.output_size = output_size
        self.volume = None             # 8-bit volume (display/DVR only)
        self.volume_hu = None          # int16 real-HU volume (mesh extraction)
        self.volume_render16 = None    # uint16 (HU+1024) bone-only, for DVR
        self.geom = None               # DICOM geometry (Fr, Fc, n, ...)
        self.view_up_vtk = None
        self.anterior_vtk = None
        self.render_dz = 0.6           # mm; voxel depth of the render volume
        self.supersample = 1           # standard 1x render (no perf loss)
        self.render_smooth_mm = 0.60   # light kernel-noise smoothing (DVR only)
        self._render_raw16 = None      # unsmoothed DVR master (live smoothing slider)
        self._last_mm_per_px = None    # true scale of the last VTK frame (ruler)
        self._last_backend = "-"
        self.last_render_error = None
        self.volume_iso = None
        self.spacing = (1.25, 0.35, 0.35)  # real spacings in mm (dz, dy, dx)
        self.gantry_tilt = 0.0         # gantry tilt angle in degrees
        self.series_info: list[dict] = []
        # web addition: the last parsed full-HU slice stack (slices, positions,
        # spacing_xy, iop) — lets the service build full-FOV MPR planes from the
        # SAME parse without reading the DICOM entries twice.
        self.last_stack = None
        self.metadata = {
            "PatientName": "بیمار بالینی",
            "StudyDescription": "سی‌تی اسکن سه‌بعدی",
            "SliceCount": 0,
        }

        # mesh cache for fast redraws
        self._cached_mesh = {
            "preset_key": None,
            "threshold": None,
            "verts": None,
            "faces": None,
        }

        self._vtk_cache = {
            "preset_key": None,
            "threshold": None,
            "renderer": None,
            "render_window": None,
            "w2i": None,
            "camera": None,
            "focal_pt": None,
            "radius": None,
        }

    # --------------------------------------------------------------------------
    # Loading — from a folder (Windows/offline parity, verbatim)
    # --------------------------------------------------------------------------
    def load_series_from_folder(self, folder_path, slice_thickness=1.25, progress_callback=None, series_uid=None):
        """Load ONE DICOM series (a single SeriesInstanceUID) with real HU
        values and correct spacing."""
        if not os.path.isdir(folder_path):
            raise FileNotFoundError(f"پوشه یافت نشد: {folder_path}")

        candidate_files = []
        for root, _, files in os.walk(folder_path):
            for f in sorted(files):
                fl = f.lower()
                if fl in ["dicomdir", "thumbs.db", "desktop.ini"] or fl.endswith((".xml", ".txt", ".json", ".zip", ".html", ".exe", ".dll", ".log", ".bat")):
                    continue
                fp = os.path.join(root, f)
                if os.path.isfile(fp) and os.path.getsize(fp) > 512:
                    candidate_files.append(fp)
        if not candidate_files:
            raise ValueError(f"هیچ فایل مقطع دایکوم یا تصویری در {folder_path} یافت نشد.")

        entries = []
        for fp in candidate_files:
            with open(fp, "rb") as fh:
                entries.append((fh.read(), os.path.basename(fp)))
        return self.load_series_from_entries(entries, slice_thickness, progress_callback, series_uid)

    # --------------------------------------------------------------------------
    # Loading — from in-memory entries (web service path)
    # --------------------------------------------------------------------------
    def load_series_from_entries(self, entries, slice_thickness=1.25, progress_callback=None, series_uid=None):
        """entries: [(bytes, filename)] -> parses headers, groups by series,
        drops localizers, sorts by true slice position, builds the volume."""
        import pydicom

        # --- stage 1: headers only; group by series (previously all series were merged)
        groups = {}
        n_total = len(entries)
        for idx, (data, name) in enumerate(entries):
            try:
                ds = pydicom.dcmread(io.BytesIO(data), force=True, stop_before_pixels=True)
                if not hasattr(ds, "Rows") or not hasattr(ds, "Columns"):
                    continue
                itype = [str(t).upper() for t in getattr(ds, "ImageType", [])]
                if "LOCALIZER" in itype or "SCOUT" in itype:
                    continue
                key = (str(getattr(ds, "SeriesInstanceUID", "?")), int(ds.Rows), int(ds.Columns))
                groups.setdefault(key, []).append((data, name, ds))
            except Exception:
                continue
            if progress_callback and idx % 25 == 0:
                progress_callback(int(idx / n_total * 10), f"خواندن هدر {idx+1} از {n_total}...")

        if groups:
            # broken exporters emit a UNIQUE SeriesInstanceUID per slice — when
            # no real group is large enough, merge everything that shares the
            # raster geometry into one pseudo-series (legacy behaviour).
            if len(groups) > 1 and all(len(v) < 4 for v in groups.values()):
                merged: dict = {}
                for k, v in groups.items():
                    mk = ("?", k[1], k[2])
                    merged.setdefault(mk, []).extend(v)
                groups = merged
                self.metadata["SeriesUIDMerged"] = True
            self.series_info = [{"uid": k[0], "rows": k[1], "cols": k[2], "slices": len(v),
                                 "desc": str(getattr(v[0][2], "SeriesDescription", ""))}
                                for k, v in groups.items()]
            if series_uid is not None:
                chosen = [k for k in groups if k[0] == series_uid]
                if not chosen:
                    raise ValueError("سری با این UID پیدا نشد.")
                key = chosen[0]
            else:
                key = max(groups, key=lambda k: len(groups[k]))
            items = groups[key]
        else:
            return self._load_plain_entries(entries, slice_thickness, progress_callback)

        # --- stage 2: sort by ImagePositionPatient projected on the slice
        #     normal (NOT SliceLocation / filename)
        first = items[0][2]
        iop = [float(v) for v in getattr(first, "ImageOrientationPatient", [1, 0, 0, 0, 1, 0])]
        normal = np.cross(np.array(iop[:3]), np.array(iop[3:]))

        def pos_of(i, ds):
            ipp = getattr(ds, "ImagePositionPatient", None)
            if ipp is not None:
                return float(np.dot(normal, np.array([float(v) for v in ipp])))
            return float(getattr(ds, "SliceLocation", getattr(ds, "InstanceNumber", i)))

        keyed = sorted(((pos_of(i, ds), data, name, ds) for i, (data, name, ds) in enumerate(items)), key=lambda t: t[0])
        uniq, last = [], None
        for item in keyed:                       # drop duplicate slices
            if last is None or abs(item[0] - last) > 1e-3:
                uniq.append(item)
                last = item[0]
        if len(uniq) < 4:
            raise ValueError(f"حداقل ۴ مقطع پیوسته برای بازسازی سه‌بعدی لازم است (یافت‌شده: {len(uniq)}).")

        positions = np.array([u[0] for u in uniq])
        diffs = np.abs(np.diff(positions))
        dz = float(np.median(diffs)) if len(diffs) else float(slice_thickness)
        if dz <= 1e-3:
            dz = float(getattr(first, "SliceThickness", slice_thickness))
        self.metadata["IrregularSpacing"] = bool(diffs.max() > 1.15 * dz)    # missing slices

        ps = getattr(first, "PixelSpacing", [0.35, 0.35])
        dy, dx = float(ps[0]), float(ps[1])
        gantry_tilt = float(getattr(first, "GantryDetectorTilt", 0.0) or 0.0)
        self.metadata["PatientName"] = str(getattr(first, "PatientName", "بیمار بالینی")).replace("^", " ")
        self.metadata["StudyDescription"] = str(getattr(first, "StudyDescription", "CT Study"))
        self.metadata["SliceCount"] = len(uniq)
        self.metadata["SeriesDescription"] = str(getattr(first, "SeriesDescription", ""))
        self.metadata["SeriesInstanceUID"] = key[0]
        self.metadata["Modality"] = str(getattr(first, "Modality", "CT"))
        self.metadata["Rows"], self.metadata["Columns"] = int(key[1]), int(key[2])
        self.metadata["KVP"] = str(getattr(first, "KVP", ""))

        # --- stage 3: pixels -> real HU (int16) + true slice positions (IPP)
        slices, ipps, failed = [], [], 0
        for i, (pz, data, name, _hdr) in enumerate(uniq):
            try:
                ds = pydicom.dcmread(io.BytesIO(data), force=True)
                arr = ds.pixel_array.astype(np.float32)
                arr = arr * float(getattr(ds, "RescaleSlope", 1.0)) + float(getattr(ds, "RescaleIntercept", 0.0))
                slices.append(np.clip(arr, -1024, 3071).astype(np.int16))
                ip = getattr(ds, "ImagePositionPatient", None)
                ipps.append(np.array([float(v) for v in ip]) if ip is not None else None)
            except Exception:
                failed += 1
            if progress_callback and i % 10 == 0:
                progress_callback(10 + int(i / len(uniq) * 25), f"بارگذاری مقطع {i+1} از {len(uniq)}...")
        if failed:
            raise RuntimeError(f"{failed} مقطع خوانده نشد (احتمالاً دایکوم فشرده است). نصب کنید: "
                               "pip install pylibjpeg pylibjpeg-libjpeg pylibjpeg-openjpeg python-gdcm")
        if any(p is None for p in ipps):
            ipps = [normal * (k * dz) for k in range(len(slices))]
        # stash for the MPR builder (web addition, see __init__)
        self.last_stack = (np.stack(slices, axis=0), np.array([u[0] for u in uniq]), (dy, dx), iop)
        self._build_from_slices(np.stack(slices, axis=0), np.array(ipps), iop, (dy, dx), progress_callback)
        return self.volume.shape

    def _load_plain_entries(self, entries, slice_thickness, progress_callback):
        """Fallback path for PNG/JPG slices (no real HU; display only)."""
        sl = []
        for data, _name in entries:
            arr = np.frombuffer(data, dtype=np.uint8)
            im = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
            if im is not None:
                sl.append(im)
        if len(sl) < 4:
            raise ValueError("حداقل ۴ مقطع لازم است.")
        h, w = sl[0].shape
        sl = [im if im.shape == (h, w) else cv2.resize(im, (w, h)) for im in sl]
        hu = (np.stack(sl).astype(np.float32) / 255.0 * 3000.0 - 1000.0).astype(np.int16)
        self.metadata["SliceCount"] = len(sl)
        self.metadata["PlainImages"] = True
        ipp = np.array([[0.0, 0.0, k * float(slice_thickness)] for k in range(len(sl))])
        self.last_stack = (hu, np.arange(len(sl), dtype=np.float64) * float(slice_thickness), (0.35, 0.35), [1, 0, 0, 0, 1, 0])
        self._build_from_slices(hu, ipp, [1, 0, 0, 0, 1, 0], (0.35, 0.35), progress_callback)
        return self.volume.shape

    def _load_plain_images(self, files, slice_thickness, progress_callback):
        """Folder variant of the plain-image fallback (desktop parity)."""
        entries = []
        for fp in sorted(files):
            with open(fp, "rb") as fh:
                entries.append((fh.read(), os.path.basename(fp)))
        return self._load_plain_entries(entries, slice_thickness, progress_callback)

    # --------------------------------------------------------------------------
    # Volume construction — orthogonal LPS + bone ROI + fine resample
    # --------------------------------------------------------------------------
    def _build_from_slices(self, slices, ipp, iop, ps, progress_callback=None, bone_low=150.0, bone_high=300.0):
        """From HU slices + true geometry, build an orthogonal (unsheared)
        volume; keep only the bone for rendering."""
        g = _bg.make_geometry(ipp, iop, ps)
        self.geom = g
        self.gantry_tilt = g["tilt_deg"]
        self.metadata["IrregularSpacing"] = g["irregular"]
        N, H, W = slices.shape

        if progress_callback:
            progress_callback(38, "بازسازی هندسی متعامد (اصلاح شیب گانتری %.2f°)..." % g["tilt_deg"])
        grid0 = _bg.make_grid(g, H, W)                      # coarse grid with the true dz
        vol0 = _bg.resample(slices, g, grid0, order=1)
        sp0 = grid0["spacing"]

        keep = _bm._select_bone(vol0, bone_low, bone_high, sp0, 80.0, True, True)
        if not keep.any():
            keep = vol0 > 80.0
        if not keep.any():
            keep = np.ones_like(vol0, dtype=bool)

        idx = np.where(keep)
        m = [int(np.ceil(5.0 / s)) for s in sp0]
        lo = [max(int(i.min()) - mm, 0) for i, mm in zip(idx, m)]
        hi = [min(int(i.max()) + mm, n - 1) for i, mm, n in zip(idx, m, vol0.shape)]

        if progress_callback:
            progress_callback(42, "نمونه‌برداری دقیق از محدوده استخوانی...")

        # RAM-capped fine grid (web-service addition): coarsen uniformly until
        # the render volume fits the memory budget. Geometry/proportions stay
        # exact — only the sampling pitch grows.
        sz = max(0.85, min(self.render_dz, g["dz_perp"]))
        sy, sx = float(sp0[1]), float(sp0[2])
        while True:
            ext = (np.asarray(hi) - np.asarray(lo)) * np.array([sz, sy, sx])
            shape = tuple(max(int(np.ceil(ext[i] / [sz, sy, sx][i])) + 1, 4) for i in range(3))
            if int(np.prod(shape)) <= MAX_RENDER_VOXELS or min(sz, sy, sx) >= 3.0:
                break
            k = min((int(np.prod(shape)) / MAX_RENDER_VOXELS) ** (1.0 / 3.0) * 1.05, 1.35)
            sz, sy, sx = sz * k, sy * k, sx * k
        grid1 = _sub_grid_scaled(grid0, lo, hi, (sz, sy, sx))

        hr = _bg.resample(slices, g, grid1, order=1)
        sp1 = grid1["spacing"]
        del vol0  # free RAM immediately

        # coarse mask -> fine grid, with an optimal margin so the cortical
        # bone is preserved completely
        kd = _ndi.binary_dilation(keep[lo[0]:hi[0] + 1, lo[1]:hi[1] + 1, lo[2]:hi[2] + 1], iterations=4)
        del keep
        iz = np.clip(np.round(np.arange(hr.shape[0]) * sp1[0] / sp0[0]).astype(int), 0, kd.shape[0] - 1)
        iy = np.clip(np.round(np.arange(hr.shape[1]) * sp1[1] / sp0[1]).astype(int), 0, kd.shape[1] - 1)
        ix = np.clip(np.round(np.arange(hr.shape[2]) * sp1[2] / sp0[2]).astype(int), 0, kd.shape[2] - 1)
        kd_full = kd[iz][:, iy][:, :, ix]
        del kd
        hr_masked = np.where(kd_full, hr, -1000.0).astype(np.float32)
        del hr
        self.volume_hu = np.clip(hr_masked, -1024, 3071).astype(np.int16)   # for the mesh (unsmoothed)

        if self.render_smooth_mm > 0:                      # sharp SD65 kernel noise causes shading blotches
            sg = [self.render_smooth_mm / s for s in sp1]
            sm = _ndi.gaussian_filter(hr_masked, sg)
            hr_masked = np.where(kd_full, sm, -1000.0)
            del sm
        del kd_full
        self.volume_render16 = np.clip(hr_masked + 1024.0, 0, 4095).astype(np.uint16)
        self._render_raw16 = self.volume_render16.copy()   # live-smoothing master
        del hr_masked
        self.volume = ((np.clip(self.volume_hu, -1000, 2000).astype(np.float32) + 1000.0) / 3000.0 * 255.0).astype(np.uint8)
        self.volume_iso = self.volume
        self.spacing = (float(sp1[0]), float(sp1[1]), float(sp1[2]))

        # in the standard clinical LPS frame, +Z is always toward the head
        # and +Y is posterior
        self.view_up_vtk = (0.0, 0.0, 1.0)
        self.anterior_vtk = (0.0, -1.0, 0.0)
        self._invalidate_cache()
        if progress_callback:
            progress_callback(48, f"حجم آماده: {self.volume.shape}، voxel={sp1[0]:.2f}×{sp1[1]:.2f}×{sp1[2]:.2f} mm")

    def _invalidate_cache(self):
        """Reset the render caches when the volume changes."""
        self._cached_mesh = {"preset_key": None, "threshold": None, "verts": None, "faces": None}
        self._finalize_vtk_window()
        self._vtk_cache = {"preset_key": None, "threshold": None, "renderer": None,
                           "render_window": None, "w2i": None, "camera": None,
                           "focal_pt": None, "radius": None}

    def set_render_smooth(self, mm: float) -> float:
        """LIVE 3D smoothing slider (desktop v3.1.0 parity): re-filter the
        UNsmoothed DVR master with a gaussian sigma of `mm` millimetres —
        removes staircase/terrace artifacts and polishes the cortex. Always
        re-derived from the master copy, so moving the slider repeatedly
        never compounds the blur. Returns the applied value."""
        mm = float(np.clip(float(mm), 0.0, 1.20))
        if self._render_raw16 is None:
            raise ValueError("هیچ حجم سی‌تی اسکن بارگذاری نشده است.")
        base = self._render_raw16.astype(np.float32) - 1024.0    # back to HU
        outside = base <= -999.0                                   # masked air
        if mm > 0:
            sg = [mm / s for s in self.spacing]
            sm = _ndi.gaussian_filter(base, sg)
            base = np.where(outside, -1000.0, sm)
        else:
            base = np.where(outside, -1000.0, base)
        self.volume_render16 = np.clip(base + 1024.0, 0, 4095).astype(np.uint16)
        self.render_smooth_mm = mm
        self._invalidate_cache()
        return mm

    def _finalize_vtk_window(self):
        """Isolated VTK GL-context teardown (wglMakeCurrent-safe on Windows)."""
        rw = self._vtk_cache.get("render_window")
        if rw is not None:
            try:
                rw.Finalize()
            except Exception:
                pass
            self._vtk_cache["render_window"] = None

    # --------------------------------------------------------------------------
    # VTK Direct Volume Rendering pipeline
    # --------------------------------------------------------------------------
    def _prepare_vtk_pipeline(self, preset_key, threshold=None):
        """DVR on the 16-bit data (HU+1024), transfer functions on REAL HU,
        PACS-style shading."""
        preset = PRESETS.get(preset_key, PRESETS["BONE_TRAUMA"])
        H = _mesh_hu(preset_key, threshold) + 40.0          # transparency-ramp midpoint (HU)

        tid = threading.get_ident()
        if self._vtk_cache.get("thread_id") != tid:
            self._finalize_vtk_window()

        if (self._vtk_cache["preset_key"] == preset_key and
            self._vtk_cache["threshold"] == H and
            self._vtk_cache["render_window"] is not None):
            return
        if self.volume_render16 is None:
            raise ValueError("حجم رندر آماده نیست.")

        vol_to_use = np.ascontiguousarray(self.volume_render16)
        z_len, y_len, x_len = vol_to_use.shape
        dz_eff, dy, dx = self.spacing

        data_importer = vtk.vtkImageImport()
        data_importer.SetDataScalarTypeToUnsignedShort()
        data_importer.SetNumberOfScalarComponents(1)
        data_string = vol_to_use.tobytes()
        data_importer.CopyImportVoidPointer(data_string, len(data_string))
        data_importer.SetDataExtent(0, x_len - 1, 0, y_len - 1, 0, z_len - 1)
        data_importer.SetWholeExtent(0, x_len - 1, 0, y_len - 1, 0, z_len - 1)
        data_importer.SetDataSpacing(dx, dy, dz_eff)
        data_importer.Update()

        mapper = None
        if USE_GPU_RENDER:
            try:
                mapper = vtk.vtkSmartVolumeMapper()
                mapper.SetInputConnection(data_importer.GetOutputPort())
                mapper.SetRequestedRenderModeToDefault()
                mapper.SetAutoAdjustSampleDistances(0)
                mapper.SetSampleDistance(min(0.35, min(dx, dy, dz_eff) * 0.5))
                if hasattr(mapper, "SetUseJittering"):
                    mapper.SetUseJittering(1)
            except Exception:
                mapper = None
        if mapper is None:
            mapper = vtk.vtkFixedPointVolumeRayCastMapper()
            mapper.SetInputConnection(data_importer.GetOutputPort())
            mapper.SetAutoAdjustSampleDistances(0)
            mapper.SetSampleDistance(min(0.35, min(dx, dy, dz_eff) * 0.5))
            mapper.SetImageSampleDistance(1.0)
            if hasattr(mapper, "SetUseJittering"):
                mapper.SetUseJittering(1)

        s = lambda hu: float(hu) + 1024.0
        # cinematic bone extraction colouring (Siemens Cinematic Rendering style)
        color_func = vtk.vtkColorTransferFunction()
        color_func.AddRGBPoint(0,           0.00, 0.00, 0.00)
        color_func.AddRGBPoint(s(H - 140),  0.00, 0.00, 0.00)
        color_func.AddRGBPoint(s(H - 70),   0.38, 0.22, 0.14)   # deep marrow-cavity shadows
        color_func.AddRGBPoint(s(H - 20),   0.65, 0.46, 0.32)   # inner sponge trabeculae, organic warmth
        color_func.AddRGBPoint(s(H + 30),   0.89, 0.79, 0.66)   # middle trabecular layer
        color_func.AddRGBPoint(s(H + 140),  0.97, 0.92, 0.84)   # dense natural-ivory cortex
        color_func.AddRGBPoint(s(H + 380),  0.99, 0.97, 0.93)   # bright dense calcified edges
        color_func.AddRGBPoint(4095,        1.00, 1.00, 0.98)   # peak bone reflectance

        opacity_func = vtk.vtkPiecewiseFunction()
        opacity_func.AddPoint(0,            0.00)
        opacity_func.AddPoint(s(H - 100),   0.00)
        opacity_func.AddPoint(s(H - 40),    0.45)
        opacity_func.AddPoint(s(H + 10),    0.92)
        opacity_func.AddPoint(s(H + 150),   0.98)
        opacity_func.AddPoint(4095,         1.00)

        # gradient modulation: solid interior bone + no slice banding
        grad_func = vtk.vtkPiecewiseFunction()
        grad_func.AddPoint(0,   0.85)   # 85% base opacity at zero gradient (solid bone)
        grad_func.AddPoint(25,  0.95)
        grad_func.AddPoint(60,  1.00)

        prop = vtk.vtkVolumeProperty()
        prop.SetColor(color_func)
        prop.SetScalarOpacity(opacity_func)
        prop.SetGradientOpacity(grad_func)
        prop.SetScalarOpacityUnitDistance(max(min(dx, dy), 0.2))
        prop.ShadeOn()
        prop.SetInterpolationTypeToLinear()
        # cinematic bone shading with depth contrast + trabecular relief
        prop.SetAmbient(0.32)
        prop.SetDiffuse(0.74)
        prop.SetSpecular(0.38)
        prop.SetSpecularPower(32.0)

        volume_actor = vtk.vtkVolume()
        volume_actor.SetMapper(mapper)
        volume_actor.SetProperty(prop)

        renderer = vtk.vtkRenderer()
        renderer.SetBackground(0.0, 0.0, 0.0)
        renderer.AddVolume(volume_actor)

        # geometric centre + radius of the bone structure -> a fully stable
        # frame at every one of the 360 degrees (no zoom drift)
        bone_thresh = int(H - 40.0 + 1024.0)
        bone_pts = np.where(vol_to_use > bone_thresh)
        if len(bone_pts[0]) > 200:
            bz, by, bx = bone_pts
            cx = float(np.mean(bx) * dx)
            cy = float(np.mean(by) * dy)
            cz = float(np.mean(bz) * dz_eff)
            focal_pt = (cx, cy, cz)

            pts_centered = np.stack([(bx - np.mean(bx)) * dx, (by - np.mean(by)) * dy, (bz - np.mean(bz)) * dz_eff], axis=1)
            radii = np.linalg.norm(pts_centered, axis=1)
            bone_radius = float(np.percentile(radii, 99.2))
        else:
            focal_pt = (x_len * dx * 0.5, y_len * dy * 0.5, z_len * dz_eff * 0.5)
            bone_radius = math.sqrt((x_len * dx)**2 + (y_len * dy)**2 + (z_len * dz_eff)**2) * 0.5

        headlight = vtk.vtkLight()
        headlight.SetLightTypeToHeadlight()
        headlight.SetColor(1.0, 0.98, 0.94)
        headlight.SetIntensity(0.9)
        renderer.AddLight(headlight)

        fill_light = vtk.vtkLight()
        fill_light.SetPosition(focal_pt[0] + 400, focal_pt[1] - 400, focal_pt[2] + 400)
        fill_light.SetFocalPoint(*focal_pt)
        fill_light.SetColor(0.85, 0.90, 1.0)
        fill_light.SetIntensity(0.32)
        renderer.AddLight(fill_light)

        # rim/edge light separating the bone silhouette from the dark background
        rim_light = vtk.vtkLight()
        rim_light.SetPosition(focal_pt[0] - 450, focal_pt[1] + 500, focal_pt[2] - 300)
        rim_light.SetFocalPoint(*focal_pt)
        rim_light.SetColor(0.70, 0.85, 1.0)
        rim_light.SetIntensity(0.28)
        renderer.AddLight(rim_light)

        # fixed 22-degree view angle + analytic spherical distance, constant scale
        cam_view_angle = 22.0
        half_fov_rad = math.radians(cam_view_angle / 2.0)
        dist = (bone_radius * 1.38) / math.sin(half_fov_rad)
        dist = max(dist, 250.0)

        ss = max(1, int(self.supersample))
        render_window = vtk.vtkRenderWindow()
        render_window.SetOffScreenRendering(1)
        render_window.AddRenderer(renderer)
        render_window.SetSize(self.output_size[0] * ss, self.output_size[1] * ss)

        camera = renderer.GetActiveCamera()
        camera.SetFocalPoint(*focal_pt)
        camera.SetViewAngle(cam_view_angle)

        w2i = vtk.vtkWindowToImageFilter()
        w2i.SetInput(render_window)

        self._vtk_cache = {
            "preset_key": preset_key, "threshold": H, "renderer": renderer, "render_window": render_window,
            "w2i": w2i, "camera": camera, "focal_pt": focal_pt, "radius": dist, "thread_id": tid,
            "initial_view_angle": cam_view_angle
        }

    def _render_vtk(self, angle_deg=0.0, elevation_deg=10.0, zoom=1.0, preset_key="BONE_TRAUMA", threshold=None):
        """Render one angular frame with the VTK engine — analytic spherical
        orbit at a 100% constant scale. threshold: live HU override (slider)."""
        self._prepare_vtk_pipeline(preset_key, threshold)

        camera = self._vtk_cache["camera"]
        render_window = self._vtk_cache["render_window"]
        renderer = self._vtk_cache["renderer"]
        w2i = self._vtk_cache["w2i"]
        fp = self._vtk_cache["focal_pt"]
        dist = self._vtk_cache["radius"]

        # fully analytic spherical orbit — constant distance at every angle
        rad_az = math.radians(float(angle_deg))
        rad_el = math.radians(float(elevation_deg))

        # LPS: +Z toward the head, +Y posterior, -Y anterior, +X patient left
        cam_x = fp[0] + dist * math.sin(rad_az) * math.cos(rad_el)
        cam_y = fp[1] - dist * math.cos(rad_az) * math.cos(rad_el)
        cam_z = fp[2] + dist * math.sin(rad_el)

        camera.SetPosition(cam_x, cam_y, cam_z)
        camera.SetFocalPoint(fp[0], fp[1], fp[2])
        camera.SetViewUp(0.0, 0.0, 1.0)

        # fixed optical view angle — no relative Zoom call (it accumulated)
        cam_view = 22.0 / max(0.35, float(zoom or 1.0))
        camera.SetViewAngle(cam_view)
        renderer.ResetCameraClippingRange()

        render_window.Render()
        w2i.Modified()
        w2i.Update()

        vtk_image = w2i.GetOutput()
        dims = vtk_image.GetDimensions()
        scalars = vtk_image.GetPointData().GetScalars()
        img_np = numpy_support.vtk_to_numpy(scalars).reshape(dims[1], dims[0], 3)
        img_bgr = cv2.cvtColor(np.flipud(img_np), cv2.COLOR_RGB2BGR)
        if img_bgr.shape[1] != self.output_size[0]:   # supersampling -> area-average downscale
            img_bgr = cv2.resize(img_bgr, (self.output_size[0], self.output_size[1]), interpolation=cv2.INTER_AREA)

        # true frame scale for the mm ruler: full visible height spans
        # 2*dist*tan(fov/2) millimetres at the focal plane
        self._last_mm_per_px = (2.0 * dist * math.tan(math.radians(cam_view) / 2.0)) / float(max(img_bgr.shape[0], 1))

        self._last_backend = "VTK Ray-Casting Engine"
        self._add_clinical_overlay(img_bgr, angle_deg, preset_key)
        return img_bgr

    # --------------------------------------------------------------------------
    # Marching Cubes + Taubin/Laplacian fallback engine
    # --------------------------------------------------------------------------
    def _build_and_repair_mesh(self, preset_key, threshold=None, target_triangles=300000):
        """Bone mesh from real HU. threshold is in HU. Output verts are
        (z,y,x) mm, centered."""
        if self.volume_hu is None:
            raise ValueError("هیچ حجم HU بارگذاری نشده است.")
        th = _mesh_hu(preset_key, threshold)
        c = self._cached_mesh
        if (c["preset_key"] == preset_key and c["threshold"] == th and
                c.get("target") == target_triangles and c["verts"] is not None):
            return c["verts"], c["faces"]

        verts, faces = _bm.extract_bone_mesh(self.volume_hu, self.spacing, hu_threshold=th,
                                             target_triangles=target_triangles, body_filter=True, remove_bed=True,
                                             min_component_mm3=300.0)
        verts = verts - verts.mean(axis=0)
        self._cached_mesh = {"preset_key": preset_key, "threshold": th, "target": target_triangles,
                             "verts": verts, "faces": faces}
        return verts, faces

    def _render_mesh_painters(self, angle_deg=0.0, preset_key="BONE_TRAUMA", elevation_deg=10.0, threshold=None):
        """Surface-mesh rendering with the Painter algorithm + Blinn-Phong
        shading (the offline engine for systems without a GL context)."""
        preset = PRESETS.get(preset_key, PRESETS["BONE_TRAUMA"])
        verts, faces = self._build_and_repair_mesh(preset_key, threshold=threshold, target_triangles=60000)
        self._last_mm_per_px = None   # painter scale differs per geometry — no ruler

        W_scr, H_scr = self.output_size
        img = np.zeros((H_scr, W_scr, 3), dtype=np.uint8)
        img[:, :] = (16, 18, 24)

        rad_y = math.radians(angle_deg)
        rad_x = math.radians(float(elevation_deg))

        Ry = np.array([[math.cos(rad_y), 0, math.sin(rad_y)], [0, 1, 0], [-math.sin(rad_y), 0, math.cos(rad_y)]])
        Rx = np.array([[1, 0, 0], [0, math.cos(rad_x), -math.sin(rad_x)], [0, math.sin(rad_x), math.cos(rad_x)]])
        R = Rx @ Ry

        coords = np.stack([verts[:, 2], -verts[:, 0], verts[:, 1]], axis=1)
        coords_rot = coords @ R.T

        tri_verts = coords_rot[faces]
        v0, v1, v2 = tri_verts[:, 0], tri_verts[:, 1], tri_verts[:, 2]
        fn = np.cross(v1 - v0, v2 - v0)
        fn /= (np.linalg.norm(fn, axis=1, keepdims=True) + 1e-8)

        visible = fn[:, 2] < -0.02
        vis_faces = faces[visible]
        vis_fn = fn[visible]
        vis_tri = tri_verts[visible]

        depths = np.mean(vis_tri[:, :, 2], axis=1)
        sort_idx = np.argsort(-depths)

        L_key = np.array([0.45, -0.65, -0.6])
        L_key /= np.linalg.norm(L_key)
        diffuse = np.maximum(0.0, np.sum(vis_fn * -L_key, axis=1))

        col = preset.get("color_rgb", (0.97, 0.93, 0.84))
        shade = np.clip(0.28 + 0.65 * diffuse, 0.0, 1.0)
        tri_colors = np.stack([
            (shade * (col[2] * 255.0)).astype(np.uint8),
            (shade * (col[1] * 255.0)).astype(np.uint8),
            (shade * (col[0] * 255.0)).astype(np.uint8)
        ], axis=1)

        # rotation-independent constant scale from the full 3-D extent
        max_extent = max(
            float(np.ptp(coords[:, 0])),
            float(np.ptp(coords[:, 1])),
            float(np.ptp(coords[:, 2]))
        )
        scale = (float(W_scr) * 0.72) / (max_extent + 1e-5)

        screen_x = (coords_rot[:, 0] * scale + W_scr / 2.0).astype(np.int32)
        screen_y = (-coords_rot[:, 1] * scale + H_scr / 2.0).astype(np.int32)
        tri_2d = np.stack([screen_x[vis_faces], screen_y[vis_faces]], axis=2)

        for idx in sort_idx:
            c = (int(tri_colors[idx, 0]), int(tri_colors[idx, 1]), int(tri_colors[idx, 2]))
            cv2.fillConvexPoly(img, tri_2d[idx], c)

        self._add_clinical_overlay(img, angle_deg, preset_key)
        return img

    # --------------------------------------------------------------------------
    # Public API
    # --------------------------------------------------------------------------
    def render_shaded_view(self, angle_deg=0.0, elevation_deg=10.0, zoom=1.4, preset_key="BONE_TRAUMA", threshold=None):
        """Render the 3D view at the given angle, auto-selecting the best
        available engine. threshold: live HU override (density slider)."""
        if self.volume is None:
            raise ValueError("هیچ حجم سی‌تی اسکن بارگذاری نشده است.")

        if VTK_AVAILABLE and vtk_offscreen_ok():
            try:
                frame = self._render_vtk(angle_deg, elevation_deg, zoom, preset_key, threshold)
                self._last_backend = "VTK Ray-Casting Engine"
                return frame
            except Exception as e:
                self.last_render_error = repr(e)      # previously silently ignored
                self._finalize_vtk_window()

        self._last_backend = "Mesh Painter (Blinn-Phong)"
        return self._render_mesh_painters(angle_deg, preset_key, elevation_deg, threshold)

    def render_cine_frames(self, num_frames=24, preset_key="BONE_TRAUMA", elevation_deg=10.0,
                           progress_callback=None, threshold=None):
        """A continuous 360-degree orbit series — frames returned in memory
        (web path; the folder-writing variant is kept below)."""
        angles = np.linspace(0, 360, num_frames, endpoint=False)
        frames = []
        for idx, ang in enumerate(angles):
            frames.append(self.render_shaded_view(angle_deg=ang, elevation_deg=elevation_deg,
                                                  preset_key=preset_key, threshold=threshold))
            if progress_callback:
                progress_callback(50 + int((idx / num_frames) * 48),
                                  f"رندر فریم چرخشی {idx+1} از {num_frames} ({int(ang)}°)...")
        # orderly GL-context teardown at the end of the thread (wglMakeCurrent fix)
        self._finalize_vtk_window()
        return frames

    def generate_full_360_cine(self, output_dir, num_frames=24, preset_key="BONE_TRAUMA", progress_callback=None):
        """Desktop parity: render the 360-degree orbit and write PNG frames."""
        os.makedirs(output_dir, exist_ok=True)
        angles = np.linspace(0, 360, num_frames, endpoint=False)
        frame_paths = []

        for idx, ang in enumerate(angles):
            frame = self.render_shaded_view(angle_deg=ang, preset_key=preset_key)
            fp = os.path.join(output_dir, f"frame_{idx:03d}.png")
            cv2.imwrite(fp, frame)
            frame_paths.append(fp)

            if progress_callback:
                pct = 50 + int((idx / num_frames) * 48)
                progress_callback(pct, f"رندر فریم چرخشی {idx+1} از {num_frames} ({int(ang)}°)...")

        # orderly GL-context teardown at the end of the thread (wglMakeCurrent fix)
        self._finalize_vtk_window()

        return frame_paths

    def build_stl_bytes(self, preset_key="BONE_TRAUMA", threshold=None, target_triangles=300000):
        """STL with real dimensions (mm) in patient (LPS) coordinates,
        unmirrored, outward normals — returned as bytes (web path)."""
        verts, faces = self._build_and_repair_mesh(preset_key, threshold, target_triangles)
        v_xyz = _bg.uvw_to_patient(verts, self.geom) if self.geom is not None else verts[:, ::-1].copy()
        return _bm.stl_bytes_xyz(
            v_xyz, faces,
            header=b"Boali Hospital Radiology AI Platform - 3D Bone Model (Aram Mostafaei)",
        )

    def export_stl(self, output_stl_path, preset_key="BONE_TRAUMA", threshold=None, target_triangles=300000):
        """Desktop parity: write the STL to a file."""
        verts, faces = self._build_and_repair_mesh(preset_key, threshold, target_triangles)
        v_xyz = _bg.uvw_to_patient(verts, self.geom) if self.geom is not None else verts[:, ::-1].copy()
        _bm.write_stl_xyz(output_stl_path, v_xyz, faces,
                          header=b"Boali Hospital Radiology AI Platform - 3D Bone Model (Aram Mostafaei)")
        return output_stl_path

    def load_series_from_slices(self, slices_list, slice_thickness=1.25, progress_callback=None):
        """Construct the 3D volume directly from preloaded numpy slice
        images in memory."""
        sl = []
        for s in slices_list:
            img = s
            if len(img.shape) == 3:
                img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            if img.dtype != np.uint8:
                img = (np.clip(img, 0.0, 1.0) * 255.0).astype(np.uint8)
            sl.append(img)
        if len(sl) < 4:
            raise ValueError("حداقل ۴ مقطع برای بازسازی سه‌بعدی لازم است.")
        h, w = sl[0].shape
        sl = [im if im.shape == (h, w) else cv2.resize(im, (w, h)) for im in sl]
        hu = (np.stack(sl).astype(np.float32) / 255.0 * 3000.0 - 1000.0).astype(np.int16)
        self.metadata["SliceCount"] = len(sl)
        ipp = np.array([[0.0, 0.0, k * float(slice_thickness)] for k in range(len(sl))])
        self._build_from_slices(hu, ipp, [1, 0, 0, 0, 1, 0], (0.35, 0.35), progress_callback)
        return self.volume.shape

    def export_stl_mesh(self, output_stl_path, threshold=None):
        """Studio-interface compatibility: extract the bone surface mesh and
        save the STL."""
        self.export_stl(output_stl_path, preset_key="BONE_TRAUMA", threshold=threshold)
        if self._cached_mesh.get("verts") is not None:
            return len(self._cached_mesh["verts"]), len(self._cached_mesh["faces"])
        return 10000, 20000

    def render_orthogonal_snapshots(self, preset_key="BONE_TRAUMA"):
        """AP, Oblique, Lateral and Posterior key views — in memory (web)."""
        out = {}
        for label, ang in (("AP", 0), ("OBLIQUE", 45), ("LATERAL", 90), ("POSTERIOR", 180)):
            out[label] = self.render_shaded_view(ang, preset_key=preset_key)
        return out

    def save_orthogonal_snapshots(self, output_dir, preset_key="BONE_TRAUMA"):
        """Desktop parity: save the orthogonal key views as JPGs."""
        os.makedirs(output_dir, exist_ok=True)
        key_angles = [("AP", 0), ("OBLIQUE", 45), ("LATERAL", 90), ("POSTERIOR", 180)]
        for label, ang in key_angles:
            view = self.render_shaded_view(ang, preset_key)
            cv2.imwrite(os.path.join(output_dir, f"KEY_3D_{label}.jpg"), view,
                        [int(cv2.IMWRITE_JPEG_QUALITY), 95])

    def _add_clinical_overlay(self, img_bgr, angle_deg, preset_key):
        """Hospital PACS metadata overlay on the output frames."""
        h, w = img_bgr.shape[:2]
        ang = int(angle_deg) % 360
        direction = "AP" if ang < 25 or ang > 335 else ("Oblique" if ang < 75 or ang > 285 else ("Lateral" if ang < 115 or ang > 245 else "Posterior"))

        cv2.putText(img_bgr, "BOALI HOSPITAL MARIVAN - 3D CT", (16, 26),
                    cv2.FONT_HERSHEY_DUPLEX, 0.50, (230, 230, 230), 1, cv2.LINE_AA)
        cv2.putText(img_bgr, f"3D VR {ang} deg ({direction})", (16, 48),
                    cv2.FONT_HERSHEY_DUPLEX, 0.44, (56, 189, 248), 1, cv2.LINE_AA)

        p_info = f"{preset_key}"
        (tw, _), _ = cv2.getTextSize(p_info, cv2.FONT_HERSHEY_DUPLEX, 0.44, 1)
        cv2.putText(img_bgr, p_info, (w - tw - 16, 26),
                    cv2.FONT_HERSHEY_DUPLEX, 0.44, (220, 220, 220), 1, cv2.LINE_AA)

        backend = self._last_backend
        (bw, _), _ = cv2.getTextSize(backend, cv2.FONT_HERSHEY_DUPLEX, 0.38, 1)
        cv2.putText(img_bgr, backend, (w - bw - 16, 46),
                    cv2.FONT_HERSHEY_DUPLEX, 0.38, (148, 163, 184), 1, cv2.LINE_AA)

        brand = "Aram Mostafaei | v3.1.0"
        (brw, _), _ = cv2.getTextSize(brand, cv2.FONT_HERSHEY_DUPLEX, 0.38, 1)
        cv2.putText(img_bgr, brand, (w - brw - 16, h - 14),
                    cv2.FONT_HERSHEY_DUPLEX, 0.38, (100, 116, 139), 1, cv2.LINE_AA)


def _sub_grid_scaled(grid, lo_idx, hi_idx, spacing):
    """Sub-grid (ROI) with a fully specified spacing (dz, dy, dx) — the RAM
    cap needs to coarsen in-plane as well, which stock sub_grid cannot."""
    org = np.asarray(grid["origin"], dtype=np.float64) + np.asarray(lo_idx) * np.asarray(grid["spacing"])
    ext = (np.asarray(hi_idx) - np.asarray(lo_idx)) * np.asarray(grid["spacing"])
    sp = [float(s) for s in spacing]
    shape = tuple(max(int(np.ceil(ext[i] / sp[i])) + 1, 4) for i in range(3))
    return dict(origin=tuple(org), spacing=tuple(sp), shape=shape)
