"use client";

/* ------------------------------------------------------------------ */
/*  3D CT Studio — Boali GOLD engine v3.1.0.                            */
/*                                                                    */
/*  The complete 3D bone-construction module from the author's         */
/*  desktop suite (boali-radiology-suite v3.1.0), now live in the      */
/*  web workstation:                                                  */
/*                                                                    */
/*    • 8 multi-organ clinical presets (ortho trauma, dorsal foot,     */
/*      ghosting skin, craniofacial, ribcage, spine, pelvis, CTA-MIP)  */
/*    • 360-degree spherical orbit: angle + elevation + optical zoom   */
/*    • rotating 360° cine (animated GIF)                              */
/*    • real-millimeter STL bone model download                        */
/*    • interactive MPR (axial/coronal/sagittal, 3 windows)            */
/*    • full-resolution ZIP bundle + bilingual structured report       */
/*                                                                    */
/*  Every image is computed from the real DICOM voxel data by the      */
/*  engine service (VTK ray-casting or marching-cubes painter — the   */
/*  active backend is reported with every frame, never fabricated).    */
/* ------------------------------------------------------------------ */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Boxes,
  Box,
  Download,
  Expand,
  FileText,
  Film,
  Loader2,
  Pause,
  X,
  ZoomIn,
} from "lucide-react";
import {
  ct3dExportUrl,
  ct3dStlUrl,
  fetchCt3dCineUrl,
  fetchCt3dSlice,
  fetchCt3dView,
  type Ct3dPlane,
  type Ct3dPresetInfo,
  type Ct3dResult,
} from "@/lib/boali-engine";
import { EngineReportView } from "./engine-report-view";

const PLANES: { id: Ct3dPlane; label: string }[] = [
  { id: "axial", label: "Axial" },
  { id: "coronal", label: "Coronal" },
  { id: "sagittal", label: "Sagittal" },
];

const WINDOWS: { id: string; label: string }[] = [
  { id: "lung", label: "Lung" },
  { id: "soft", label: "Soft" },
  { id: "bone", label: "Bone" },
];

/** Fallback registry when the engine result predates preset_list. */
const PRESET_FALLBACK: Ct3dPresetInfo[] = [
  { id: "BONE_TRAUMA", title_fa: "استخوان و تروما", title_en: "Bone & Trauma", description: "", mode: "dvr", hu_threshold: 92, mesh_hu: 220 },
  { id: "FOOT_DORSAL", title_fa: "نمای روی پا", title_en: "Dorsal Foot", description: "", mode: "dvr", hu_threshold: 72, mesh_hu: 200 },
  { id: "BONE_TRANSPARENT_SKIN", title_fa: "استخوان با پوست شفاف", title_en: "Ghosting Skin", description: "", mode: "dual_surface", hu_threshold: 92, mesh_hu: 220 },
  { id: "CRANIOFACIAL", title_fa: "جمجمه و صورت", title_en: "Craniofacial", description: "", mode: "dvr", hu_threshold: 105, mesh_hu: 220 },
  { id: "CHEST_RIBCAGE", title_fa: "قفسه سینه و دنده‌ها", title_en: "Thorax & Ribcage", description: "", mode: "dvr", hu_threshold: 95, mesh_hu: 200 },
  { id: "SPINE_VERTEBRAE", title_fa: "ستون فقرات", title_en: "Spine", description: "", mode: "dvr", hu_threshold: 100, mesh_hu: 180 },
  { id: "PELVIS_ACETABULUM", title_fa: "لگن و استابولوم", title_en: "Pelvis", description: "", mode: "dvr", hu_threshold: 90, mesh_hu: 200 },
  { id: "VASCULAR_CTA_MIP", title_fa: "آنژیوگرافی عروق MIP", title_en: "Vascular MIP", description: "", mode: "mip", hu_threshold: 115, mesh_hu: 200 },
];

const QUICK_VIEWS: { label: string; angle: number }[] = [
  { label: "AP", angle: 0 },
  { label: "Oblique", angle: 45 },
  { label: "Lateral", angle: 90 },
  { label: "Posterior", angle: 180 },
];

