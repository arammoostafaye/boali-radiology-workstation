"""3D CT Studio engine — Boali GOLD pipeline (v3.1.0).

This module now drives the COMPLETE 3D bone-construction module ported
from the author's desktop suite (boali-radiology-suite, tag v3.1.0 —
Aram Mostafaei, Boali Hospital Marivan):

  * engines/ct3d_gold.py     — Boali3DReconstructor (dual-engine render)
  * engines/ct3d_geometry.py — LPS canonical affine resampling
  * engines/ct3d_mesh.py     — smart bone isolation + marching cubes + STL

Service API:
  * analyze()            — load a series, build the gold bone volume AND the
                           full-FOV MPR volume (one DICOM parse), render the
                           initial AP view, honest stats + bilingual report
  * get_slice()          — interactive MPR slice over the cached full volume
  * render_vr_view()     — gold 3D render at ANY orbit angle / elevation /
                           zoom / preset (8 clinical presets)
  * render_cine_gif()    — 360-degree rotating cine as an animated GIF
  * export_stl_bytes()   — real-millimeter bone STL in patient coordinates
  * export_zip()         — full-resolution output bundle (VR key views,
                           STL, cine GIF, MPR set, montage, stats, report)

Status is real: missing dependencies are reported honestly, and the
active render backend (VTK ray-casting vs mesh painter) is reported
with every frame — never fabricated.
"""

from __future__ import annotations

import datetime
import glob
import io
import json
import math
import os
import threading
import time
import uuid
import zipfile

import numpy as np

from .common import arr_to_png_b64
from .ct3d_gold import MESH_HU, PRESETS as GOLD_PRESETS, Boali3DReconstructor

ENGINE_ID = "ct3d"
ENGINE_NAME = "3D CT Reconstruction Studio (Boali Gold v3.1.0)"
SOURCE_REF = "gold port — boali-radiology-suite v3.1.0 (VTK DVR / marching cubes)"

SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_SERIES_DIRS = [
    # contiguous synthetic phantom first (renders a clean rib cage);
    # the original sparse "patient11/SPC" series stays as fallback
    os.path.join(SERVICE_ROOT, "samples", "CT-chest-synth"),
    os.path.join(SERVICE_ROOT, "samples", "CT-chest"),
]

# legacy preset ids from v1.x map onto the gold clinical presets
LEGACY_PRESET_MAP = {"bone": "BONE_TRAUMA", "soft": "BONE_TRANSPARENT_SKIN"}

_lock = threading.Lock()

# ------------------------- volume cache (TTL) -------------------------
_CACHE_TTL_SEC = 20 * 60
_MAX_CACHE_ENTRIES = 2   # gold volumes are RAM-heavy; keep the newest two
_cache: dict[str, dict] = {}

# ------------------------- CT windows (WC, WW) -------------------------
WINDOWS = {
    "lung": (-600.0, 1500.0),
    "soft": (40.0, 350.0),
    "bone": (400.0, 1800.0),
}
AXIAL_PREVIEW_WINDOW = "lung"

DEFAULT_OUTPUT_PX = 720


def _norm_preset(p: str | None) -> str:
    """Accept gold keys (BONE_TRAUMA...), legacy ids (bone/soft), any case."""
    if not p:
        return "BONE_TRAUMA"
    q = str(p).strip()
    if q.lower() in LEGACY_PRESET_MAP:
        return LEGACY_PRESET_MAP[q.lower()]
    up = q.upper()
    if up in GOLD_PRESETS:
        return up
    return "BONE_TRAUMA"


def preset_list() -> list[dict]:
    """The eight clinical presets (for the web UI selector)."""
    out = []
    for k, v in GOLD_PRESETS.items():
        out.append({
            "id": k,
            "title_fa": v["title_fa"],
            "title_en": v.get("title_en", k),
            "description": v["description"],
            "mode": v.get("mode", "dvr"),
            "hu_threshold": v["hu_threshold"],
            "mesh_hu": MESH_HU.get(k, 300),
        })
    return out


def _has(mod: str) -> bool:
    try:
        __import__(mod)
        return True
    except Exception:
        return False


