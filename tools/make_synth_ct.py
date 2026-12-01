#!/usr/bin/env python3
"""Generate a contiguous SYNTHETIC chest CT series for the 3D studio demo.

The previously bundled sample ("patient11/SPC") is a sparse scout with
acquisition gaps up to 132 mm — honest to render, but fragmented-looking.
This script builds a clearly-labeled synthetic phantom with an intact
rib cage, spine, sternum, lungs, heart and soft-tissue wall on a
uniform 1.5 mm grid, so the MPR + volume-rendering pipeline can be
demonstrated end-to-end. No patient data. No fabrication at runtime —
the voxels are what they are: an openly synthetic phantom.

v2 — true 3D anatomy: every rib is a Bezier tube sweeping postero-
laterally to anterior (so axial slices show four oval cross-sections
like a real chest CT, not rings); individual vertebrae with discs,
pedicles, transverse + spinous processes; manubrium/sternum with
anterior bow; clavicles and scapulae; branching trachea; heart and
great vessels. Stamped once into a full 3D volume, then written as a
contiguous series.
"""

import os

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import CTImageStorage, ExplicitVRLittleEndian, generate_uid

OUT = os.path.join(os.path.dirname(__file__), "..", "mini-services",
                   "boali-engine", "samples", "CT-chest-synth")
NX = NY = 384
NZ = 176
SP = 0.9          # in-plane spacing mm
DZ = 1.5          # slice spacing mm
X0 = Y0 = NX // 2

AIR, LUNG, FAT, SOFT, MUSCLE, BLOOD, CART, MARROW, BONE = (
    -1000, -780, -90, 40, 55, 60, 90, 220, 1300)

# volume axes: iz (slice, z mm), iy (row, y mm), ix (col, x mm)
# DICOM LPS: +x patient left, +y patient posterior, +z toward head.
ZMM = (np.arange(NZ) - NZ / 2) * DZ
YMM = (np.arange(NY) - NY / 2) * SP
XMM = (np.arange(NX) - NX / 2) * SP


def taper(t: float) -> float:
    """thorax ellipse shrink factor towards the apex/diaphragm."""
    return 1.0 - 0.13 * t * t


def stamp_sphere(vol, cx, cy, cz, r, val, iz_range=None):
    """paint a sphere (mm coords, patient axes) into the volume."""
    i0, i1 = int((cz - r) / DZ + NZ / 2), int((cz + r) / DZ + NZ / 2 + 1)
    if iz_range is not None:
        i0, i1 = max(i0, iz_range[0]), min(i1, iz_range[1])
    i0, i1 = max(i0, 0), min(i1, NZ)
    if i0 >= i1:
        return
    j0, j1 = int((cy - r) / SP + NY / 2), int((cy + r) / SP + NY / 2 + 1)
    k0, k1 = int((cx - r) / SP + NX / 2), int((cx + r) / SP + NX / 2 + 1)
    j0, j1 = max(j0, 0), min(j1, NY)
    k0, k1 = max(k0, 0), min(k1, NX)
    if j0 >= j1 or k0 >= k1:
        return
    zz = ZMM[i0:i1, None, None]
    yy = YMM[None, j0:j1, None]
    xx = XMM[None, None, k0:k1]
    d2 = (xx - cx) ** 2 + (yy - cy) ** 2 + (zz - cz) ** 2
    sub = vol[i0:i1, j0:j1, k0:k1]
    sub[d2 <= r * r] = val
    vol[i0:i1, j0:j1, k0:k1] = sub


def stamp_rib(vol, p0, p1, p2, r_cort, n=340):
    """rib = quadratic Bezier tube: cortical shell + cancellous core."""
    ts = np.linspace(0.0, 1.0, n)
    for t in ts:
        o = (1 - t) ** 2
        b = 2 * (1 - t) * t
        c = t * t
        x = o * p0[0] + b * p1[0] + c * p2[0]
        y = o * p0[1] + b * p1[1] + c * p2[1]
        z = o * p0[2] + b * p1[2] + c * p2[2]
        stamp_sphere(vol, x, y, z, r_cort, BONE)
    for t in ts:
        o = (1 - t) ** 2
        b = 2 * (1 - t) * t
        c = t * t
        x = o * p0[0] + b * p1[0] + c * p2[0]
        y = o * p0[1] + b * p1[1] + c * p2[1]
        z = o * p0[2] + b * p1[2] + c * p2[2]
        stamp_sphere(vol, x, y, z, max(r_cort - 1.9, 0.8), MARROW)


