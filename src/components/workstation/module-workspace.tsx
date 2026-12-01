"use client";

/* ------------------------------------------------------------------ */
/*  Module Workspace — a DEDICATED, visually distinct environment for  */
/*  each of the six launcher cards. Clicking a card no longer drops   */
/*  the user into one generic screen: every module has its own room,  */
/*  its own layout, its own controls — all wired to the REAL engines  */
/*  on boali-engine :3020 (no mock numbers anywhere).                 */
/* ------------------------------------------------------------------ */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  Activity,
  AlertCircle,
  ArrowLeft,
  Bone,
  Boxes,
  CheckCircle2,
  ClipboardList,
  Database,
  Droplets,
  FileWarning,
  Loader2,
  Minus,
  Play,
  Plus,
  Printer,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Stethoscope,
  Upload,
} from "lucide-react";
import {
  analyzeCt3d,
  analyzeEngine,
  analyzeFracture,
  fetchEngineStatus,
  fetchSampleAsFile,
  type BoneResult,
  type Chest18Result,
  type Ct3dPreset,
  type Ct3dResult,
  type EngineId,
  type EngineResult,
  type EngineState,
  type EngineStatus,
  type FractureResult,
  type MammoResult,
} from "@/lib/boali-engine";
import { Ct3dStudioView } from "./ct3d-studio";
import { EngineReportView } from "./engine-report-view";
import { ModulePacsFetch } from "./module-pacs-fetch";
import { UpdateDialog } from "./update-dialog";
import type { LauncherModuleId } from "./module-launcher";
import {
  fetchPacsDicomFile,
  studyTargetModule,
  type PacsPendingStudy,
} from "@/lib/pacs-study-store";
import { runQaSelftest, type QaSelftestResult } from "@/lib/boali-engine";

/* ----------------------------- registry ----------------------------- */

export interface ModuleMeta {
  id: LauncherModuleId;
  title: string;
  room: string;
  subtitle: string;
  icon: typeof Bone;
  accent: string;
  accentSoft: string;
  engineId: EngineId | null;
  samples: { label: string; path: string }[];
}

export const MODULES: ModuleMeta[] = [
  {
    id: "fracture",
    title: "Fracture Detection",
    room: "TRAUMA ROOM",
    subtitle: "YOLOv8 ONNX · orthopedic radiographs · live localization",
    icon: Bone,
    accent: "#22d3ee",
    accentSoft: "rgba(34,211,238,0.12)",
    engineId: "fracture",
    samples: [
      { label: "CXR A", path: "/workstation/sample-cxr-1.png" },
      { label: "CXR B", path: "/workstation/sample-cxr-2.png" },
      { label: "CT DICOM", path: "/samples/ct-chest-1.dcm" },
    ],
  },
  {
    id: "bone",
    title: "Bone Suppression",
    room: "DECOMPOSITION LAB",
    subtitle: "Qure TorchScript · 4-tissue decomposition of chest X-rays",
    icon: Activity,
    accent: "#2dd4bf",
    accentSoft: "rgba(45,212,191,0.12)",
    engineId: "bone-suppression",
    samples: [
      { label: "CXR A", path: "/workstation/sample-cxr-1.png" },
      { label: "CXR B", path: "/workstation/sample-cxr-2.png" },
    ],
  },
  {
    id: "chest18",
    title: "Lung Screen",
    room: "SCREENING CONSOLE",
    subtitle: "DenseNet-18 · 18 chest pathologies · calibrated thresholds",
    icon: Stethoscope,
    accent: "#38bdf8",
    accentSoft: "rgba(56,189,248,0.12)",
    engineId: "chest18",
    samples: [
      { label: "CXR A", path: "/workstation/sample-cxr-1.png" },
      { label: "CXR B", path: "/workstation/sample-cxr-2.png" },
      { label: "CT DICOM", path: "/samples/ct-chest-1.dcm" },
    ],
  },
  {
    id: "mammo",
    title: "Mammography AI",
    room: "TRIAGE SUITE",
    subtitle: "ResNet-50 · benign / malignant / normal triage probabilities",
    icon: Droplets,
    accent: "#e879b9",
    accentSoft: "rgba(232,121,185,0.12)",
    engineId: "mammography",
    samples: [
      { label: "Mammo 1", path: "/samples/mammo-1.dcm" },
      { label: "Mammo 2", path: "/samples/mammo-2.dcm" },
      { label: "Mammo 3", path: "/samples/mammo-3.dcm" },
    ],
  },
  {
    id: "studio",
    title: "3D CT Studio",
    room: "VOLUME THEATER",
    subtitle: "MPR planes · ray-cast volume rendering · real DICOM voxels",
    icon: Boxes,
    accent: "#a78bfa",
    accentSoft: "rgba(167,139,250,0.12)",
    engineId: "ct3d",
    samples: [{ label: "Sample CT series", path: "__ct3d_sample__" }],
  },
  {
    id: "report",
    title: "AI Report",
    room: "REPORT DESK",
    subtitle: "Aggregates real engine findings into a structured report",
    icon: ClipboardList,
    accent: "#facc15",
    accentSoft: "rgba(250,204,21,0.10)",
    engineId: null,
    samples: [],
  },
  {
    id: "qa",
    title: "Validation & QA",
    room: "VALIDATION LAB",
    subtitle: "صحت‌سنجی · invariant self-test across all five engines",
    icon: ShieldCheck,
    accent: "#4ade80",
    accentSoft: "rgba(74,222,128,0.12)",
    engineId: null,
    samples: [],
  },
];

/* ------------------------- run logic (hook) ------------------------ */

interface EngineRunState {
  engineStatus: EngineStatus | undefined;
  offline: boolean;
  running: boolean;
  result: EngineResult | null;
  error: string | null;
  inputPreview: string | null;
  inputName: string | null;
  conf: number;
  setConf: (c: number) => void;
  runFile: (file: File) => void;
  runSample: (path: string) => void;
  runCt3d: (files: File[] | null, preset?: Ct3dPreset) => void;
  reset: () => void;
}