def status() -> dict:
    ok = _has("pydicom") and _has("scipy") and _has("cv2")
    if not ok:
        return {
            "engine": ENGINE_ID,
            "name": ENGINE_NAME,
            "status": "deps_missing",
            "framework": "numpy + scipy + pydicom + VTK/marching-cubes",
            "model_file": None,
            "weight_path": None,
            "source_ref": SOURCE_REF,
            "message": "pydicom / scipy / opencv missing. Install them to enable "
                       "the 3D CT studio.",
        }
    vtk_ok = _has("vtk")
    skimage_ok = _has("skimage")
    has_sample = bool(glob.glob(os.path.join(SAMPLE_SERIES_DIRS[0], "*.dcm"))
                      or glob.glob(os.path.join(SAMPLE_SERIES_DIRS[1], "*.dcm")))
    backends = []
    if vtk_ok:
        backends.append("VTK volume ray-casting (primary)")
    if skimage_ok:
        backends.append("marching-cubes mesh painter")
    # NumPy + SciPy ray-casting & MPR is ALWAYS available and ready!
    backends.append("NumPy + SciPy ray-cast DVR & MPR (standard)")
    msg = (
        "Boali gold 3D engine v3.1.0 — "
        + (" + ".join(backends))
        + ". " + ("Bundled sample CT series available." if has_sample
                  else "Upload a CT DICOM series to begin.")
    )
    return {
        "engine": ENGINE_ID,
        "name": ENGINE_NAME,
        "status": "ready",
        "framework": ("VTK DVR + " if vtk_ok else "") + ("marching cubes + " if skimage_ok else "") + "NumPy/SciPy DVR",
        "model_file": "geometric engine — no weights",
        "weight_path": None,
        "source_ref": SOURCE_REF,
        "message": msg,
    }


# ------------------------- series loading -------------------------

def clear_cache() -> None:
    """Drop cached volumes (memwatch idle guard) and free VTK contexts."""
    with _lock:
        for entry in _cache.values():
            try:
                entry["rec"]._finalize_vtk_window()
            except Exception:
                pass
        _cache.clear()


def _load_sample_entries() -> list[tuple[bytes, str]]:
    for d in SAMPLE_SERIES_DIRS:
        files = sorted(glob.glob(os.path.join(d, "*.dcm")))
        if files:
            out = []
            for f in files:
                with open(f, "rb") as fh:
                    out.append((fh.read(), os.path.basename(f)))
            return out
    raise ValueError("No bundled sample CT series found.")


# ------------------------- cache helpers -------------------------

def _purge_cache() -> None:
    now = time.time()
    stale = [k for k, v in _cache.items() if now - v["last_access"] > _CACHE_TTL_SEC]
    for k in stale:
        entry = _cache.pop(k, None)
        if entry:
            try:
                entry["rec"]._finalize_vtk_window()
            except Exception:
                pass
    # hard cap: drop the least-recently-used entries beyond the limit
    while len(_cache) > _MAX_CACHE_ENTRIES:
        oldest = min(_cache, key=lambda k: _cache[k]["last_access"])
        entry = _cache.pop(oldest, None)
        if entry:
            try:
                entry["rec"]._finalize_vtk_window()
            except Exception:
                pass


def _store_volume(vol, spacing, meta, warnings, rec) -> str:
    vid = "ct_" + uuid.uuid4().hex[:10]
    with _lock:
        _purge_cache()
        _cache[vid] = {
            "vol": vol,
            "spacing": spacing,
            "meta": meta,
            "warnings": warnings or [],
            "rec": rec,
            "last_access": time.time(),
        }
    return vid


def _get_volume(vid: str):
    with _lock:
        entry = _cache.get(vid)
        if entry is None:
            return None
        entry["last_access"] = time.time()
        return entry


# ------------------------- MPR volume (full FOV) -------------------------

