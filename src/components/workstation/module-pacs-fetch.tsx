"use client";

/* ------------------------------------------------------------------ */
/*  Module PACS Fetch — the user-requested direct retrieval INSIDE     */
/*  every module room:                                                 */
/*                                                                     */
/*    «بجای load study داخل صفحه هر ماژول امکان دریافت از پکس را      */
/*     بصورت مستقیم در تمام ماژول ها داشته باشیم — یعنی لینک پکس را   */
/*     در آنجا وارد میکنیم و مستقیم در آن ماژول تصاویر را می بینیم»   */
/*                                                                     */
/*  Paste ANY MedalWeb link (or national ID) into the dialog and the   */
/*  DICOM package downloads and RUNS in the module you are already     */
/*  in — no modality re-routing, no hand-off chooser, no home-screen   */
/*  detour. If no MedalWeb session exists yet, the same drawer login   */
/*  (server presets + captcha) is offered right here.                  */
/* ------------------------------------------------------------------ */

import { useCallback, useEffect, useRef, useState } from "react";
import { CloudDownload, Hospital, Loader2, RefreshCw, Search, X } from "lucide-react";
import {
  MEDAL_SERVERS,
  useMedalBridge,
  type MedalBridgeInfo,
} from "@/lib/medal-bridge";
import { usePacsStudy, type LauncherModuleId } from "@/lib/pacs-study-store";

interface PrepareResult {
  sid: string;
  captchaUrl: string | null;
  hasCaptcha: boolean;
  hospitalName: string | null;
  serverName: string | null;
  loginUrl: string;
}

interface MedalStudy {
  pid: string | null;
  pname: string | null;
  modality: string;
  studyKey: string;
  hashKey: string;
}

interface MedalFile {
  name: string;
  size: number;
}