function useEngineRun(
  meta: ModuleMeta,
  onResult: (engineId: EngineId, result: EngineResult) => void
): EngineRunState {
  const [engineStatus, setEngineStatus] = useState<EngineStatus | undefined>();
  const [offline, setOffline] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<EngineResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [inputPreview, setInputPreview] = useState<string | null>(null);
  const [inputName, setInputName] = useState<string | null>(null);
  const [conf, setConf] = useState(0.08);
  const previewUrl = useRef<string | null>(null);

  /* poll engine status */
  useEffect(() => {
    let alive = true;
    const poll = async () => {
      const s = await fetchEngineStatus();
      if (!alive) return;
      setOffline(!s);
      setEngineStatus(s?.engines.find((e) => e.engine === meta.engineId));
    };
    void poll();
    const t = setInterval(poll, 10000);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [meta.engineId]);

  /* release preview object-urls on unmount / replacement */
  useEffect(
    () => () => {
      if (previewUrl.current) URL.revokeObjectURL(previewUrl.current);
    },
    []
  );

  const setPreview = useCallback((blob: Blob | null, name: string | null) => {
    if (previewUrl.current) URL.revokeObjectURL(previewUrl.current);
    previewUrl.current = blob ? URL.createObjectURL(blob) : null;
    setInputPreview(previewUrl.current);
    setInputName(name);
  }, []);

  const run = useCallback(
    async (blob: File | Blob, name: string) => {
      if (!meta.engineId || meta.engineId === "ct3d") return;
      setPreview(blob instanceof File ? blob : null, name);
      setRunning(true);
      setError(null);
      setResult(null);
      try {
        const r =
          meta.engineId === "fracture"
            ? await analyzeFracture(blob, name, conf)
            : await analyzeEngine(meta.engineId, blob, name);
        setResult(r);
        onResult(meta.engineId, r);
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setRunning(false);
      }
    },
    [meta.engineId, conf, onResult, setPreview]
  );

  const runFile = useCallback(
    (file: File) => {
      void run(file, file.name);
    },
    [run]
  );

  const runSample = useCallback(
    (path: string) => {
      if (path === "__ct3d_sample__") return;
      void (async () => {
        try {
          const f = await fetchSampleAsFile(path);
          void run(f, f.name);
        } catch (e) {
          setError(e instanceof Error ? e.message : String(e));
        }
      })();
    },
    [run]
  );

  const runCt3d = useCallback(
    (files: File[] | null, preset: Ct3dPreset = "bone") => {
      setRunning(true);
      setError(null);
      setResult(null);
      void (async () => {
        try {
          const r = await analyzeCt3d(files, preset);
          setResult(r);
          onResult("ct3d", r);
        } catch (e) {
          setError(e instanceof Error ? e.message : String(e));
        } finally {
          setRunning(false);
        }
      })();
    },
    [onResult]
  );

  const reset = useCallback(() => {
    setResult(null);
    setError(null);
    setPreview(null, null);
  }, [setPreview]);

  return {
    engineStatus,
    offline,
    running,
    result,
    error,
    inputPreview,
    inputName,
    conf,
    setConf,
    runFile,
    runSample,
    runCt3d,
    reset,
  };
}

/* ------------------------------ shell ------------------------------ */

interface ShellProps {
  meta: ModuleMeta;
  run: EngineRunState;
  onBack: () => void;
  onSwitchModule: (id: LauncherModuleId) => void;
  onOpenWorkstation?: () => void;
  children: React.ReactNode;
}

function ModuleShell({ meta, run, onBack, onSwitchModule, onOpenWorkstation, children }: ShellProps) {
  const Icon = meta.icon;
  const st = run.engineStatus;
  const ready = st?.status === "ready";
  const fileInput = useRef<HTMLInputElement>(null);
  const isCt = meta.engineId === "ct3d";
  /* in-module direct PACS retrieval (user request — every module can
   * pull a MedalWeb study straight into its own room) */
  const [pacsFetchOpen, setPacsFetchOpen] = useState(false);
  /* in-app update dialog — reachable from EVERY module, not just home */
  const [updateOpen, setUpdateOpen] = useState(false);

  return (
    <div className="flex h-screen w-full flex-col overflow-hidden bg-[#0B121D]">
      {/* ---------- module header ---------- */}
      <header
        className="relative z-10 flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-[#1f2d3e] bg-[#0d1622] px-3 py-2.5 sm:px-4"
        role="banner"
        style={{ boxShadow: `inset 0 -1px 0 0 ${meta.accent}22` }}
      >
        <button
          type="button"
          onClick={onBack}
          aria-label="Back to module launcher"
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[#253548] bg-[#141e2a] text-[#8fa3b8] transition-all hover:border-[#3a5a7d] hover:text-white active:scale-95"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
        </button>

        <span
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border"
          style={{
            borderColor: `${meta.accent}44`,
            background: meta.accentSoft,
            color: meta.accent,
          }}
          aria-hidden="true"
        >
          <Icon className="h-5 w-5" />
        </span>

        <div className="min-w-0">
          <p
            className="text-[9.5px] font-bold tracking-[0.22em]"
            style={{ color: meta.accent }}
          >
            {meta.room}
          </p>
          <h1 className="truncate text-[16px] font-bold leading-tight text-[#e8eef5]">
            {meta.title}
          </h1>
        </div>

        <p className="hidden min-w-0 max-w-[300px] truncate text-[11px] text-[#8fa3b8] md:block">
          {meta.subtitle}
        </p>

        {/* engine status chip */}
        {meta.engineId && (
          <span
            className={`ml-auto inline-flex h-7 shrink-0 items-center gap-1.5 rounded-full border px-3 text-[10.5px] font-semibold ${
              run.offline
                ? "border-[#f87171]/25 bg-[#f87171]/10 text-[#f87171]"
                : ready
                  ? "border-[#22c55e]/25 bg-[#22c55e]/10 text-[#4ade80]"
                  : "border-[#facc15]/25 bg-[#facc15]/10 text-[#facc15]"
            }`}
            role="status"
            title={st?.message ?? "boali-engine :3020"}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                run.offline
                  ? "bg-[#f87171]"
                  : ready
                    ? "bg-[#4ade80]"
                    : "bg-[#facc15]"
              }`}
              aria-hidden="true"
            />
            {run.offline
              ? "engine offline"
              : ready
                ? "engine live"
                : (st?.status as EngineState) === "weights_missing"
                  ? "weights missing"
                  : "deps missing"}
          </span>
        )}

        {/* run controls */}
        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          {/* direct PACS retrieval inside every module (user request) */}
          {meta.engineId && (
            <button
              type="button"
              onClick={() => setPacsFetchOpen(true)}
              className="flex h-8 items-center gap-1.5 rounded-xl border border-[#a78bfa]/40 bg-[#241d3a] px-3 text-[11.5px] font-semibold text-[#c4b5fd] transition-all hover:border-[#a78bfa]/80 hover:text-white active:scale-95"
              aria-label="دریافت مستقیم از پکس — داخل همین ماژول"
              title="لینک پکس را اینجا وارد کنید و مستقیم در همین ماژول ببینید"
            >
              <Database className="h-3.5 w-3.5" aria-hidden="true" />
              <span dir="rtl">دریافت از پکس</span>
            </button>
          )}
          {meta.engineId && (
            <>
              <button
                type="button"
                disabled={!ready || run.running}
                onClick={() => fileInput.current?.click()}
                className="flex h-8 items-center gap-1.5 rounded-xl px-3 text-[11.5px] font-semibold transition-all enabled:hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-45"
                style={{
                  background: ready ? meta.accent : "#223046",
                  color: ready ? "#08131d" : "#5a6e82",
                }}
              >
                <Upload className="h-3.5 w-3.5" aria-hidden="true" />
                {isCt ? "Load series" : "Load study"}
              </button>
              <input
                ref={fileInput}
                type="file"
                accept="image/*,.dcm,.dicom"
                multiple={isCt}
                className="hidden"
                onChange={(e) => {
                  const files = e.target.files;
                  if (files && files.length > 0) {
                    if (isCt) run.runCt3d(Array.from(files));
                    else run.runFile(files[0]);
                  }
                  e.target.value = "";
                }}
                aria-label={`Upload ${isCt ? "a CT series" : "an image or DICOM"} for ${meta.title}`}
              />
              {meta.samples.map((s) => (
                <button
                  key={s.path}
                  type="button"
                  disabled={!ready || run.running}
                  onClick={() =>
                    s.path === "__ct3d_sample__"
                      ? run.runCt3d(null)
                      : run.runSample(s.path)
                  }
                  className="flex h-8 items-center gap-1.5 rounded-xl border border-[#253548] bg-[#182430] px-2.5 text-[11px] font-medium text-[#a9bccd] transition-colors enabled:hover:border-[#3a5a7d] enabled:hover:text-white disabled:cursor-not-allowed disabled:opacity-45"
                >
                  <Play className="h-3 w-3" aria-hidden="true" />
                  {s.label}
                </button>
              ))}
            </>
          )}
          {/* in-app update — now visible in every module too */}
          <button
            type="button"
            onClick={() => setUpdateOpen(true)}
            className="flex h-8 items-center gap-1.5 rounded-xl border border-[#253548] bg-[#141e2a] px-3 text-[11.5px] font-medium text-[#a9bccd] transition-colors hover:border-[#2dd4bf]/40 hover:text-white active:scale-95"
            aria-label="بررسی نسخه جدید — به‌روزرسانی برنامه"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span dir="rtl">بررسی نسخه جدید</span>
          </button>
        </div>
      </header>

      {/* ---------- module rail (quick switch) ---------- */}
      <nav
        className="scroll-dark flex shrink-0 items-center gap-1.5 overflow-x-auto border-b border-[#16202d] bg-[#0a111b] px-3 py-1.5"
        aria-label="Switch module"
      >
        {MODULES.map((m) => {
          const MIcon = m.icon;
          const active = m.id === meta.id;
          return (
            <button
              key={m.id}
              type="button"
              onClick={() => onSwitchModule(m.id)}
              aria-current={active ? "page" : undefined}
              className={`flex h-7 shrink-0 items-center gap-1.5 rounded-full border px-3 text-[10.5px] font-semibold transition-all ${
                active ? "text-[#08131d]" : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
              }`}
              style={active ? { background: m.accent, borderColor: m.accent } : undefined}
            >
              <MIcon className="h-3 w-3" aria-hidden="true" />
              {m.title}
            </button>
          );
        })}
      </nav>

      {/* ---------- module body ---------- */}
      <main className="scroll-dark flex min-h-0 flex-1 flex-col overflow-y-auto" role="main">
        {children}
      </main>

      {/* ---------- footer ---------- */}
      <footer className="mt-auto shrink-0 border-t border-[#1f2d3e] bg-[#0d1520] px-4 py-2">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[10px] text-[#5a6e82]">
          <span className="font-semibold" style={{ color: meta.accent }}>
            {meta.title}
          </span>
          <span>boali-engine :3020 · real inference · no mock data</span>
          <span className="ml-auto hidden font-mono sm:inline">
            {run.inputName ? `source: ${run.inputName}` : "no study loaded"}
          </span>
        </div>
      </footer>

      {/* in-module direct PACS fetch dialog */}
      <ModulePacsFetch
        open={pacsFetchOpen}
        moduleId={meta.id}
        moduleTitle={meta.title}
        onClose={() => setPacsFetchOpen(false)}
      />
      {/* in-app delta-update dialog */}
      {updateOpen && <UpdateDialog onClose={() => setUpdateOpen(false)} />}
    </div>
  );
}

/* ---------------------- shared result bits ------------------------- */

function MetaChips({ result }: { result: EngineResult }) {
  return (
    <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[10.5px] text-[#8fa3b8]">
      <span className="rounded-full bg-[#223046] px-2 py-0.5 font-mono text-[#7dd3fc]">
        {result.model_file}
      </span>
      <span>{result.elapsed_ms} ms</span>
      <span>
        {result.source_size[0]}×{result.source_size[1]}
        {result.source_size.length > 2 ? `×${result.source_size[2]}` : ""}{" "}
        {result.source_size.length > 2 ? "vox" : "px"}
      </span>
      <span className="rounded-full bg-[#0f1823] px-2 py-0.5 text-[9.5px] text-[#5a6e82]">
        {result.source_ref}
      </span>
    </div>
  );
}

function ErrorBanner({ error }: { error: string }) {
  return (
    <div className="rounded-xl border border-[#f87171]/30 bg-[#f87171]/10 p-3" role="alert">
      <p className="text-[11.5px] font-semibold text-[#f87171]">Engine error (honest failure)</p>
      <p className="mt-0.5 text-[11px] leading-relaxed text-[#fca5a5]">{error}</p>
    </div>
  );
}

function RunningBar({ label, accent }: { label: string; accent: string }) {
  return (
    <div
      className="flex items-center gap-2.5 rounded-xl border p-3 text-[12px] font-medium"
      style={{ borderColor: `${accent}33`, background: `${accent}11`, color: accent }}
      role="status"
    >
      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
      {label}
    </div>
  );
}

function EmptyDrop({
  accent,
  icon: Icon,
  line,
  hint,
}: {
  accent: string;
  icon: typeof Bone;
  line: string;
  hint: string;
}) {
  return (
    <div
      className="flex flex-1 flex-col items-center justify-center gap-3 rounded-2xl border border-dashed p-8 text-center"
      style={{ borderColor: `${accent}30`, background: `${accent}08` }}
    >
      <span
        className="flex h-14 w-14 items-center justify-center rounded-2xl"
        style={{ background: `${accent}14`, color: accent }}
        aria-hidden="true"
      >
        <Icon className="h-7 w-7" />
      </span>
      <p className="text-[13.5px] font-semibold text-[#c3cedb]">{line}</p>
      <p className="max-w-[380px] text-[11px] leading-relaxed text-[#5a6e82]">{hint}</p>
    </div>
  );
}

/* ================= 1. FRACTURE — trauma room layout ================= */

function FractureRoom({ run }: { run: EngineRunState }) {
  const meta = MODULES[0];
  const [zoom, setZoom] = useState(1);
  const r = run.result as FractureResult | null;
  const res = r && r.engine === "fracture" ? r : null;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3 lg:flex-row">
      {/* left: viewer */}
      <section
        className="flex min-h-0 flex-col gap-2 rounded-2xl border border-[#253548] bg-[#0d1622] p-2.5 lg:w-[58%]"
        aria-label="Fracture annotated viewer"
      >
        <div className="flex items-center gap-2">
          <p className="text-[11px] font-bold tracking-widest text-[#22d3ee]">DETECTION OVERLAY</p>
          {res && (
            <span
              className={`ml-auto rounded-full px-2 py-0.5 text-[10px] font-bold ${
                res.findings_count > 0
                  ? "bg-[#ef4444]/15 text-[#f87171]"
                  : "bg-[#22c55e]/15 text-[#4ade80]"
              }`}
            >
              {res.findings_count > 0
                ? `${res.findings_count} finding${res.findings_count > 1 ? "s" : ""}`
                : "clean"}
            </span>
          )}
          {res && (
            <span className="flex items-center gap-1">
              <button
                type="button"
                aria-label="Zoom out"
                onClick={() => setZoom((z) => Math.max(1, z - 0.25))}
                className="flex h-6 w-6 items-center justify-center rounded-md border border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
              >
                <Minus className="h-3 w-3" aria-hidden="true" />
              </button>
              <button
                type="button"
                aria-label="Zoom in"
                onClick={() => setZoom((z) => Math.min(3, z + 0.25))}
                className="flex h-6 w-6 items-center justify-center rounded-md border border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
              >
                <Plus className="h-3 w-3" aria-hidden="true" />
              </button>
            </span>
          )}
        </div>
        <div className="scroll-dark flex min-h-0 flex-1 items-center justify-center overflow-auto rounded-xl border border-[#1f2d3e] bg-black">
          {res ? (
            <motion.img
              key={res.annotated_image.slice(0, 64)}
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              src={res.annotated_image}
              alt="Radiograph with live YOLO fracture detections drawn as boxes"
              style={{ transform: `scale(${zoom})` }}
              className="max-h-[min(62vh,640px)] w-auto max-w-full object-contain transition-transform duration-200"
            />
          ) : run.running ? (
            <div className="flex h-56 items-center gap-2.5 text-[12px] text-[#7dd3fc]" role="status">
              <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
              Running YOLOv8 inference on boali-engine…
            </div>
          ) : (
            <EmptyDrop
              accent={meta.accent}
              icon={Bone}
              line="Load a radiograph to localize fractures"
              hint="Upload an image/DICOM or run one of the sample studies. Boxes and confidences are computed live by fracture_ortho.onnx — identical to the desktop app."
            />
          )}
        </div>
        {res && <MetaChips result={res} />}
      </section>

      {/* right: findings list + conf control */}
      <section
        className="flex min-h-0 flex-col gap-2.5 rounded-2xl border border-[#253548] bg-[#0d1622] p-2.5 lg:w-[42%]"
        aria-label="Fracture findings"
      >
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-[11px] font-bold tracking-widest text-[#22d3ee]">FINDINGS</p>
          <label className="ml-auto flex items-center gap-2 text-[10.5px] text-[#8fa3b8]">
            conf ≥
            <input
              type="number"
              min={0.03}
              max={0.9}
              step={0.01}
              value={run.conf}
              onChange={(e) => run.setConf(Number(e.target.value) || 0.08)}
              aria-label="Confidence threshold"
              className="h-6 w-16 rounded-md border border-[#253548] bg-[#141e2a] px-1.5 text-[11px] text-[#e8eef5] focus:border-[#22d3ee]/60 focus:outline-none"
            />
          </label>
        </div>

        {run.error && <ErrorBanner error={run.error} />}
        {run.running && <RunningBar label="Detecting fractures…" accent={meta.accent} />}

        {res && (
          <div className="scroll-dark min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-1" aria-live="polite">
            {res.findings.length === 0 ? (
              <div className="flex items-center gap-2.5 rounded-xl bg-[#22c55e]/10 p-3 text-[12px] text-[#4ade80]">
                <CheckCircle2 className="h-4.5 w-4.5 shrink-0" aria-hidden="true" />
                No boxes above conf ≥ {res.conf_threshold} — model found no fracture pattern.
              </div>
            ) : (
              res.findings.map((f, i) => (
                <motion.div
                  key={`${f.box.join("-")}-${i}`}
                  initial={{ opacity: 0, x: 12 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: 0.06 * i }}
                  className="rounded-xl border border-[#ef4444]/25 bg-[#ef4444]/8 p-2.5"
                >
                  <div className="flex items-center gap-2 text-[12px]">
                    <span className="h-2 w-2 shrink-0 rounded-full bg-[#ef4444]" aria-hidden="true" />
                    <span className="font-mono text-[11px] text-[#a9bccd]">
                      box [{f.box.join(", ")}]
                    </span>
                    <span className="ml-auto font-mono text-[14px] font-bold text-[#f87171]">
                      {(f.conf * 100).toFixed(1)}%
                    </span>
                  </div>
                  <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-[#0f1823]">
                    <div
                      className="h-full rounded-full bg-gradient-to-r from-[#ef4444] to-[#f97316]"
                      style={{ width: `${Math.min(f.conf * 100, 100)}%` }}
                    />
                  </div>
                </motion.div>
              ))
            )}
          </div>
        )}

        {!res && !run.running && !run.error && (
          <EmptyDrop
            accent={meta.accent}
            icon={Activity}
            line="Findings panel"
            hint="Each detection appears here with its box coordinates and model confidence. Nothing is fabricated — an empty list means the model genuinely found nothing."
          />
        )}
      </section>
    </div>
  );
}

/* ================ 2. BONE — decomposition lab layout ================ */

function BoneLab({ run }: { run: EngineRunState }) {
  const meta = MODULES[1];
  const r = run.result as BoneResult | null;
  const res = r && r.engine === "bone-suppression" ? r : null;
  const [spot, setSpot] = useState<keyof BoneResult["images"]>("soft_tissue");
  const m = res?.metrics;

  const PANELS = [
    ["soft_tissue", "Soft tissue · bone removed"],
    ["bone", "Bone-only"],
    ["lung", "Lung fields"],
    ["non_lung_soft", "Non-lung soft tissue"],
  ] as const;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3">
      {run.error && <ErrorBanner error={run.error} />}
      {run.running && <RunningBar label="Running Qure TorchScript decomposition (two-phase, subprocess-isolated)…" accent={meta.accent} />}

      {!res ? (
        !run.running &&
        !run.error && (
          <EmptyDrop
            accent={meta.accent}
            icon={Activity}
            line="Load a chest X-ray to decompose into 4 tissue images"
            hint="The Qure TorchScript model separates soft tissue, bone, lung fields and non-lung soft tissue — exactly the four outputs of the desktop BoneSuppression engine. Each 420 MB trace runs in its own subprocess so the service never dies from OOM."
          />
        )
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3 xl:flex-row">
          {/* spotlight */}
          <section
            className="flex min-h-0 flex-col gap-2 rounded-2xl border border-[#253548] bg-[#0d1622] p-2.5 xl:w-[46%]"
            aria-label="Spotlight decomposition"
          >
            <p className="text-[11px] font-bold tracking-widest" style={{ color: meta.accent }}>
              SPOTLIGHT · {PANELS.find(([k]) => k === spot)?.[1].toUpperCase()}
            </p>
            <div className="flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-xl border border-[#1f2d3e] bg-black">
              <motion.img
                key={spot + res.images[spot].slice(0, 48)}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                src={res.images[spot]}
                alt={`Real model output: ${PANELS.find(([k]) => k === spot)?.[1]}`}
                className="max-h-[min(58vh,600px)] w-auto max-w-full object-contain"
              />
            </div>
            {run.inputPreview && (
              <div className="grid grid-cols-2 gap-2">
                <figure className="overflow-hidden rounded-lg border border-[#253548] bg-black">
                  <img
                    src={run.inputPreview}
                    alt="Original uploaded radiograph"
                    className="h-20 w-full object-contain"
                  />
                  <figcaption className="bg-[#182430] px-1.5 py-0.5 text-[9px] text-[#8fa3b8]">
                    original
                  </figcaption>
                </figure>
                <div className="flex flex-col justify-center gap-1 px-2 text-[9.5px] leading-relaxed text-[#5a6e82]">
                  {m?.identity_pass != null && (
                    <span className={m.identity_pass ? "text-[#4ade80]" : "text-[#f87171]"}>
                      ✓ self-check: soft + bone = original (mean |err| {" "}
                      {m.identity_mean_abs_error?.toExponential(1)})
                    </span>
                  )}
                  {m?.phase_bone_peak_rss_mb != null && (
                    <span>
                      peak RAM: bone {m.phase_bone_peak_rss_mb} MB · lung{" "}
                      {m.phase_lung_peak_rss_mb} MB (subprocess)
                    </span>
                  )}
                </div>
              </div>
            )}
            <MetaChips result={res} />
          </section>

          {/* 2x2 light table + verification + report */}
          <section
            className="scroll-dark flex min-h-0 flex-1 flex-col gap-2.5 overflow-y-auto"
            aria-label="Decomposition light table and report"
          >
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {PANELS.map(([key, label], i) => (
                <motion.button
                  key={key}
                  type="button"
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: 0.05 * i }}
                  onClick={() => setSpot(key)}
                  aria-pressed={spot === key}
                  className={`group relative overflow-hidden rounded-xl border bg-black text-left transition-all ${
                    spot === key ? "border-[#2dd4bf]/70" : "border-[#253548] hover:border-[#3a5a7d]"
                  }`}
                  style={spot === key ? { boxShadow: `0 0 22px ${meta.accent}30` } : undefined}
                >
                  <img
                    src={res.images[key]}
                    alt={`Real model output: ${label}`}
                    className="h-full min-h-[130px] w-full object-contain"
                  />
                  <figcaption
                    className="absolute inset-x-0 bottom-0 flex items-center justify-between bg-black/70 px-2 py-1 text-[9.5px] text-[#c3cedb] backdrop-blur-sm"
                  >
                    {label}
                    <span
                      className="rounded-full px-1.5 text-[8.5px] font-bold"
                      style={{ background: `${meta.accent}22`, color: meta.accent }}
                    >
                      {spot === key ? "SPOT" : "VIEW"}
                    </span>
                  </figcaption>
                </motion.button>
              ))}
            </div>

            {res.report && <EngineReportView report={res.report} accent={meta.accent} />}
          </section>
        </div>
      )}
    </div>
  );
}

/* ================ 3. CHEST18 — screening console layout ============= */

function LungConsole({ run }: { run: EngineRunState }) {
  const meta = MODULES[2];
  const r = run.result as Chest18Result | null;
  const res = r && r.engine === "chest18" ? r : null;

  const [onlyPositive, setOnlyPositive] = useState(false);
  const sorted = useMemo(() => {
    if (!res) return [];
    const list = [...res.findings].sort((a, b) => b.score - a.score);
    return onlyPositive ? list.filter((f) => f.is_positive) : list;
  }, [res, onlyPositive]);

  const positives = res?.findings.filter((f) => f.is_positive).length ?? 0;

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3 lg:flex-row">
      {/* left: image column */}
      <section
        className="flex min-h-0 flex-col gap-2.5 rounded-2xl border border-[#253548] bg-[#0d1622] p-2.5 lg:w-[44%]"
        aria-label="Chest X-ray input"
      >
        <div className="flex items-center gap-2">
          <p className="text-[11px] font-bold tracking-widest" style={{ color: meta.accent }}>
            STUDY
          </p>
          {res && (
            <span
              className={`ml-auto rounded-full px-2 py-0.5 text-[10px] font-bold ${
                positives > 0 ? "bg-[#ef4444]/15 text-[#f87171]" : "bg-[#22c55e]/15 text-[#4ade80]"
              }`}
            >
              {positives > 0 ? `${positives} positive` : "all clear"}
            </span>
          )}
        </div>
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-xl border border-[#1f2d3e] bg-black">
          {run.inputPreview ? (
            <img
              src={run.inputPreview}
              alt="Chest radiograph analysed by DenseNet-18"
              className="max-h-[min(56vh,560px)] w-auto max-w-full object-contain"
            />
          ) : run.running ? (
            <div className="flex h-52 items-center gap-2.5 text-[12px] text-[#7dd3fc]" role="status">
              <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
              Classifying 18 pathologies…
            </div>
          ) : (
            <EmptyDrop
              accent={meta.accent}
              icon={Stethoscope}
              line="Load a chest X-ray"
              hint="DenseNet-18 scores 18 pathologies with the exact calibrated operating thresholds of the desktop app (the yellow tick marks below)."
            />
          )}
        </div>
        {res && <MetaChips result={res} />}
      </section>

      {/* right: pathology bars */}
      <section
        className="flex min-h-0 flex-col gap-2.5 rounded-2xl border border-[#253548] bg-[#0d1622] p-2.5 lg:w-[56%]"
        aria-label="18 pathology scores"
      >
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-[11px] font-bold tracking-widest" style={{ color: meta.accent }}>
            18 PATHOLOGIES
          </p>
          <button
            type="button"
            onClick={() => setOnlyPositive((v) => !v)}
            aria-pressed={onlyPositive}
            className={`ml-auto flex h-6.5 items-center gap-1.5 rounded-full border px-2.5 text-[10px] font-semibold transition-colors ${
              onlyPositive
                ? "border-[#ef4444]/40 bg-[#ef4444]/10 text-[#f87171]"
                : "border-[#253548] bg-[#141e2a] text-[#8fa3b8] hover:text-white"
            }`}
          >
            <AlertCircle className="h-3 w-3" aria-hidden="true" />
            positives only
          </button>
        </div>

        {run.error && <ErrorBanner error={run.error} />}
        {run.running && <RunningBar label="Scoring pathologies…" accent={meta.accent} />}

        {res && (
          <div className="scroll-dark min-h-0 flex-1 space-y-1.5 overflow-y-auto pr-1" aria-live="polite">
            {sorted.length === 0 && (
              <p className="rounded-xl bg-[#22c55e]/10 p-3 text-[11.5px] text-[#4ade80]">
                No pathology crossed its threshold on this study.
              </p>
            )}
            {sorted.map((f, i) => (
              <motion.div
                key={f.en}
                initial={{ opacity: 0, x: 10 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: 0.03 * i }}
                className={`rounded-xl p-2 ${
                  f.is_positive ? "border border-[#ef4444]/25 bg-[#ef4444]/8" : "bg-[#182430]"
                }`}
              >
                <div className="flex items-center gap-2 text-[11.5px]">
                  <span
                    className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                      f.is_positive ? "bg-[#ef4444]" : "bg-[#4ade80]"
                    }`}
                    aria-hidden="true"
                  />
                  <span className="font-semibold text-[#c3cedb]" dir="rtl" lang="fa">
                    {f.fa}
                  </span>
                  <span className="truncate text-[9.5px] text-[#5a6e82]">{f.en}</span>
                  <span
                    className={`ml-auto font-mono text-[12.5px] font-bold ${
                      f.is_positive ? "text-[#f87171]" : "text-[#8fa3b8]"
                    }`}
                  >
                    {(f.score * 100).toFixed(1)}%
                  </span>
                </div>
                <div className="relative mt-1 h-1.5 overflow-hidden rounded-full bg-[#0f1823]">
                  <div
                    className={`h-full rounded-full ${
                      f.is_positive ? "bg-[#ef4444]" : "bg-[#38bdf8]/70"
                    }`}
                    style={{ width: `${Math.min(f.score * 100, 100)}%` }}
                  />
                  <div
                    className="absolute top-0 h-full w-px bg-[#facc15]"
                    style={{ left: `${Math.min(f.threshold * 100, 100)}%` }}
                    title={`operating threshold ${(f.threshold * 100).toFixed(0)}%`}
                  />
                </div>
              </motion.div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

/* ================= 4. MAMMO — triage suite layout =================== */

function MammoSuite({ run }: { run: EngineRunState }) {
  const meta = MODULES[3];
  const r = run.result as MammoResult | null;
  const res = r && r.engine === "mammography" ? r : null;
  const m = res?.metrics;

  const [activeSlot, setActiveSlot] = useState<"R-CC" | "L-CC" | "R-MLO" | "L-MLO">("R-CC");
  const [quadImages, setQuadImages] = useState<Record<string, string>>({});

  // Auto assign incoming image to the active slot or detected view position
  useEffect(() => {
    const imgUrl = (res && (res as any).preview_image) || run.inputPreview;
    if (imgUrl) {
      const view = m?.view_position?.toUpperCase();
      let slot = activeSlot;
      if (view?.includes("CC") && view?.includes("R")) slot = "R-CC";
      else if (view?.includes("CC") && view?.includes("L")) slot = "L-CC";
      else if (view?.includes("MLO") && view?.includes("R")) slot = "R-MLO";
      else if (view?.includes("MLO") && view?.includes("L")) slot = "L-MLO";
      else if (run.inputName?.toLowerCase().includes("r-cc") || run.inputName?.toLowerCase().includes("1.dcm")) slot = "R-CC";
      else if (run.inputName?.toLowerCase().includes("l-cc") || run.inputName?.toLowerCase().includes("2.dcm")) slot = "L-CC";
      else if (run.inputName?.toLowerCase().includes("r-mlo") || run.inputName?.toLowerCase().includes("3.dcm")) slot = "R-MLO";
      else if (run.inputName?.toLowerCase().includes("l-mlo") || run.inputName?.toLowerCase().includes("4.dcm")) slot = "L-MLO";

      setQuadImages((prev) => ({ ...prev, [slot]: imgUrl }));
      setActiveSlot(slot);
    }
  }, [res, run.inputPreview, run.inputName, m?.view_position]);

  const probs = useMemo(
    () =>
      res
        ? Object.entries(res.probabilities).sort((a, b) => b[1] - a[1])
        : [],
    [res]
  );
  const top = probs[0];
  const verdictLabel = top
    ? top[0].toLowerCase().includes("malignant")
      ? "SUSPICION — RECALL"
      : top[0].toLowerCase().includes("benign")
        ? "BENIGN PATTERN"
        : "ROUTINE SCREEN"
    : null;
  const verdictColor = top
    ? top[0].toLowerCase().includes("malignant")
      ? "#f87171"
      : top[0].toLowerCase().includes("benign")
        ? "#4ade80"
        : "#7dd3fc"
    : "#8fa3b8";

  const metricCards: { k: string; v: string; note?: string; tone?: string }[] = m
    ? [
        {
          k: "View",
          v: m.view_position ?? "—",
          note: m.view_basis,
        },
        {
          k: "Density (est.)",
          v: m.density_category ? `${m.density_category} · ${Math.round((m.dense_fraction ?? 0) * 100)}%` : "—",
          note: m.density_category_desc,
          tone: m.density_category === "D" ? "#facc15" : undefined,
        },
        {
          k: "Breast area",
          v: m.breast_area_pct != null ? `${m.breast_area_pct}%` : "—",
          note: "of image frame",
        },
        {
          k: "Exposure",
          v: m.exposure_mean != null ? m.exposure_mean.toFixed(2) : "—",
          note: "mean signal in breast",
        },
        {
          k: "Contrast",
          v: m.contrast_p90_p10 != null ? m.contrast_p90_p10.toFixed(2) : "—",
          note: "p90 − p10",
        },
        {
          k: "Sharpness",
          v: m.sharpness_lap_var != null ? m.sharpness_lap_var.toFixed(0) : "—",
          note: "Laplacian variance",
        },
      ]
    : [];

  const quadSlots: Array<{ id: "R-CC" | "L-CC" | "R-MLO" | "L-MLO"; label: string; sub: string }> = [
    { id: "R-CC", label: "R-CC", sub: "Right Craniocaudal" },
    { id: "L-CC", label: "L-CC", sub: "Left Craniocaudal" },
    { id: "R-MLO", label: "R-MLO", sub: "Right Mediolateral Oblique" },
    { id: "L-MLO", label: "L-MLO", sub: "Left Mediolateral Oblique" },
  ];

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3 p-3 lg:flex-row">
      {/* left: mammogram 4-view Quad Grid */}
      <section
        className="flex min-h-0 flex-col gap-2.5 rounded-2xl border border-[#253548] bg-[#0d1622] p-2.5 lg:w-[52%]"
        aria-label="Mammogram 4-View Quad Grid"
      >
        <div className="flex items-center justify-between">
          <p className="text-[11px] font-bold tracking-widest" style={{ color: meta.accent }}>
            MAMMOGRAPHY QUAD-VIEW · نماهای چهارگانه استاندارد
          </p>
          <span className="text-[10px] text-[#8fa3b8]">
            نمای فعال: <span className="font-bold text-[#38bdf8]">{activeSlot}</span>
          </span>
        </div>

        {/* 2x2 Symmetrical Clinical Quad Layout */}
        <div className="grid min-h-[420px] flex-1 grid-cols-2 grid-rows-2 gap-2 rounded-xl border border-[#1f2d3e] bg-black p-2">
          {quadSlots.map((slot) => {
            const hasImg = !!quadImages[slot.id];
            const isActive = activeSlot === slot.id;
            return (
              <div
                key={slot.id}
                onClick={() => setActiveSlot(slot.id)}
                className={`group relative flex cursor-pointer flex-col items-center justify-center overflow-hidden rounded-lg border transition-all ${
                  isActive
                    ? "border-[#38bdf8] shadow-[0_0_12px_rgba(56,189,248,0.35)]"
                    : "border-[#1e293b] hover:border-[#334155]"
                } bg-[#060a12]`}
              >
                {/* Slot Badge */}
                <span className="absolute left-2 top-2 z-10 rounded border border-white/10 bg-black/75 px-1.5 py-0.5 font-mono text-[9.5px] font-bold text-white backdrop-blur">
                  {slot.label}
                </span>

                {hasImg ? (
                  <img
                    src={quadImages[slot.id]}
                    alt={slot.sub}
                    className="h-full w-full object-contain"
                  />
                ) : (
                  <div className="flex flex-col items-center gap-1.5 p-3 text-center text-[#475569]">
                    <Droplets className="h-5 w-5 opacity-40" />
                    <span className="text-[10.5px] font-semibold">{slot.label}</span>
                    <span className="text-[8.5px] text-[#475569]">{slot.sub}</span>
                    <span className="mt-1 rounded bg-[#1e293b] px-2 py-0.5 text-[8px] text-[#94a3b8]">
                      خالی · انتخاب برای اجرا
                    </span>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        {res && <MetaChips result={res} />}
      </section>

      {/* right: verdict + probabilities + metrics + detailed report */}
      <section
        className="scroll-dark flex min-h-0 flex-col gap-2.5 overflow-y-auto rounded-2xl border border-[#253548] bg-[#0d1622] p-3 lg:w-[48%]"
        aria-label="Triage verdict and detailed report"
      >
        {run.error && <ErrorBanner error={run.error} />}
        {run.running && <RunningBar label="Running ResNet-50 on selected view…" accent={meta.accent} />}

        {res && top ? (
          <>
            {/* verdict ring */}
            <motion.div
              initial={{ opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              className="flex items-center gap-4 rounded-2xl border p-4"
              style={{ borderColor: `${verdictColor}33`, background: `${verdictColor}0d` }}
              aria-live="polite"
            >
              <div
                className="relative flex h-24 w-24 shrink-0 items-center justify-center rounded-full"
                style={{
                  background: `conic-gradient(${verdictColor} ${top[1] * 360}deg, #14202e 0deg)`,
                }}
                role="img"
                aria-label={`Top class ${top[0]} at ${(top[1] * 100).toFixed(1)} percent`}
              >
                <span className="flex h-[76px] w-[76px] flex-col items-center justify-center rounded-full bg-[#0d1622]">
                  <span className="font-mono text-[19px] font-bold" style={{ color: verdictColor }}>
                    {(top[1] * 100).toFixed(1)}%
                  </span>
                  <span className="text-[8.5px] uppercase tracking-wider text-[#8fa3b8]">top</span>
                </span>
              </div>
              <div className="min-w-0">
                <p className="text-[10px] font-bold tracking-[0.2em] text-[#8fa3b8]">TRIAGE VERDICT ({activeSlot})</p>
                <p className="truncate text-[20px] font-bold" style={{ color: verdictColor }}>
                  {verdictLabel}
                </p>
                <p className="mt-0.5 text-[11px] text-[#8fa3b8]">
                  ResNet-50 · argmax = <span className="text-[#c3cedb] capitalize">{top[0]}</span>
                </p>
              </div>
            </motion.div>

            {/* probability bars */}
            <div className="space-y-2" aria-label="Class probabilities">
              {probs.map(([label, p]) => {
                const isTop = p === top[1];
                const isMal = label.toLowerCase().includes("malignant");
                return (
                  <div key={label} className="rounded-xl bg-[#182430] p-2.5">
                    <div className="flex items-center gap-2 text-[12px]">
                      <span className="capitalize text-[#c3cedb]">{label}</span>
                      <span
                        className={`ml-auto font-mono text-[15px] font-bold ${
                          isTop ? (isMal ? "text-[#f87171]" : "text-[#4ade80]") : "text-[#8fa3b8]"
                        }`}
                      >
                        {(p * 100).toFixed(1)}%
                      </span>
                    </div>
                    <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-[#0f1823]">
                      <motion.div
                        initial={{ width: 0 }}
                        animate={{ width: `${Math.min(p * 100, 100)}%` }}
                        transition={{ duration: 0.5 }}
                        className={`h-full rounded-full ${
                          isTop ? (isMal ? "bg-[#ef4444]" : "bg-[#22c55e]") : "bg-[#e879b9]/60"
                        }`}
                      />
                    </div>
                  </div>
                );
              })}
            </div>

            {/* measured metrics grid */}
            {m?.segmentation_ok && (
              <div>
                <p className="mb-1.5 text-[11px] font-bold tracking-widest" style={{ color: meta.accent }}>
                  MEASURED IMAGE METRICS · متریک‌های نمای {activeSlot}
                </p>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {metricCards.map((c) => (
                    <div key={c.k} className="rounded-xl bg-[#182430] px-2.5 py-2">
                      <p className="text-[9px] font-semibold uppercase tracking-wider text-[#5a6e82]">
                        {c.k}
                      </p>
                      <p
                        className="font-mono text-[14px] font-bold"
                        style={{ color: c.tone ?? "#c3cedb" }}
                      >
                        {c.v}
                      </p>
                      {c.note && (
                        <p className="mt-0.5 truncate text-[8.5px] text-[#5a6e82]" title={c.note}>
                          {c.note}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* detailed bilingual structured report */}
            {res.report && (
              <EngineReportView report={res.report} accent={meta.accent} />
            )}
          </>
        ) : (
          !run.running &&
          !run.error && (
            <EmptyDrop
              accent={meta.accent}
              icon={Droplets}
              line="Triage verdict + detailed report appears here"
              hint="هر ۴ نمای پستان به تفکیک (R-CC, L-CC, R-MLO, L-MLO) در کادر مقابل قرار می‌گیرند. با کلیک روی هر نما می‌توانید تحلیل اختصاصی آن را مشاهده فرمایید."
            />
          )
        )}
      </section>
    </div>
  );
}