def _build_mpr_volume(slices: np.ndarray, positions: np.ndarray,
                      spacing_xy: tuple[float, float]):
    """Uniform-z resample of the (already sorted, deduplicated) slice stack
    for full-FOV MPR planes. Gaps in the acquisition are rendered as air —
    never fabricated anatomy."""
    nz_src, ny, nx = slices.shape
    src = slices.astype(np.float32)
    zs = np.asarray(positions, dtype=np.float64)

    gaps = np.diff(zs)
    dz_acq = float(np.median(gaps)) if len(gaps) else 1.0
    if dz_acq <= 0:
        dz_acq = 1.0
    span = float(zs[-1] - zs[0])
    n_target = int(round(span / dz_acq)) + 1 if span > 0 else 1
    n_target = max(n_target, min(nz_src, 4))
    n_target = min(n_target, 256)  # memory cap for the resampled stack
    n_target = max(n_target, 4)

    warnings = []
    big_gaps = int((gaps > max(3.0 * dz_acq, 3.0)).sum())
    max_gap = float(gaps.max()) if len(gaps) else 0.0
    irregular = big_gaps > 0

    if irregular or n_target != nz_src:
        z_grid = np.linspace(zs[0], zs[-1], n_target)
        dz = float(z_grid[1] - z_grid[0]) if n_target > 1 else dz_acq
        pos = np.searchsorted(zs, z_grid)
        pos_l = np.clip(pos - 1, 0, nz_src - 1)
        pos_r = np.clip(pos, 0, nz_src - 1)
        z_l, z_r = zs[pos_l], zs[pos_r]
        denom = np.maximum(z_r - z_l, 1e-9)
        t = np.clip((z_grid - z_l) / denom, 0.0, 1.0).astype(np.float32)
        # grid points inside a large acquisition gap get AIR, not fabricated
        # interpolated anatomy (honest empty space)
        gap = (z_r - z_l) > max(12.0, 5.0 * dz_acq)
        vol = np.empty((n_target, ny, nx), dtype=np.float32)
        CH = 32
        for i0 in range(0, n_target, CH):
            i1 = min(i0 + CH, n_target)
            left = src[pos_l[i0:i1]]
            right = src[pos_r[i0:i1]]
            tt = t[i0:i1][:, None, None]
            out = left + (right - left) * tt
            out[gap[i0:i1]] = -1024.0
            vol[i0:i1] = out
        if irregular:
            warnings.append(
                f"irregular slice spacing — {big_gaps} acquisition gap(s) up "
                f"to {max_gap:.1f} mm filled with air on a uniform "
                f"{dz:.2f} mm z-grid (no data acquired there)"
            )
    else:
        vol = src
        dz = dz_acq

    spacing = (abs(dz), float(spacing_xy[0]), float(spacing_xy[1]))

    # reject obvious non-CT stacks (no HU-like range at all)
    lo, hi = float(vol.min()), float(vol.max())
    if hi - lo < 40:
        raise ValueError("Pixel value range too narrow for CT HU data.")

    if nz_src < 16:
        warnings.append(f"thin series ({nz_src} slices) — VR quality limited")

    return vol, spacing, warnings


def _window_u8(arr: np.ndarray, window: str) -> np.ndarray:
    wc, ww = WINDOWS.get(window, WINDOWS["soft"])
    lo, hi = wc - ww / 2.0, wc + ww / 2.0
    w = np.clip(arr, lo, hi)
    w = (w - lo) / (hi - lo + 1e-8)
    return (w * 255.0).round().astype(np.uint8)


def _aspect_resize(img_u8: np.ndarray, sp_row: float, sp_col: float, max_px: int = 512):
    """Resize a 2-D slice so pixels are physically square, filling up to
    max_px on the longer physical axis (upscaling allowed so thin strips
    like sparse coronals still display at a usable size)."""
    import cv2

    h, w = img_u8.shape[:2]
    phys_h, phys_w = h * sp_row, w * sp_col
    if phys_h <= 0 or phys_w <= 0:
        return img_u8
    scale = max_px / max(phys_h, phys_w)
    scale = min(scale, 12.0)  # never blow a tiny image up more than 12x
    out_h = max(1, int(round(phys_h * scale)))
    out_w = max(1, int(round(phys_w * scale)))
    if (out_h, out_w) == (h, w):
        return img_u8
    interp = cv2.INTER_AREA if out_h * out_w < h * w else cv2.INTER_CUBIC
    return cv2.resize(img_u8, (out_w, out_h), interpolation=interp)


def render_slice(vol: np.ndarray, spacing: tuple[float, float, float], plane: str,
                 index: int, window: str, max_px: int = 512) -> str:
    """MPR slice as PNG data URL with physical aspect correction.

    plane: 'axial' | 'coronal' | 'sagittal'; index is 1-based.
    """
    import cv2

    dz, dy, dx = spacing
    nz, ny, nx = vol.shape
    plane = plane.lower()
    if plane == "axial":
        i = min(max(index, 1), nz)
        img = _window_u8(vol[i - 1], window)
        sp_row, sp_col = dy, dx
    elif plane == "coronal":
        i = min(max(index, 1), ny)
        img = _window_u8(vol[:, i - 1, :], window)  # (nz, nx)
        sp_row, sp_col = dz, dx
    elif plane == "sagittal":
        i = min(max(index, 1), nx)
        img = _window_u8(vol[:, :, i - 1], window)  # (nz, ny)
        sp_row, sp_col = dz, dy
    else:
        raise ValueError(f"unknown plane {plane!r}")

    if abs(sp_row - sp_col) > 1e-6:
        img = _aspect_resize(img, sp_row, sp_col, max_px)
    elif max(img.shape) > max_px:
        sc = max_px / max(img.shape)
        img = cv2.resize(
            img, (int(img.shape[1] * sc), int(img.shape[0] * sc)),
            interpolation=cv2.INTER_AREA,
        )
    return arr_to_png_b64(img)