def build_volume() -> np.ndarray:
    vol = np.full((NZ, NY, NX), AIR, dtype=np.int16)

    # ---------------- thorax wall (tapered ellipse, per-slice) ----------
    for iz in range(NZ):
        z = ZMM[iz]
        t = z / (NZ / 2 * DZ)
        a = 150 * taper(t)
        b = 102 * taper(t)
        yy, xx = np.mgrid[0:NY, 0:NX]
        cxm, cym = 0.0, 6.0 * t
        r = ((xx - X0 - cxm / SP) / (a / SP)) ** 2 + \
            ((yy - Y0 - cym / SP) / (b / SP)) ** 2
        wall = r <= 1.0
        sl = vol[iz]
        sl[wall] = MUSCLE
        sl[wall & (r > 0.84)] = FAT
        vol[iz] = sl

    # ---------------- lungs (two 3D ellipsoids) -------------------------
    yy, xx = np.mgrid[0:NY, 0:NX]
    for sgn in (-1, 1):
        cx = sgn * 62
        lung = np.zeros((NZ, NY, NX), bool)
        for iz in range(NZ):
            z = ZMM[iz]
            t = z / (NZ / 2 * DZ)
            ax, ay = 52 * (1 - 0.28 * t * t), 68 * (1 - 0.24 * t * t)
            az = 108
            if abs(z) < az:
                rz = 1 - (z / az) ** 2
                m = (((xx - X0 - cx / SP) / (ax / SP)) ** 2 +
                     ((yy - Y0 - 4 / SP) / (ay / SP)) ** 2) <= 0.80 * rz
                lung[iz] = m
        # vessels: soft branching streaks confined to the medial lung
        medial = lung & (np.abs(xx - X0 - cx / SP) < (24 / SP))
        vess = medial & ((((xx - X0 - cx / SP) * 0.7 + (yy - Y0) * 1.1) % 26) < 4)
        vol[lung] = LUNG
        vol[vess] = BLOOD

    # ---------------- heart + great vessels ------------------------------
    stamp_ellipsoid(vol, -14, -6, -30, 44, 52, 58, BLOOD)
    stamp_ellipsoid(vol, -14, -2, 18, 16, 16, 26, BLOOD)   # aortic arch
    stamp_ellipsoid(vol, -8, -8, 48, 12, 12, 30, BLOOD)    # ascending aorta

    # ---------------- spine: T1..L2 individual vertebrae ----------------
    vert_z0, vert_h, gap = 118.0, 17.0, 4.5
    k = 0
    while vert_z0 - k * (vert_h + gap) > -130:
        zc = vert_z0 - k * (vert_h + gap)
        if zc + vert_h / 2 < ZMM.min():
            break
        stamp_vertebra(vol, 0, 64, zc, vert_h, k)
        k += 1

    # ---------------- rib cage: 12 Bezier-tube rib pairs -----------------
    for rib in range(1, 13):
        zk = 82 - (rib - 1) * 15.0           # rib anchor height
        lat = 118 + 5.5 * rib - (0.32 * (rib - 7) ** 2 if rib > 7 else 0)
        lat = min(lat, 148)
        for sgn in (-1, 1):
            p0 = (sgn * 25, 58, zk + 2)                       # vertebral end
            p1 = (sgn * lat, 6, zk + 4)                       # lateral apex
            if rib <= 7:      # true ribs -> costal cartilage to sternum
                p2 = (sgn * 36, -74, zk - 22)
            elif rib <= 10:   # false ribs -> anterior free ends
                p2 = (sgn * 54, -44, zk - 18)
            else:             # floating ribs -> short posterior stubs
                p2 = (sgn * (lat * 0.55), 22, zk - 8)
            r_cort = 4.8 if rib <= 2 else (4.2 if rib >= 11 else 5.2)
            stamp_rib(vol, p0, p1, p2, r_cort)

    # ---------------- sternum: manubrium + body, anterior bow ------------
    for z in np.arange(-18, 88, 1.2):
        bow = 3.0 * np.sin((z + 18) / 106 * np.pi)
        w = 17 if z > 62 else 15
        stamp_box(vol, 0, -79 + bow, z, w, 7.5, 5.5, BONE)
        stamp_box(vol, 0, -79 + bow, z, w - 3.5, 5.0, 3.0, MARROW)

    # ---------------- clavicles -----------------------------------------
    for sgn in (-1, 1):
        p0 = (sgn * 16, -70, 86)
        p1 = (sgn * 78, -56, 89)
        p2 = (sgn * 132, -34, 90)
        stamp_rib(vol, p0, p1, p2, 4.0, n=220)

    # ---------------- scapulae (thin flat plates, postero-lateral) --------
    for sgn in (-1, 1):
        for z in np.arange(4, 86, 1.5):
            # plate tilts: superior-medial to inferior-lateral, like a real scapula
            yy = 44 - 0.12 * z
            xx = sgn * (108 + 0.16 * z)
            stamp_box(vol, xx, yy, z, 21, 4.0, 6.5, BONE)
            stamp_box(vol, xx, yy, z, 15, 1.5, 4.0, MARROW)
        # glenoid + acromion stub
        stamp_sphere(vol, sgn * 124, 18, 66, 8.0, BONE)
        stamp_sphere(vol, sgn * 96, -60, 84, 7.0, BONE)

    # ---------------- trachea + main bronchi -----------------------------
    for z in np.arange(34, 126, 1.0):
        stamp_sphere(vol, 0, 4, z, 10.0, AIR)
    for sgn in (-1, 1):
        for t in np.linspace(0, 1, 60):
            stamp_sphere(vol, sgn * 20 * t, 6, 36 - 14 * t, 6.5, AIR)

    # ---------------- acquisition table ----------------------------------
    for iz in range(NZ):
        sl = vol[iz]
        yy, xx = np.mgrid[0:NY, 0:NX]
        sl[(yy > NY - 24) & (np.abs(xx - X0) < 195)] = 420
        vol[iz] = sl

    # ---------------- gentle scanner noise --------------------------------
    rng = np.random.default_rng(42)
    vol = vol + rng.normal(0, 9, vol.shape).astype(np.int16)
    return vol