function directionOf(angle: number): string {
  const a = ((angle % 360) + 360) % 360;
  if (a < 25 || a > 335) return "AP";
  if (a < 75 || a > 285) return "Oblique";
  if (a < 115 || a > 245) return "Lateral";
  return "Posterior";
}

export function Ct3dStudioView({
  result,
  accent = "#a78bfa",
}: {
  result: Ct3dResult;
  accent?: string;
}) {
  const [view, setView] = useState<"mpr" | "vr">("vr");
  const [plane, setPlane] = useState<Ct3dPlane>("axial");
  const [window, setWindow] = useState<string>("lung");
  const [index, setIndex] = useState<number>(Math.floor(result.planes.axial.count / 2));
  const [sliceImg, setSliceImg] = useState<string | null>(null);
  const [sliceLoading, setSliceLoading] = useState(false);

  /* ---------- gold 3D state ---------- */
  const presets = result.preset_list?.length ? result.preset_list : PRESET_FALLBACK;
  const [vrPreset, setVrPreset] = useState<string>(result.vr.preset || "BONE_TRAUMA");
  const [angle, setAngle] = useState<number>(result.vr.angle ?? 0);
  const [elevation, setElevation] = useState<number>(result.vr.elevation ?? 10);
  const [zoom, setZoom] = useState<number>(result.vr.zoom ?? 1);
  const [vrImg, setVrImg] = useState<string>(result.vr.image);
  const [backend, setBackend] = useState<string | undefined>(result.vr.backend);
  const [vrLoading, setVrLoading] = useState(false);
  const [cineUrl, setCineUrl] = useState<string | null>(null);
  const [cineLoading, setCineLoading] = useState(false);

  const [lightbox, setLightbox] = useState<string | null>(null);
  const [showReport, setShowReport] = useState(false);
  const sliceGen = useRef(0);
  const viewGen = useRef(0);
  const firstView = useRef(true);

  const count = result.planes[plane].count;
  /* index clamped during render (plane switches reset it in the handler) */
  const clamped = Math.min(Math.max(index, 1), count);

  const selectPlane = useCallback(
    (p: Ct3dPlane) => {
      setPlane(p);
      setIndex(Math.floor(result.planes[p].count / 2));
    },
    [result.planes]
  );

  /* fetch the interactive slice (debounced, async state only) */
  useEffect(() => {
    const gen = ++sliceGen.current;
    const idx = Math.min(Math.max(index, 1), count);
    const t = setTimeout(async () => {
      setSliceLoading(true);
      const s = await fetchCt3dSlice(result.volume_id, plane, idx, window);
      if (gen !== sliceGen.current) return; /* stale response */
      if (s) setSliceImg(s.image);
      setSliceLoading(false);
    }, 120);
    return () => clearTimeout(t);
  }, [result.volume_id, plane, index, window, count]);

  /* gold 3D re-render — debounced; the mount render is already correct */
  useEffect(() => {
    if (firstView.current) {
      firstView.current = false;
      return;
    }
    const gen = ++viewGen.current;
    const t = setTimeout(async () => {
      setVrLoading(true);
      const v = await fetchCt3dView(result.volume_id, vrPreset, angle, elevation, zoom, 640);
      if (gen !== viewGen.current) return; /* stale response */
      if (v) {
        setVrImg(v.image);
        setBackend(v.backend);
      }
      setVrLoading(false);
    }, 280);
    return () => clearTimeout(t);
  }, [result.volume_id, vrPreset, angle, elevation, zoom]);

  /* ---------- 360° cine ---------- */
  const playCine = useCallback(async () => {
    if (cineLoading) return;
    setCineLoading(true);
    const url = await fetchCt3dCineUrl(result.volume_id, vrPreset, 16, 448, elevation);
    setCineLoading(false);
    if (url) {
      setCineUrl((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return url;
      });
    }
  }, [cineLoading, result.volume_id, vrPreset, elevation]);

  const stopCine = useCallback(() => {
    setCineUrl((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return null;
    });
  }, []);

  useEffect(
    () => () => {
      if (cineUrl) URL.revokeObjectURL(cineUrl);
    },
    [cineUrl]
  );

  const st = result.stats;
  const activePreset = presets.find((p) => p.id === vrPreset);

  const downloadZip = useCallback(() => {
    /* full bundle: 4 gold VR key views, bone STL, 360° cine GIF,
     * 9 MPR slices @1024px, axial montage, stats + bilingual report */
    const a = document.createElement("a");
    a.href = ct3dExportUrl(result.volume_id, vrPreset);
    a.download = `boali-ct3d-${result.volume_id}.zip`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }, [result.volume_id, vrPreset]);

  const downloadStl = useCallback(() => {
    const a = document.createElement("a");
    a.href = ct3dStlUrl(result.volume_id, vrPreset);
    a.download = `boali-bone-${result.volume_id}.stl`;
    document.body.appendChild(a);
    a.click();
    a.remove();
  }, [result.volume_id, vrPreset]);

  return (
    <div className="mt-3 space-y-2.5" aria-live="polite">
      {/* volume meta line */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10.5px] text-[#8fa3b8]">
        <span className="rounded-full bg-[#223046] px-2 py-0.5 text-[#7dd3fc]">
          {result.meta.patient_name || "sample series"} · {result.meta.series_desc || "CT"}
        </span>
        <span>
          {st.slices} slices ({result.meta.slice_count_acquired ?? st.slices} acquired)
        </span>
        <span>{(st.voxels / 1e6).toFixed(1)}M vox</span>
        {typeof st.bone_volume_ml === "number" && (
          <span className="text-[#d8c9a3]">bone {st.bone_volume_ml} ml</span>
        )}
        <span>
          render voxel {(result.meta.render_spacing_mm ?? [0, 0, 0]).join("×")} mm
        </span>
        {typeof result.meta.gantry_tilt_deg === "number" && result.meta.gantry_tilt_deg > 0.1 && (
          <span>gantry tilt {result.meta.gantry_tilt_deg}° corrected</span>
        )}
        {backend && (
          <span className="rounded-full border border-[#253548] px-2 py-0.5 text-[#9fb0c2]">
            {backend}
          </span>
        )}
      </div>

      {/* honest warnings (irregular spacing etc.) */}
      {result.warnings.length > 0 && (
        <div className="rounded-xl border border-[#facc15]/25 bg-[#facc15]/5 p-2">
          {result.warnings.map((w) => (
            <p key={w} className="text-[10px] leading-relaxed text-[#e3c76a]">
              ⚠ {w}
            </p>
          ))}
        </div>
      )}

      {/* view switch + output actions */}
      <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="3D view mode">
        <button
          type="button"
          role="tab"
          aria-selected={view === "vr"}
          onClick={() => setView("vr")}
          className={`flex h-7 items-center gap-1.5 rounded-full border px-3 text-[11px] font-medium transition-colors ${
            view === "vr"
              ? "border-[#a78bfa]/50 bg-[#241d3a] text-[#c4b5fd]"
              : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
          }`}
        >
          <Boxes className="h-3.5 w-3.5" aria-hidden="true" />
          3D Reconstruction
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={view === "mpr"}
          onClick={() => setView("mpr")}
          className={`flex h-7 items-center gap-1.5 rounded-full border px-3 text-[11px] font-medium transition-colors ${
            view === "mpr"
              ? "border-[#2dd4bf]/50 bg-[#16303c] text-[#7ee7f3]"
              : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
          }`}
        >
          <Box className="h-3.5 w-3.5" aria-hidden="true" />
          MPR planes
        </button>

        <span className="ml-auto flex items-center gap-1.5">
          {result.report && (
            <button
              type="button"
              onClick={() => setShowReport((v) => !v)}
              aria-pressed={showReport}
              className={`flex h-7 items-center gap-1.5 rounded-full border px-2.5 text-[10.5px] font-medium transition-colors ${
                showReport
                  ? "border-[#facc15]/40 bg-[#3a2a12] text-[#fbbf24]"
                  : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
              }`}
            >
              <FileText className="h-3 w-3" aria-hidden="true" />
              Report · گزارش
            </button>
          )}
          <button
            type="button"
            onClick={downloadStl}
            className="flex h-7 items-center gap-1.5 rounded-full border border-[#2dd4bf]/40 bg-[#0e2a3f] px-2.5 text-[10.5px] font-medium text-[#7ee7f3] transition-colors hover:brightness-125"
            title="Bone surface model — binary STL with real millimetre dimensions in patient coordinates (3D-print / surgery planning ready)"
          >
            <Download className="h-3 w-3" aria-hidden="true" />
            STL model
          </button>
          <button
            type="button"
            onClick={downloadZip}
            className="flex h-7 items-center gap-1.5 rounded-full bg-gradient-to-r from-[#a78bfa] to-[#8b5cf6] px-3 text-[10.5px] font-bold text-[#170f2b] transition-all hover:brightness-110 active:scale-[0.98]"
            title="Download the full-resolution bundle: 4 gold VR key views, bone STL, 360° cine GIF, 9 MPR slices (1024 px), axial montage, volume-stats.json and a bilingual report"
          >
            <Download className="h-3 w-3" aria-hidden="true" />
            Download output (ZIP)
          </button>
        </span>
      </div>

      {/* structured report (toggle) */}
      {showReport && result.report && (
        <EngineReportView report={result.report} accent={accent} />
      )}

      {view === "mpr" ? (
        <div className="rounded-xl border border-[#253548] bg-[#0f1823] p-2">
          {/* plane + window controls */}
          <div className="mb-2 flex flex-wrap items-center gap-1.5">
            {PLANES.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => selectPlane(p.id)}
                aria-pressed={plane === p.id}
                className={`h-7 rounded-lg border px-2.5 text-[11px] font-medium transition-colors ${
                  plane === p.id
                    ? "border-[#22d3ee]/50 bg-[#0e2a3f] text-[#7ee7f3]"
                    : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
                }`}
              >
                {p.label}
              </button>
            ))}
            <span className="ml-auto flex items-center gap-1">
              {WINDOWS.map((wd) => (
                <button
                  key={wd.id}
                  type="button"
                  onClick={() => setWindow(wd.id)}
                  aria-pressed={window === wd.id}
                  className={`h-7 rounded-lg border px-2 text-[10.5px] transition-colors ${
                    window === wd.id
                      ? "border-[#f59e0b]/40 bg-[#3a2a12] text-[#fbbf24]"
                      : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
                  }`}
                  title={`${wd.label} window`}
                >
                  {wd.label}
                </button>
              ))}
            </span>
          </div>

          {/* slice image */}
          <div className="group relative overflow-hidden rounded-lg border border-[#253548] bg-black">
            {sliceImg ? (
              <img
                src={sliceImg}
                alt={`Real ${plane} MPR slice ${clamped} of ${count}, ${window} window`}
                className="max-h-[340px] w-full cursor-zoom-in object-contain"
                onClick={() => setLightbox(sliceImg)}
              />
            ) : (
              <div className="flex h-52 items-center justify-center">
                <Loader2 className="h-6 w-6 animate-spin text-[#2a3a4d]" aria-hidden="true" />
              </div>
            )}
            {sliceLoading && (
              <span className="absolute right-2 top-2 flex h-6 w-6 items-center justify-center rounded-full bg-black/60 backdrop-blur-sm">
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[#7dd3fc]" aria-hidden="true" />
              </span>
            )}
            <button
              type="button"
              onClick={() => sliceImg && setLightbox(sliceImg)}
              aria-label="Open slice full-size"
              className="absolute right-2 top-2 flex h-7 w-7 items-center justify-center rounded-lg border border-[#253548] bg-black/70 text-[#a9bccd] opacity-0 transition-opacity hover:text-white group-hover:opacity-100"
            >
              <Expand className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            <span className="absolute bottom-2 left-2 rounded bg-black/70 px-1.5 py-0.5 font-mono text-[10px] text-[#c3cedb] backdrop-blur-sm">
              {plane} {clamped}/{count} · {window} W
            </span>
          </div>

          {/* slice slider */}
          <div className="mt-2 flex items-center gap-2">
            <input
              type="range"
              min={1}
              max={count}
              value={clamped}
              onChange={(e) => setIndex(Number(e.target.value))}
              aria-label={`${plane} slice position`}
              className="h-1.5 flex-1 cursor-pointer appearance-none rounded-full bg-[#223046] accent-[#22d3ee]"
            />
            <span className="w-14 text-right font-mono text-[10.5px] text-[#8fa3b8]">
              {clamped}/{count}
            </span>
          </div>
        </div>
      ) : (
        <div className="rounded-xl border border-[#253548] bg-[#0f1823] p-2">
          {/* ---- gold clinical presets (8) ---- */}
          <div className="mb-2 flex flex-wrap items-center gap-1" role="group" aria-label="Clinical 3D preset">
            {presets.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setVrPreset(p.id)}
                disabled={vrLoading}
                aria-pressed={vrPreset === p.id}
                title={p.description || p.title_en}
                className={`h-7 rounded-lg border px-2.5 text-[10.5px] font-medium transition-colors disabled:opacity-60 ${
                  vrPreset === p.id
                    ? "border-[#a78bfa]/60 bg-[#241d3a] text-[#d8ccf7]"
                    : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
                }`}
              >
                <span dir="rtl">{p.title_fa}</span>
              </button>
            ))}
          </div>

          {/* ---- orbit controls ---- */}
          <div className="mb-2 space-y-1.5 rounded-lg border border-[#1d2a3b] bg-[#0c1521] p-2">
            {/* angle row */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="w-16 shrink-0 text-[10px] font-semibold uppercase tracking-wide text-[#7e93a8]">
                Orbit
              </span>
              <input
                type="range"
                min={0}
                max={360}
                step={5}
                value={angle}
                onChange={(e) => setAngle(Number(e.target.value))}
                aria-label="Rotation angle in degrees (0 = anterior AP view)"
                className="h-1.5 min-w-[140px] flex-1 cursor-pointer appearance-none rounded-full bg-[#223046] accent-[#a78bfa]"
              />
              <span className="w-24 shrink-0 font-mono text-[10.5px] text-[#c4b5fd]">
                {angle}° · {directionOf(angle)}
              </span>
              <span className="flex items-center gap-1">
                {QUICK_VIEWS.map((q) => (
                  <button
                    key={q.label}
                    type="button"
                    onClick={() => setAngle(q.angle)}
                    aria-pressed={angle === q.angle}
                    className={`h-6 rounded-md border px-2 text-[9.5px] font-semibold transition-colors ${
                      angle === q.angle
                        ? "border-[#a78bfa]/60 bg-[#241d3a] text-[#d8ccf7]"
                        : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
                    }`}
                  >
                    {q.label}
                  </button>
                ))}
              </span>
            </div>
            {/* elevation + zoom row */}
            <div className="flex flex-wrap items-center gap-2">
              <span className="w-16 shrink-0 text-[10px] font-semibold uppercase tracking-wide text-[#7e93a8]">
                Elevation
              </span>
              <input
                type="range"
                min={-20}
                max={50}
                step={5}
                value={elevation}
                onChange={(e) => setElevation(Number(e.target.value))}
                aria-label="Camera elevation in degrees"
                className="h-1.5 min-w-[100px] flex-1 cursor-pointer appearance-none rounded-full bg-[#223046] accent-[#7ee7f3]"
              />
              <span className="w-12 shrink-0 font-mono text-[10.5px] text-[#7ee7f3]">
                {elevation}°
              </span>
              <span className="ml-2 w-10 shrink-0 text-[10px] font-semibold uppercase tracking-wide text-[#7e93a8]">
                Zoom
              </span>
              <input
                type="range"
                min={0.6}
                max={2.2}
                step={0.1}
                value={zoom}
                onChange={(e) => setZoom(Number(e.target.value))}
                aria-label="Optical zoom factor"
                className="h-1.5 min-w-[80px] flex-1 cursor-pointer appearance-none rounded-full bg-[#223046] accent-[#fbbf24]"
              />
              <span className="w-10 shrink-0 font-mono text-[10.5px] text-[#fbbf24]">
                ×{zoom.toFixed(1)}
              </span>
              <span className="ml-auto flex items-center gap-1.5">
                {cineUrl ? (
                  <button
                    type="button"
                    onClick={stopCine}
                    className="flex h-7 items-center gap-1.5 rounded-full border border-[#f59e0b]/50 bg-[#3a2a12] px-3 text-[10.5px] font-semibold text-[#fbbf24] transition-colors hover:brightness-125"
                  >
                    <Pause className="h-3 w-3" aria-hidden="true" />
                    Stop 360°
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => void playCine()}
                    disabled={cineLoading}
                    className="flex h-7 items-center gap-1.5 rounded-full border border-[#2dd4bf]/40 bg-[#0e2a3f] px-3 text-[10.5px] font-semibold text-[#7ee7f3] transition-colors hover:brightness-125 disabled:opacity-60"
                    title="Render the full 360-degree rotating cine (animated GIF)"
                  >
                    {cineLoading ? (
                      <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
                    ) : (
                      <Film className="h-3 w-3" aria-hidden="true" />
                    )}
                    Play 360° cine
                  </button>
                )}
              </span>
            </div>
          </div>

          {/* image area */}
          <div className="group relative overflow-hidden rounded-lg border border-[#253548] bg-black">
            {cineUrl ? (
              <img
                src={cineUrl}
                alt="360-degree rotating cine of the 3D reconstruction"
                className="max-h-[420px] w-full cursor-zoom-in object-contain"
                onClick={() => setLightbox(cineUrl)}
              />
            ) : (
              <img
                src={vrImg}
                alt={`Gold 3D reconstruction, ${activePreset?.title_en ?? vrPreset} preset, ${angle} degrees ${directionOf(angle)} view`}
                className="max-h-[420px] w-full cursor-zoom-in object-contain"
                onClick={() => setLightbox(vrImg)}
              />
            )}
            <button
              type="button"
              onClick={() => setLightbox(cineUrl ?? vrImg)}
              aria-label="Open 3D view full-size"
              className="absolute right-2 top-2 flex h-7 w-7 items-center justify-center rounded-lg border border-[#253548] bg-black/70 text-[#a9bccd] opacity-0 transition-opacity hover:text-white group-hover:opacity-100"
            >
              <Expand className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
            {(vrLoading || cineLoading) && (
              <span className="absolute inset-0 flex items-center justify-center bg-black/45 backdrop-blur-[2px]">
                <span className="flex flex-col items-center gap-1.5">
                  {cineLoading ? (
                    <Film className="h-6 w-6 animate-pulse text-[#7ee7f3]" aria-hidden="true" />
                  ) : (
                    <ZoomIn className="h-6 w-6 animate-pulse text-[#a78bfa]" aria-hidden="true" />
                  )}
                  <span className="rounded-full bg-black/70 px-2.5 py-1 text-[10px] text-[#c3cedb]">
                    {cineLoading ? "rendering 360° frames…" : "rendering view…"}
                  </span>
                </span>
              </span>
            )}
            <span className="absolute bottom-2 left-2 rounded bg-black/70 px-1.5 py-0.5 font-mono text-[10px] text-[#c3cedb] backdrop-blur-sm">
              {activePreset ? (
                <span dir="rtl">{activePreset.title_fa}</span>
              ) : (
                vrPreset
              )}{" "}
              · {angle}° {directionOf(angle)} · el {elevation}° · ×{zoom.toFixed(1)}
            </span>
          </div>
        </div>
      )}

      <p className="text-[10px] text-[#5a6e82]">
        Boali gold 3D engine v3.2.0 (Kowsar PACS calibrated & enhanced joint clarity): LPS canonical
        resampling, smart bone isolation with table/cast removal, 8 clinical presets, 360°
        orbit, cine and STL export. Voxel data is real — gaps render as air, never fabricated.
        Click any image for full size.
      </p>

      {/* full-size output lightbox */}
      {lightbox && (
        <div
          className="fixed inset-0 z-[80] flex items-center justify-center bg-black/85 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label="Full-size 3D output"
          onClick={() => setLightbox(null)}
        >
          <button
            type="button"
            onClick={() => setLightbox(null)}
            aria-label="Close full-size view"
            className="absolute right-4 top-4 flex h-10 w-10 items-center justify-center rounded-xl border border-[#253548] bg-[#141e2a]/90 text-[#a9bccd] transition-colors hover:text-white"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
          <img
            src={lightbox}
            alt="Full-size 3D CT output"
            className="max-h-[92vh] max-w-[94vw] rounded-xl border border-[#253548] object-contain"
            onClick={(e) => e.stopPropagation()}
          />
        </div>
      )}
    </div>
  );
}