export function ModulePacsFetch({
  open,
  moduleId,
  moduleTitle,
  onClose,
}: {
  open: boolean;
  moduleId: LauncherModuleId;
  moduleTitle: string;
  onClose: () => void;
}) {
  const { connected, info, connecting, setConnecting, setBridge, clearBridge, revalidate } =
    useMedalBridge();
  const { setPending } = usePacsStudy();

  /* ---- login state (compact mirror of the home drawer) ---- */
  const [presetId, setPresetId] = useState("lan");
  const [serverUrl, setServerUrl] = useState("");
  const [prep, setPrep] = useState<PrepareResult | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [captcha, setCaptcha] = useState("");
  const [captchaBust, setCaptchaBust] = useState(0);
  const [busy, setBusy] = useState<"prepare" | "login" | "refresh" | null>(null);
  const reqSeqRef = useRef(0);

  /* ---- fetch + download state ---- */
  const [patientInput, setPatientInput] = useState("");
  const [fetching, setFetching] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [study, setStudy] = useState<MedalStudy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const doPrepare = useCallback(async (url: string, keepCreds = false) => {
    const clean = url.trim();
    if (!clean) {
      setError("آدرس سرور PACS را وارد کنید.");
      return;
    }
    setBusy("prepare");
    setError(null);
    if (!keepCreds) {
      setCaptcha("");
      setPrep(null);
    }
    const mySeq = ++reqSeqRef.current;
    try {
      const res = await fetch(`/api/medal/prepare?url=${encodeURIComponent(clean)}`, {
        cache: "no-store",
      });
      const data = (await res.json()) as PrepareResult & { error?: string };
      if (reqSeqRef.current !== mySeq) return;
      if (!res.ok) throw new Error(data.error ?? `HTTP ${res.status}`);
      setPrep(data);
      setCaptchaBust((b) => b + 1);
      try {
        localStorage.setItem("boali.medalServer", clean);
      } catch {
        /* ignore */
      }
    } catch (e) {
      if (reqSeqRef.current !== mySeq) return;
      setError(
        `اتصال به سرور برقرار نشد.${e instanceof Error ? " (" + e.message.slice(0, 90) + ")" : ""}`
      );
    } finally {
      if (reqSeqRef.current === mySeq) setBusy(null);
    }
  }, []);

  /* open: restore the saved server / session (deferred — hydration-safe) */
  useEffect(() => {
    if (!open) return;
    const t = setTimeout(() => {
      void revalidate();
      setError(null);
      setDone(null);
      try {
        const savedUrl = localStorage.getItem("boali.medalServer") ?? "";
        const savedUser = localStorage.getItem("boali.medalUser") ?? "";
        const savedPreset = localStorage.getItem("boali.medalPreset") ?? "lan";
        setPresetId(savedPreset);
        setUsername(savedUser);
        if (savedUrl) {
          setServerUrl(savedUrl);
          if (!connected) void doPrepare(savedUrl);
        }
      } catch {
        /* ignore */
      }
    }, 0);
    return () => clearTimeout(t);
    /* connected intentionally excluded — re-login mid-session not needed here */
  }, [open]);

  const pickPreset = useCallback(
    (id: string) => {
      setPresetId(id);
      try {
        localStorage.setItem("boali.medalPreset", id);
      } catch {
        /* ignore */
      }
      if (id === "custom") {
        setServerUrl("");
        setPrep(null);
        setError(null);
        return;
      }
      const preset = MEDAL_SERVERS.find((p) => p.id === id);
      if (preset) {
        setServerUrl(preset.url);
        void doPrepare(preset.url);
      }
    },
    [doPrepare]
  );

  const doRefreshCaptcha = useCallback(async () => {
    if (!prep) return;
    setBusy("refresh");
    setError(null);
    setCaptcha("");
    const mySeq = ++reqSeqRef.current;
    try {
      const res = await fetch(`/api/medal/refresh?sid=${encodeURIComponent(prep.sid)}`, {
        cache: "no-store",
      });
      const data = (await res.json()) as PrepareResult & { error?: string };
      if (reqSeqRef.current !== mySeq) return;
      if (!res.ok) throw new Error(data.error ?? `HTTP ${res.status}`);
      setPrep(data);
      setCaptchaBust((b) => b + 1);
    } catch {
      if (reqSeqRef.current !== mySeq) return;
      setError("دریافت کپچای جدید ناموفق بود.");
    } finally {
      if (reqSeqRef.current === mySeq) setBusy(null);
    }
  }, [prep]);

  const doLogin = useCallback(async () => {
    if (!prep) return;
    setBusy("login");
    setError(null);
    setConnecting(true);
    try {
      const res = await fetch("/api/medal/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sid: prep.sid,
          username: username.trim(),
          password,
          captcha: captcha.trim(),
        }),
      });
      const data = (await res.json()) as {
        ok?: boolean;
        errorFa?: string;
        error?: string;
        reason?: string;
      } & Partial<MedalBridgeInfo>;
      if (res.ok && data.ok) {
        try {
          localStorage.setItem("boali.medalUser", username.trim());
        } catch {
          /* ignore */
        }
        setBridge({
          sid: prep.sid,
          serverName: data.serverName ?? prep.serverName ?? null,
          hospitalName: data.hospitalName ?? prep.hospitalName ?? null,
          username: username.trim(),
          appBase: data.appBase ?? "",
          hasCaptcha: !!data.hasCaptcha,
          loginAt: data.loginAt ?? null,
          validHoursRemaining: data.validHoursRemaining ?? 12,
        });
        setPassword("");
        setCaptcha("");
        return;
      }
      setError(data.errorFa ?? "ورود ناموفق بود.");
      if (data.reason === "captcha" || data.reason === "rejected") {
        await doRefreshCaptcha();
      }
    } catch {
      setError("خطای ارتباط با سرور PACS.");
    } finally {
      setBusy(null);
      setConnecting(false);
    }
  }, [prep, username, password, captcha, doRefreshCaptcha, setBridge, setConnecting]);

  /* study lookup — identical endpoint as the home drawer */
  const doFetchStudy = useCallback(async () => {
    if (!info) return;
    const raw = patientInput.trim();
    if (!raw) {
      setError("لینک PACS یا کد ملی بیمار را وارد کنید.");
      return;
    }
    setFetching(true);
    setError(null);
    setStudy(null);
    setDone(null);
    try {
      const res = await fetch("/api/medal/study", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sid: info.sid, input: raw }),
      });
      const data = (await res.json()) as MedalStudy & {
        ok?: boolean;
        errorFa?: string;
        error?: string;
        expired?: boolean;
      };
      if (res.status === 401 && data.expired) {
        clearBridge();
        setError("نشست پکس منقضی شده — دوباره وارد شوید.");
        return;
      }
      if (!res.ok || !data.ok) {
        throw new Error(data.errorFa ?? data.error ?? `HTTP ${res.status}`);
      }
      setStudy(data);
    } catch (e) {
      setError(e instanceof Error ? e.message.slice(0, 160) : "خطا در دریافت پرونده.");
    } finally {
      setFetching(false);
    }
  }, [info, patientInput, clearBridge]);

  /* download the package and RUN IT IN THIS MODULE — the whole point
   * of the dialog. targetModule pins the study to the current room. */
  const doDownloadAndOpen = useCallback(async () => {
    if (!info || !study?.studyKey) return;
    setDownloading(true);
    setError(null);
    try {
      const res = await fetch("/api/medal/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sid: info.sid,
          pid: study.pid ?? undefined,
          studyKey: study.studyKey,
          hashKey: study.hashKey,
          mode: "0",
        }),
      });
      const data = (await res.json()) as {
        ok?: boolean;
        pid?: string;
        pname?: string | null;
        patientName?: string | null;
        files?: MedalFile[];
        count?: number;
        modality?: string | null;
        errorFa?: string;
        error?: string;
        expired?: boolean;
      };
      if (res.status === 401 && data.expired) {
        clearBridge();
        setError("نشست پکس منقضی شده — دوباره وارد شوید.");
        return;
      }
      if (!res.ok || !data.ok) {
        throw new Error(data.errorFa ?? data.error ?? `HTTP ${res.status}`);
      }
      const dlFiles = data.files ?? [];
      if (dlFiles.length === 0) {
        throw new Error("هیچ فایل دایکامی در پکیج پیدا نشد.");
      }
      setPending({
        sid: info.sid,
        pid: data.pid ?? study.pid ?? "",
        pname: data.pname ?? data.patientName ?? study.pname,
        modality: data.modality ?? study.modality ?? "",
        studyKey: study.studyKey,
        hashKey: study.hashKey,
        files: dlFiles,
        /* stay exactly where the radiologist is — no re-routing */
        targetModule: moduleId,
      });
      setDone(
        `${dlFiles.length} فایل دایکام دریافت شد — در همین ماژول اجرا می‌شود.`
      );
      setStudy(null);
      setPatientInput("");
      /* let the user read the confirmation for a beat, then close —
       * the module room picks the study up from the pending store */
      setTimeout(onClose, 900);
    } catch (e) {
      setError(e instanceof Error ? e.message.slice(0, 200) : "دانلود پکیج دایکام ناموفق بود.");
    } finally {
      setDownloading(false);
    }
  }, [info, study, clearBridge, setPending, moduleId, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-[88] flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      dir="rtl"
    >
      <div className="max-h-[86vh] w-full max-w-md overflow-y-auto rounded-2xl border border-[#253548] bg-[#0f1a29] shadow-2xl">
        {/* header */}
        <div className="flex items-center gap-2.5 border-b border-[#1f2d3e] px-5 py-3.5">
          <span className="flex h-9 w-9 items-center justify-center rounded-xl border border-[#a78bfa]/30 bg-[#241d3a] text-[#a78bfa]">
            <Hospital className="h-4.5 w-4.5" aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <h3 className="text-[15px] font-bold text-[#e8eef5]">دریافت مستقیم از پکس</h3>
            <p dir="rtl" className="truncate text-[10.5px] text-[#8fa3b8]">
              مطالعه مستقیماً در «{moduleTitle}» باز و اجرا می‌شود
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-[#253548] text-[#8fa3b8] transition-colors hover:text-white"
            aria-label="بستن"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        {/* body */}
        <div className="space-y-3 p-5">
          {error && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border border-[#f87171]/30 bg-[#f87171]/10 p-2.5"
            >
              <span className="mt-0.5 text-[#f87171]">⚠</span>
              <p className="min-w-0 break-words text-[11px] text-[#fca5a5]">{error}</p>
            </div>
          )}
          {done && (
            <div
              role="status"
              className="flex items-center gap-2 rounded-xl border border-[#22c55e]/30 bg-[#12251c]/60 p-2.5 text-[11.5px] font-semibold text-[#bbf7d0]"
            >
              ✓ {done}
            </div>
          )}

          {connected && info ? (
            <>
              {/* compact session chip */}
              <div className="flex items-center justify-between gap-2 rounded-xl border border-[#22c55e]/25 bg-[#12251c]/60 p-2.5">
                <div className="flex min-w-0 items-center gap-2">
                  <span className="relative flex h-2 w-2 shrink-0" aria-hidden="true">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#4ade80] opacity-60" />
                    <span className="relative inline-flex h-2 w-2 rounded-full bg-[#4ade80]" />
                  </span>
                  <p className="truncate text-[11.5px] font-semibold text-[#bbf7d0]">
                    {info.hospitalName ?? info.serverName ?? "MedalPACS"} · {info.username}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => {
                    void (async () => {
                      try {
                        await fetch("/api/medal/logout", {
                          method: "POST",
                          headers: { "Content-Type": "application/json" },
                          body: JSON.stringify({ sid: info.sid }),
                        });
                      } catch {
                        /* ignore */
                      }
                      clearBridge();
                    })();
                  }}
                  className="shrink-0 rounded-full border border-[#253548] px-2 py-0.5 text-[9px] font-medium text-[#8fa3b8] transition-colors hover:text-[#fca5a5]"
                >
                  خروج
                </button>
              </div>

              {/* paste-the-link box */}
              <form
                className="space-y-2 rounded-xl border border-[#253548] bg-[#0f1823] p-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  void doFetchStudy();
                }}
              >
                <label
                  htmlFor={`module-pacs-${moduleId}`}
                  className="block text-[11.5px] font-medium text-[#c3d3e2]"
                >
                  لینک MedalWeb یا کد ملی بیمار
                </label>
                <textarea
                  id={`module-pacs-${moduleId}`}
                  dir="ltr"
                  rows={2}
                  value={patientInput}
                  onChange={(e) => setPatientInput(e.target.value)}
                  placeholder="http://192.168.11.201/MedalWeb/Process.aspx?SK=…"
                  spellCheck={false}
                  className="w-full resize-none rounded-lg border border-[#253548] bg-[#141e2a] px-3 py-2 font-mono text-[10.5px] text-[#e8eef5] placeholder:text-[#5a6e82] focus:border-[#a78bfa]/50 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={fetching || downloading}
                  className="flex h-9 w-full items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-[#2dd4bf] to-[#0ea5e9] text-[11.5px] font-bold text-[#0b2430] transition-all hover:brightness-110 active:scale-[0.99] disabled:opacity-50"
                >
                  {fetching ? (
                    <>
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                      <span>در حال جستجوی پرونده…</span>
                    </>
                  ) : (
                    <>
                      <Search className="h-4 w-4" aria-hidden="true" />
                      <span>دریافت پرونده</span>
                    </>
                  )}
                </button>
              </form>

              {/* study card → download straight into this module */}
              {study && (
                <div className="space-y-2 rounded-xl border border-[#a78bfa]/25 bg-[#1a1530]/50 p-3">
                  <div className="flex items-center gap-2">
                    <span
                      className={`flex h-9 w-11 shrink-0 items-center justify-center rounded-lg text-[10.5px] font-bold ${
                        study.modality === "CT"
                          ? "bg-[#0e2a3f] text-[#7ee7f3]"
                          : study.modality === "MG"
                            ? "bg-[#3a1a2e] text-[#f9a8d4]"
                            : "bg-[#223046] text-[#a9bccd]"
                      }`}
                    >
                      {study.modality || "?"}
                    </span>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[12.5px] font-semibold text-[#e8eef5]">
                        {study.pname ?? "بیمار رادیولوژی"}
                      </p>
                      <p className="truncate text-[10px] text-[#8fa3b8]">
                        شناسه: {study.pid ?? "—"}
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void doDownloadAndOpen()}
                    disabled={downloading}
                    className="flex h-9 w-full items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-[#a78bfa] to-[#7c3aed] text-[11.5px] font-bold text-[#f5f3ff] transition-all hover:brightness-110 active:scale-[0.99] disabled:opacity-50"
                  >
                    {downloading ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                        <span>در حال دانلود پکیج دایکام…</span>
                      </>
                    ) : (
                      <>
                        <CloudDownload className="h-4 w-4" aria-hidden="true" />
                        <span>دانلود و اجرا در همین ماژول</span>
                      </>
                    )}
                  </button>
                </div>
              )}
            </>
          ) : (
            <>
              {/* ---------- compact login (same endpoints as the drawer) ---------- */}
              <p className="text-[11.5px] font-medium text-[#c3d3e2]">
                ابتدا به سرور پکس وارد شوید
              </p>
              <div className="grid grid-cols-2 gap-1.5" role="group" aria-label="سرورهای PACS">
                {MEDAL_SERVERS.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => pickPreset(p.id)}
                    aria-pressed={presetId === p.id}
                    className={`h-auto rounded-lg border px-2 py-1.5 text-right transition-all ${
                      presetId === p.id
                        ? "border-[#a78bfa]/60 bg-[#241d3a] text-[#c4b5fd]"
                        : "border-[#253548] bg-[#0f1823] text-[#8fa3b8] hover:border-[#3a4f68] hover:text-[#c3d3e2]"
                    }`}
                  >
                    <span className="block truncate text-[10.5px] font-semibold leading-4">
                      {p.fa}
                    </span>
                    <span
                      dir="ltr"
                      className="block truncate font-mono text-[8.5px] leading-3 opacity-60"
                    >
                      {p.url.replace(/^https?:\/\//, "")}
                    </span>
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => pickPreset("custom")}
                  aria-pressed={presetId === "custom"}
                  className={`col-span-2 h-8 rounded-lg border text-[10.5px] font-medium transition-all ${
                    presetId === "custom"
                      ? "border-[#a78bfa]/60 bg-[#241d3a] text-[#c4b5fd]"
                      : "border-[#253548] bg-[#0f1823] text-[#8fa3b8] hover:text-[#c3d3e2]"
                  }`}
                >
                  آدرس دلخواه…
                </button>
              </div>

              {presetId === "custom" && (
                <form
                  className="flex gap-1.5"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void doPrepare(serverUrl);
                  }}
                >
                  <input
                    dir="ltr"
                    value={serverUrl}
                    onChange={(e) => setServerUrl(e.target.value)}
                    placeholder="http://192.168.1.10/medalweb"
                    spellCheck={false}
                    autoComplete="off"
                    className="h-9 flex-1 rounded-lg border border-[#253548] bg-[#0f1823] px-3 font-mono text-[11px] text-[#e8eef5] placeholder:text-[#5a6e82] focus:border-[#a78bfa]/50 focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={busy !== null}
                    className="h-9 shrink-0 rounded-lg bg-gradient-to-r from-[#a78bfa] to-[#8b5cf6] px-3 text-[11px] font-semibold text-[#1e1b4b] transition-all hover:brightness-110 disabled:opacity-50"
                  >
                    {busy === "prepare" ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                    ) : (
                      "بررسی"
                    )}
                  </button>
                </form>
              )}

              {busy === "prepare" && (
                <div className="flex items-center gap-2 rounded-xl border border-[#253548] bg-[#0f1823] p-2.5 text-[11px] text-[#7dd3fc]">
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  <span>در حال اتصال به سرور پکس و دریافت کپچا…</span>
                </div>
              )}

              {prep && (
                <form
                  className="space-y-2.5 rounded-xl border border-[#253548] bg-[#0f1823] p-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    void doLogin();
                  }}
                >
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`modpacs-user-${moduleId}`}
                      className="block text-[11.5px] font-medium text-[#c3d3e2]"
                    >
                      نام کاربری
                    </label>
                    <input
                      id={`modpacs-user-${moduleId}`}
                      type="text"
                      dir="ltr"
                      value={username}
                      onChange={(e) => setUsername(e.target.value)}
                      autoComplete="username"
                      className="h-9 w-full rounded-lg border border-[#253548] bg-[#141e2a] px-3 text-[12px] text-[#e8eef5] focus:border-[#a78bfa]/50 focus:outline-none"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label
                      htmlFor={`modpacs-pass-${moduleId}`}
                      className="block text-[11.5px] font-medium text-[#c3d3e2]"
                    >
                      رمز عبور
                    </label>
                    <input
                      id={`modpacs-pass-${moduleId}`}
                      type="password"
                      dir="ltr"
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      autoComplete="current-password"
                      className="h-9 w-full rounded-lg border border-[#253548] bg-[#141e2a] px-3 text-[12px] text-[#e8eef5] focus:border-[#a78bfa]/50 focus:outline-none"
                    />
                  </div>

                  {prep.captchaUrl && (
                    <div className="space-y-1.5">
                      <label
                        htmlFor={`modpacs-captcha-${moduleId}`}
                        className="block text-[11.5px] font-medium text-[#c3d3e2]"
                      >
                        کد کپچا
                      </label>
                      <div className="flex items-stretch gap-1.5">
                        <img
                          src={`${prep.captchaUrl}&bust=${captchaBust}`}
                          alt="کد کپچای ورود به PACS"
                          width={150}
                          height={44}
                          className="h-11 w-[150px] shrink-0 rounded-lg border border-[#253548] bg-white object-contain p-0.5"
                        />
                        <button
                          type="button"
                          onClick={() => void doRefreshCaptcha()}
                          disabled={busy !== null}
                          aria-label="کپچای جدید"
                          className="flex h-11 w-10 shrink-0 items-center justify-center rounded-lg border border-[#253548] bg-[#141e2a] text-[#8fa3b8] transition-colors hover:text-white disabled:opacity-50"
                        >
                          {busy === "refresh" ? (
                            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                          ) : (
                            <RefreshCw className="h-4 w-4" aria-hidden="true" />
                          )}
                        </button>
                        <input
                          id={`modpacs-captcha-${moduleId}`}
                          type="text"
                          dir="ltr"
                          value={captcha}
                          onChange={(e) => setCaptcha(e.target.value)}
                          autoComplete="off"
                          placeholder="●●●●"
                          maxLength={12}
                          className="h-11 min-w-0 flex-1 rounded-lg border border-[#253548] bg-[#141e2a] px-3 text-center text-[14px] font-semibold tracking-[0.25em] text-[#e8eef5] focus:border-[#a78bfa]/50 focus:outline-none"
                        />
                      </div>
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={busy !== null || connecting}
                    className="flex h-10 w-full items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-[#a78bfa] to-[#7c3aed] text-[12px] font-bold text-[#f5f3ff] transition-all hover:brightness-110 active:scale-[0.99] disabled:opacity-50"
                  >
                    {busy === "login" || connecting ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                        <span>در حال ورود…</span>
                      </>
                    ) : (
                      <>
                        <Hospital className="h-4 w-4" aria-hidden="true" />
                        <span>ورود به PACS</span>
                      </>
                    )}
                  </button>
                </form>
              )}
            </>
          )}
        </div>

        {/* footer note */}
        <div className="border-t border-[#1f2d3e] px-5 py-2.5">
          <p className="text-[9.5px] leading-relaxed text-[#5a6e82]">
            نشست پکس مشترک است (۱۲ ساعت روی دیسک) — اگر از صفحهٔ اول وارد شده باشید نیازی
            به ورود دوباره نیست. مطالعه پس از دانلود بدون تغییر مسیر، در همین ماژول اجرا
            می‌شود.
          </p>
        </div>
      </div>
    </div>
  );
}