def stamp_ellipsoid(vol, cx, cy, cz, rx, ry, rz, val):
    i0, i1 = max(int((cz - rz) / DZ + NZ / 2), 0), min(int((cz + rz) / DZ + NZ / 2 + 1), NZ)
    j0, j1 = max(int((cy - ry) / SP + NY / 2), 0), min(int((cy + ry) / SP + NY / 2 + 1), NY)
    k0, k1 = max(int((cx - rx) / SP + NX / 2), 0), min(int((cx + rx) / SP + NX / 2 + 1), NX)
    if i0 >= i1 or j0 >= j1 or k0 >= k1:
        return
    zz = ZMM[i0:i1, None, None]
    yy = YMM[None, j0:j1, None]
    xx = XMM[None, None, k0:k1]
    d = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 + ((zz - cz) / rz) ** 2
    sub = vol[i0:i1, j0:j1, k0:k1]
    sub[d <= 1.0] = val
    vol[i0:i1, j0:j1, k0:k1] = sub


def stamp_box(vol, cx, cy, cz, half_w, half_t, half_h, val):
    """axis-aligned box centered at (cx, cy, cz) mm; x half-width,
    y half-thickness (ap), z half-height."""
    i0, i1 = max(int((cz - half_h) / DZ + NZ / 2), 0), min(int((cz + half_h) / DZ + NZ / 2 + 1), NZ)
    j0, j1 = max(int((cy - half_t) / SP + NY / 2), 0), min(int((cy + half_t) / SP + NY / 2 + 1), NY)
    k0, k1 = max(int((cx - half_w) / SP + NX / 2), 0), min(int((cx + half_w) / SP + NX / 2 + 1), NX)
    if i0 >= i1 or j0 >= j1 or k0 >= k1:
        return
    vol[i0:i1, j0:j1, k0:k1] = val