# ------------------------- gold 3D rendering -------------------------

def _bgr_png_url(bgr: np.ndarray) -> str:
    import base64

    import cv2
    ok, buf = cv2.imencode(".png", cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    if not ok:
        raise RuntimeError("gold render PNG encode failed")
    return "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def _resize_bgr(bgr: np.ndarray, out_px: int) -> np.ndarray:
    import cv2
    if max(bgr.shape[:2]) == out_px:
        return bgr
    sc = out_px / max(bgr.shape[:2])
    return cv2.resize(bgr, (int(bgr.shape[1] * sc), int(bgr.shape[0] * sc)),
                      interpolation=cv2.INTER_AREA)


def render_vr_view(volume_id: str, preset: str = "BONE_TRAUMA",
                   angle: float = 0.0, elevation: float = 10.0, zoom: float = 1.0,
                   out_px: int = DEFAULT_OUTPUT_PX) -> dict:
    """Gold 3D render at an arbitrary spherical-orbit position.

    angle: 0 = AP (anterior), 90 = left lateral, 180 = posterior.
    elevation: camera height in degrees (10 = the classic studio look).
    zoom: optical zoom (1.0 = the old fixed 100% scale)."""
    entry = _get_volume(volume_id)
    if entry is None:
        raise KeyError("volume not found or expired — reload the series")
    rec: Boali3DReconstructor = entry["rec"]
    preset_key = _norm_preset(preset)
    angle = float(np.clip(float(angle), -360.0, 360.0))
    elevation = float(np.clip(float(elevation), -30.0, 60.0))
    zoom = float(np.clip(float(zoom or 1.0), 0.5, 2.5))
    out_px = int(np.clip(int(out_px), 256, 768))
    bgr = rec.render_shaded_view(angle_deg=angle, elevation_deg=elevation,
                                 zoom=zoom, preset_key=preset_key)
    return {
        "volume_id": volume_id,
        "preset": preset_key,
        "angle": angle,
        "elevation": elevation,
        "zoom": zoom,
        "output_px": out_px,
        "backend": rec._last_backend,
        "image": _bgr_png_url(_resize_bgr(bgr, out_px)),
    }


def render_vr_preset(volume_id: str, preset: str = "bone", out_px: int = 384) -> dict:
    """Back-compat: re-render at the default AP view for the given preset."""
    r = render_vr_view(volume_id, preset, 0.0, 10.0, 1.0, out_px)
    return {"volume_id": r["volume_id"], "preset": r["preset"], "image": r["image"]}


def render_cine_gif_bytes(volume_id: str, preset: str = "BONE_TRAUMA",
                          frames: int = 16, out_px: int = 448,
                          elevation: float = 10.0) -> bytes:
    """360-degree rotating cine as an animated GIF (in-memory)."""
    entry = _get_volume(volume_id)
    if entry is None:
        raise KeyError("volume not found or expired — reload the series")
    rec: Boali3DReconstructor = entry["rec"]
    preset_key = _norm_preset(preset)
    frames = int(np.clip(int(frames), 6, 36))
    out_px = int(np.clip(int(out_px), 256, 640))

    bgr_frames = rec.render_cine_frames(num_frames=frames, preset_key=preset_key,
                                        elevation_deg=float(elevation))
    from PIL import Image

    imgs = [
        Image.fromarray(cv2_rgb(_resize_bgr(f, out_px)))
        for f in bgr_frames
    ]
    bio = io.BytesIO()
    imgs[0].save(
        bio, format="GIF", save_all=True, append_images=imgs[1:],
        duration=110, loop=0, optimize=True,
    )
    return bio.getvalue()


def cv2_rgb(bgr: np.ndarray) -> np.ndarray:
    import cv2
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def export_stl_bytes(volume_id: str, preset: str = "BONE_TRAUMA") -> bytes:
    """Bone surface model as binary STL (real mm, patient LPS coords)."""
    entry = _get_volume(volume_id)
    if entry is None:
        raise KeyError("volume not found or expired — reload the series")
    rec: Boali3DReconstructor = entry["rec"]
    return rec.build_stl_bytes(_norm_preset(preset))


# ------------------------- structured report -------------------------

def _build_report(meta: dict, stats: dict, warnings: list[str],
                  used_sample: bool, preset: str, backend: str) -> dict:
    """Detailed bilingual (en/fa) volume report — measured values only."""
    sp = stats.get("spacing_mm", [0, 0, 0])
    rsp = meta.get("render_spacing_mm", [0, 0, 0])
    dim = (f"{stats.get('slices', 0)} slices × {meta.get('rows', '?')}×"
           f"{meta.get('cols', '?')} px, spacing {sp[0]:.2f}×{sp[1]:.2f}×"
           f"{sp[2]:.2f} mm")
    name = meta.get("patient_name") or "sample series"
    warn_en = "; ".join(warnings) if warnings else "none"
    warn_fa = ("؛ ".join(warnings) if warnings else "هیچ")

    def sec(i, t_en, t_fa, b_en, b_fa):
        return {"id": i, "title_en": t_en, "title_fa": t_fa,
                "body_en": b_en, "body_fa": b_fa}

    return {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sections": [
            sec("technique", "Technique", "تکنیک",
                f"3D CT reconstruction from a DICOM series — {name}. {dim}. "
                "Source: "
                + ("bundled sample series." if used_sample else
                   f"{meta.get('slice_count_acquired', '?')} uploaded slices. "
                   "Series grouped by SeriesInstanceUID, localizers excluded, "
                   "slices sorted by true position (ImagePositionPatient · normal); "
                   f"gantry tilt corrected ({meta.get('gantry_tilt_deg', 0):.2f}°)."),
                f"بازسازی سه‌بعدی CT از سری DICOM — {name}. {dim}. منبع: "
                + ("سری نمونه داخلی." if used_sample else
                   f"{meta.get('slice_count_acquired', '?')} برش بارگذاری‌شده. "
                   "گروه‌بندی سری بر اساس SeriesInstanceUID، حذف لوکالایزرها، مرتب‌سازی "
                   "برش‌ها بر اساس موقعیت واقعی؛ اصلاح شیب گانتری "
                   f"({meta.get('gantry_tilt_deg', 0):.2f}°).")),
            sec("reconstruction", "Reconstruction Pipeline", "پایپ‌لاین بازسازی",
                f"Boali gold engine v3.1.0: orthogonal LPS affine resampling into "
                f"cubic render voxels ({rsp[0]:.2f}×{rsp[1]:.2f}×{rsp[2]:.2f} mm), "
                f"smart bone isolation with scanner-table and plaster-cast removal "
                f"(cortex fully preserved), body-volume {stats.get('body_volume_ml', 0)} ml, "
                f"bone-volume {stats.get('bone_volume_ml', 0)} ml (>150 HU), HU range "
                f"{stats.get('hu_min', 0)} … {stats.get('hu_max', 0)}. "
                f"Render backend: {backend}. Acquisition warnings: {warn_en}.",
                f"موتور طلایی بوعلی v3.1.0: بازنمونه‌برداری آفاین متعامد LPS به ووکسل‌های "
                f"مکعبی ({rsp[0]:.2f}×{rsp[1]:.2f}×{rsp[2]:.2f} میلی‌متر)، استخراج هوشمند "
                f"استخوان با حذف تخت اسکنر و آتل گچی (حفظ ۱۰۰٪ قشر)، حجم بدن "
                f"{stats.get('body_volume_ml', 0)} میلی‌لیتر، حجم استخوان "
                f"{stats.get('bone_volume_ml', 0)} میلی‌لیتر (بالای ۱۵۰HU)، بازه HU "
                f"{stats.get('hu_min', 0)} تا {stats.get('hu_max', 0)}. موتور رندر: "
                f"{backend}. هشدارهای اکتساب: {warn_fa}."),
            sec("outputs", "Rendered Outputs", "خروجی‌های رندرشده",
                f"Interactive 360° orbit rendering at any angle/elevation/zoom with "
                f"the '{preset}' clinical preset, 8 multi-organ presets, rotating "
                f"360° cine (GIF), real-millimeter STL bone model export, interactive "
                f"MPR (axial/coronal/sagittal in lung/soft/bone windows) and the "
                f"full-resolution ZIP bundle.",
                f"رندر مداری تعاملی ۳۶۰ درجه در هر زاویه/ارتفاع/بزرگ‌نمایی با پریست بالینی "
                f"'{preset}'، هشت پریست چندارگانی، فیلم چرخشی ۳۶۰ درجه (GIF)، خروجی STL "
                f"استخوان با ابعاد واقعی، MPR تعاملی (اگزیال/کرونال/ساجیتال) و بسته ZIP "
                f"با کیفیت کامل."),
            sec("limitations", "Limitations", "محدودیت‌ها",
                "Visualization and geometric reconstruction only — no diagnostic "
                "inference is performed on the volume. Gaps in the acquired series "
                "are rendered as air, never interpolated anatomy. A licensed "
                "radiologist must review all reconstructed images.",
                "صرفاً نمایش‌سازی و بازسازی هندسی — هیچ استنتاج تشخیصی روی حجم انجام "
                "نمی‌شود. شکاف‌های سری اکتسابی به‌صورت هوا رندر می‌شوند، هرگز آناتومی "
                "جعل‌شده نیست. بررسی تصاویر توسط رادیولوژیست الزامی است."),
        ],
        "disclaimer_en": (
            "Research/education visualization. A licensed radiologist must "
            "review all reconstructed images before clinical use."
        ),
        "disclaimer_fa": (
            "نمایش‌سازی برای پژوهش/آموزش. بررسی همه تصاویر بازسازی‌شده "
            "توسط رادیولوژیست پیش از استفاده بالینی الزامی است."
        ),
    }