def stamp_vertebra(vol, cx, cy, cz, h, idx):
    """one thoracic-style vertebra: body + pedicles + transverse +
    spinous processes + cancellous core. Disc space below stays soft."""
    rx, ry = 23, 17
    # cortical body shell + cancellous core (ellipsoid, z = disc-to-disc)
    stamp_ellipsoid(vol, cx, cy, cz, rx, ry, h / 2, BONE)
    stamp_ellipsoid(vol, cx, cy, cz, rx - 3.5, ry - 3.0, h / 2 - 2.2, MARROW)
    # pedicles: two short tubes to the lamina
    for sgn in (-1, 1):
        stamp_ellipsoid(vol, cx + sgn * 24, cy + 8, cz, 5.5, 7, h / 2 - 3, BONE)
    # transverse processes
    for sgn in (-1, 1):
        stamp_ellipsoid(vol, cx + sgn * 33, cy + 10, cz + 1, 9, 4.5, 3.5, BONE)
    # spinous process: sloping posterior spike
    for t in np.linspace(0, 1, 14):
        stamp_sphere(vol, cx, cy + 14 + 26 * t, cz - 6 * t, 3.2, BONE)
    # vertebral canal (air/spinal fluid) inside the arch
    stamp_ellipsoid(vol, cx, cy + 16, cz, 7, 6, h / 2 - 4, SOFT)
    # disc below the body
    stamp_ellipsoid(vol, cx, cy, cz - h / 2 - 2.5, rx - 4, ry - 3, 2.0, CART)


def write_series(vol: np.ndarray):
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        if f.endswith(".dcm"):
            os.remove(os.path.join(OUT, f))
    # ONE study + ONE series for the whole stack (correct DICOM semantics —
    # per-slice SeriesInstanceUIDs broke the gold loader's series grouping)
    study_uid = generate_uid()
    series_uid = generate_uid()
    for iz in range(NZ):
        ds = Dataset()
        ds.file_meta = FileMetaDataset()
        ds.file_meta.MediaStorageSOPClassUID = CTImageStorage
        ds.file_meta.MediaStorageSOPInstanceUID = generate_uid()
        ds.file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
        ds.SOPClassUID = CTImageStorage
        ds.SOPInstanceUID = ds.file_meta.MediaStorageSOPInstanceUID
        ds.StudyInstanceUID = study_uid
        ds.SeriesInstanceUID = series_uid
        ds.Modality = "CT"
        ds.PatientName = "SYNTHETIC^PHANTOM"
        ds.PatientID = "SYNTH-0001"
        ds.PatientBirthDate = ""
        ds.PatientSex = "O"
        ds.StudyDate = "20260101"
        ds.SeriesDescription = "Synthetic chest phantom v2 (contiguous, demo)"
        ds.Manufacturer = "Boali Demo Generator"
        ds.Rows = NY
        ds.Columns = NX
        ds.PixelSpacing = [SP, SP]
        ds.SliceThickness = DZ
        ds.ImagePositionPatient = [-(NX / 2) * SP, -(NY / 2) * SP, iz * DZ]
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.RescaleIntercept = 0
        ds.RescaleSlope = 1
        ds.InstanceNumber = iz + 1
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.PixelRepresentation = 1
        ds.PixelData = np.ascontiguousarray(vol[iz]).tobytes()
        ds.save_as(os.path.join(OUT, f"{iz:04d}.dcm"), enforce_file_format=True)
    print(f"wrote {NZ} slices to {os.path.abspath(OUT)}")


if __name__ == "__main__":
    write_series(build_volume())