# ------------------------- ZIP export -------------------------

def export_zip(volume_id: str, preset: str = "bone") -> bytes:
    """Full-resolution output bundle for a cached volume: the four gold VR
    key views (AP/oblique/lateral/posterior), the STL bone model, a 360°
    cine GIF, the three MPR center slices in all windows, an axial montage,
    volume-stats.json and a bilingual report."""
    entry = _get_volume(volume_id)
    if entry is None:
        raise KeyError("volume not found or expired — reload the series")
    vol, spacing, meta = entry["vol"], entry["spacing"], entry["meta"]
    rec: Boali3DReconstructor = entry["rec"]
    nz, ny, nx = vol.shape
    preset_key = _norm_preset(preset)

    body_mask = vol > -300
    vox_ml = (spacing[0] * spacing[1] * spacing[2]) / 1000.0
    rvox_ml = 1.0
    if rec.spacing:
        rvox_ml = (rec.spacing[0] * rec.spacing[1] * rec.spacing[2]) / 1000.0
    bone_ml = 0.0
    if rec.volume_hu is not None:
        bone_ml = float((rec.volume_hu > 150).sum()) * rvox_ml
    stats = {
        "slices": int(nz),
        "voxels": int(vol.size),
        "hu_min": round(float(vol.min()), 1),
        "hu_max": round(float(vol.max()), 1),
        "hu_mean": round(float(vol.mean()), 1),
        "body_volume_ml": round(float(body_mask.sum() * vox_ml), 1),
        "bone_volume_ml": round(bone_ml, 1),
        "spacing_mm": [round(s, 3) for s in spacing],
    }

    import cv2

    def png_bytes(data_url: str) -> bytes:
        import base64
        return base64.b64decode(data_url.split(",", 1)[1])

    def jpg_bytes(bgr: np.ndarray, q: int = 92) -> bytes:
        ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), q])
        if not ok:
            raise RuntimeError("JPEG encode failed")
        return buf.tobytes()

    files: list[tuple[str, bytes]] = []

    # 1) gold VR key views — AP / oblique / lateral / posterior
    for label, bgr in rec.render_orthogonal_snapshots(preset_key).items():
        files.append((f"VR-3D-{label}.jpg", jpg_bytes(bgr)))

    # 2) real-millimeter STL bone model
    try:
        files.append(("bone-model.stl", rec.build_stl_bytes(preset_key)))
    except Exception as e:  # mesh extraction is best-effort in the bundle
        files.append(("bone-model-ERROR.txt",
                      f"STL export failed: {e}".encode("utf-8")))

    # 3) 360-degree cine GIF
    try:
        files.append(("cine-360.gif",
                      render_cine_gif_bytes(volume_id, preset_key, frames=12, out_px=420)))
    except Exception as e:
        files.append(("cine-360-ERROR.txt",
                      f"cine render failed: {e}".encode("utf-8")))

    # 4) MPR center slices — three planes × three windows, 1024 px
    for plane, count in (("axial", nz), ("coronal", ny), ("sagittal", nx)):
        for window in ("lung", "soft", "bone"):
            img = render_slice(vol, spacing, plane, count // 2 + 1, window,
                               max_px=1024)
            files.append((f"MPR-{plane}-center-{window}.png", png_bytes(img)))

    # 5) axial montage (12 evenly spaced, lung window)
    n_prev = min(12, nz)
    idxs = [int(round((i + 1) * nz / n_prev)) for i in range(n_prev)]
    tiles = [
        cv2.imdecode(
            np.frombuffer(png_bytes(
                render_slice(vol, spacing, "axial", i, "lung", max_px=320)
            ), np.uint8), cv2.IMREAD_COLOR)
        for i in idxs
    ]
    th, tw = tiles[0].shape[:2]
    cols = 4
    rows = (len(tiles) + cols - 1) // cols
    canvas = np.zeros((rows * th, cols * tw, 3), dtype=np.uint8)
    for k, tile in enumerate(tiles):
        r, c = divmod(k, cols)
        h, w = tile.shape[:2]
        canvas[r * th:r * th + h, c * tw:c * tw + w] = tile
    ok, buf = cv2.imencode(".png", canvas)
    if ok:
        files.append(("axial-montage-12.png", buf.tobytes()))

    # 6) machine-readable stats
    files.append(("volume-stats.json", json.dumps(
        {"volume_id": volume_id, "meta": meta, "stats": stats,
         "preset": preset_key, "backend": rec._last_backend,
         "warnings": entry.get("warnings", [])},
        indent=2, default=str).encode("utf-8")))

    # 7) human-readable text report (bilingual)
    rep = _build_report(meta, stats, entry.get("warnings", []),
                        bool(meta.get("used_sample", False)), preset_key,
                        rec._last_backend)
    lines = ["BOALI 3D CT STUDIO — GOLD v3.1.0 OUTPUT REPORT", "=" * 52, ""]
    for s in rep["sections"]:
        lines += [s["title_en"], "-" * len(s["title_en"]), s["body_en"], ""]
    lines += ["پایپ‌لاین بازسازی (فارسی)", "-" * 20,
              rep["sections"][1]["body_fa"], ""]
    lines += [rep["disclaimer_en"], rep["disclaimer_fa"]]
    files.append(("report.txt", "\n".join(lines).encode("utf-8")))

    # pack
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files:
            zf.writestr(name, data)
    return bio.getvalue()


# ------------------------- main entry -------------------------

def analyze(file_entries: list[tuple[bytes, str]] | None,
            preset: str = "bone",
            axial_previews: int = 12) -> dict:
    t0 = time.time()
    used_sample = False
    if not file_entries:
        file_entries = _load_sample_entries()
        used_sample = True

    preset_key = _norm_preset(preset)

    # ---- gold pipeline: series grouping + LPS bone volume ----
    rec = Boali3DReconstructor(output_size=(DEFAULT_OUTPUT_PX, DEFAULT_OUTPUT_PX))
    rec.load_series_from_entries(file_entries)

    # ---- full-FOV MPR volume from the SAME parse ----
    stack = rec.last_stack
    if stack is None:
        raise RuntimeError("series parsed but no slice stack was produced")
    slices, positions, spacing_xy, _iop = stack
    rec.last_stack = None  # free the raw stack immediately
    vol, spacing, mpr_warnings = _build_mpr_volume(slices, positions, spacing_xy)

    warnings = list(mpr_warnings)
    gm = rec.metadata
    if gm.get("SeriesUIDMerged"):
        warnings.append("series UIDs were per-slice (broken exporter) — "
                        "slices merged into one series by raster geometry")
    if gm.get("PlainImages"):
        warnings.append("plain images (no DICOM headers) — HU values are "
                        "synthesized for display only")
    if len(rec.series_info) > 1:
        warnings.append(f"{len(rec.series_info)} series detected — the largest "
                        f"({gm.get('SliceCount', '?')} slices) was reconstructed")

    meta = {
        "patient_name": (gm.get("PatientName") or "").strip() or None,
        "patient_id": str(gm.get("PatientID", "")).strip() or None,
        "study_desc": (gm.get("StudyDescription") or "").strip() or None,
        "series_desc": (gm.get("SeriesDescription") or "").strip() or None,
        "modality": (gm.get("Modality") or "CT").strip().upper(),
        "kvp": str(gm.get("KVP", "")).strip() or None,
        "slice_count_acquired": int(gm.get("SliceCount", len(slices))),
        "slice_count": int(vol.shape[0]),
        "rows": int(gm.get("Rows", vol.shape[1])),
        "cols": int(gm.get("Columns", vol.shape[2])),
        "spacing_mm": [round(s, 3) for s in spacing],
        "render_spacing_mm": [round(s, 3) for s in rec.spacing],
        "gantry_tilt_deg": round(float(rec.gantry_tilt), 2),
        "render_shape": [int(v) for v in rec.volume.shape] if rec.volume is not None else None,
        "series_count": len(rec.series_info),
        "used_sample": used_sample,
    }

    vid = _store_volume(vol, spacing, meta, warnings, rec)
    nz, ny, nx = vol.shape

    # axial previews (lung window, evenly spaced)
    n_prev = min(axial_previews, nz)
    idxs = [int(round((i + 1) * nz / n_prev)) for i in range(n_prev)]
    previews = [render_slice(vol, spacing, "axial", i, AXIAL_PREVIEW_WINDOW, max_px=384)
                for i in idxs]

    # representative coronal / sagittal centers
    coronal = render_slice(vol, spacing, "coronal", ny // 2 + 1, "soft", max_px=512)
    sagittal = render_slice(vol, spacing, "sagittal", nx // 2 + 1, "soft", max_px=512)

    # initial gold 3D view (AP, classic 10° studio elevation)
    vr = render_vr_view(vid, preset_key, 0.0, 10.0, 1.0, DEFAULT_OUTPUT_PX)

    body_mask = vol > -300
    vox_ml = (spacing[0] * spacing[1] * spacing[2]) / 1000.0
    rvox_ml = ((rec.spacing[0] * rec.spacing[1] * rec.spacing[2]) / 1000.0
               if rec.spacing else 0.0)
    bone_ml = float((rec.volume_hu > 150).sum()) * rvox_ml if rec.volume_hu is not None else 0.0
    dt_ms = (time.time() - t0) * 1000

    stats = {
        "slices": int(nz),
        "voxels": int(vol.size),
        "hu_min": round(float(vol.min()), 1),
        "hu_max": round(float(vol.max()), 1),
        "hu_mean": round(float(vol.mean()), 1),
        "body_volume_ml": round(float(body_mask.sum() * vox_ml), 1),
        "bone_volume_ml": round(bone_ml, 1),
        "spacing_mm": [round(s, 3) for s in spacing],
    }
    report = _build_report(meta, stats, warnings, used_sample, preset_key,
                           rec._last_backend)

    return {
        "engine": ENGINE_ID,
        "model_file": "Boali gold 3D v3.1.0 (VTK DVR / marching cubes)",
        "elapsed_ms": round(dt_ms),
        "source_size": [int(nx), int(ny), int(nz)],
        "volume_id": vid,
        "used_sample": used_sample,
        "preset": preset_key,
        "preset_list": preset_list(),
        "meta": meta,
        "stats": stats,
        "report": report,
        "planes": {
            "axial": {
                "count": int(nz),
                "window": AXIAL_PREVIEW_WINDOW,
                "preview_indices": idxs,
                "previews": previews,
            },
            "coronal": {"count": int(ny), "window": "soft", "center": coronal},
            "sagittal": {"count": int(nx), "window": "soft", "center": sagittal},
        },
        "vr": {
            "image": vr["image"],
            "preset": preset_key,
            "angle": vr["angle"],
            "elevation": vr["elevation"],
            "zoom": vr["zoom"],
            "backend": vr["backend"],
        },
        "warnings": warnings,
        "findings": [],
        "findings_count": 0,
        "source_ref": SOURCE_REF,
    }


def get_slice(volume_id: str, plane: str, index: int, window: str,
              max_px: int = 512) -> dict:
    entry = _get_volume(volume_id)
    if entry is None:
        raise KeyError("volume not found or expired — reload the series")
    vol = entry["vol"]
    spacing = entry["spacing"]
    nz, ny, nx = vol.shape
    plane = plane.lower()
    count = {"axial": nz, "coronal": ny, "sagittal": nx}[plane]
    img = render_slice(vol, spacing, plane, int(index), window, max_px=max_px)
    return {
        "volume_id": volume_id,
        "plane": plane,
        "index": int(index),
        "count": int(count),
        "window": window,
        "image": img,
    }
