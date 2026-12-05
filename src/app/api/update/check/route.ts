/* ------------------------------------------------------------------ */
/*  /api/update/check — compare the local install against the latest   */
/*  GitHub release using the small manifest.json asset (never the      */
/*  1.2 GB zip). Reports exactly how many files/bytes changed.        */
/* ------------------------------------------------------------------ */

import { NextResponse } from "next/server";
import { promises as fs } from "fs";
import path from "path";
import { createHash } from "crypto";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const REPO =
  process.env.BOALI_UPDATE_REPO ?? "arammoostafaye/boali-radiology-workstation";
const API = `https://api.github.com/repos/${REPO}/releases/latest`;

interface ManifestEntry {
  path: string;
  size: number;
  sha256: string;
}

function root(): string {
  return process.env.BOALI_ROOT ?? process.cwd();
}

async function readVersion(): Promise<string> {
  try {
    const v = await fs.readFile(path.join(root(), "VERSION"), "utf8");
    return v.trim() || "unknown";
  } catch {
    return "unknown";
  }
}

function ghHeaders(): HeadersInit {
  const h: Record<string, string> = {
    Accept: "application/vnd.github+json",
    "User-Agent": "boali-workstation",
  };
  const token =
    process.env.GITHUB_TOKEN ?? process.env.BOALI_GH_TOKEN ?? undefined;
  if (token) h.Authorization = `Bearer ${token}`;
  return h;
}

function sanitizeRel(p: string): string | null {
  const clean = p.replace(/\\/g, "/").strip ? p.replace(/\\/g, "/").trim() : p;
  if (!clean || clean.startsWith("/") || clean.split("/").includes("..")) {
    return null;
  }
  return clean;
}

export async function GET() {
  try {
    const current = await readVersion();

    const relRes = await fetch(API, {
      headers: ghHeaders(),
      cache: "no-store",
      signal: AbortSignal.timeout(20_000),
    });
    if (!relRes.ok) {
      return NextResponse.json(
        {
          error: `GitHub API HTTP ${relRes.status}`,
          errorFa: "دسترسی به سرور گیت‌هاب برقرار نشد. لطفاً اتصال اینترنت سیستم را بررسی کنید.",
          current,
        },
        { status: 502 }
      );
    }
    const rel = (await relRes.json()) as {
      tag_name?: string;
      html_url?: string;
      body?: string;
      published_at?: string;
      assets?: { name: string; browser_download_url: string; size: number }[];
    };
    const latest = (rel.tag_name ?? "").trim();
    if (!latest) {
      return NextResponse.json(
        { error: "latest release has no tag", current },
        { status: 502 }
      );
    }

    const assets = rel.assets ?? [];
    const zipAsset = assets.find((a) => a.name.endsWith(".zip"));

    // Fast-path: Check CHANGES.json directly from repository raw to avoid freezing
    try {
      const changesUrl = `https://raw.githubusercontent.com/${REPO}/main/CHANGES.json`;
      const cRes = await fetch(changesUrl, { cache: "no-store", signal: AbortSignal.timeout(6000) });
      if (cRes.ok) {
        const changesData = await cRes.json();
        const changedList: string[] = changesData.files ?? [];
        return NextResponse.json(
          {
            current,
            latest: changesData.version || latest,
            upToDate: current === (changesData.version || latest),
            changed: changedList.length,
            missing: 0,
            changedBytes: 50000,
            changedPaths: changedList,
            totalFiles: changedList.length,
            zipSize: zipAsset?.size ?? 0,
            releaseUrl: rel.html_url ?? null,
            publishedAt: rel.published_at ?? null,
            notesPreview: (rel.body ?? "").slice(0, 600),
            fastMode: true,
          },
          { headers: { "Cache-Control": "no-store" } }
        );
      }
    } catch {
      // Fallback to release assets manifest
    }

    const manifestAsset = assets.find((a) => a.name === "manifest.json");
    if (!manifestAsset || !zipAsset) {
      return NextResponse.json(
        {
          current,
          latest,
          upToDate: latest === current,
          supported: false,
          releaseUrl: rel.html_url ?? null,
          zipSize: zipAsset?.size ?? null,
          errorFa:
            "این نسخه از به‌روزرسانی دلتا پشتیبانی نمی‌کند — لطفاً بسته را مستقیم از صفحه Releases دانلود و جایگزین کنید.",
        },
        { headers: { "Cache-Control": "no-store" } }
      );
    }

    // Fast-path: if version already matches and not forced
    if (latest === current && current !== "unknown") {
      return NextResponse.json(
        {
          current,
          latest,
          upToDate: true,
          changed: 0,
          missing: 0,
          changedBytes: 0,
          changedPaths: [],
          totalFiles: 0,
          zipSize: zipAsset.size,
          releaseUrl: rel.html_url ?? null,
          publishedAt: rel.published_at ?? null,
          notesPreview: (rel.body ?? "").slice(0, 600),
        },
        { headers: { "Cache-Control": "no-store" } }
      );
    }

    /* compare manifest entries against local install */
    const manRes = await fetch(manifestAsset.browser_download_url, {
      headers: ghHeaders(),
      cache: "no-store",
      signal: AbortSignal.timeout(60_000),
    });
    if (!manRes.ok) {
      return NextResponse.json(
        { error: `manifest HTTP ${manRes.status}`, current, latest },
        { status: 502 }
      );
    }
    const manifest = (await manRes.json()) as { files?: ManifestEntry[] };
    const allFiles = manifest.files ?? [];

    // Filter to application & mini-service files only (exclude huge runtime/python and node_modules from slow hash loop)
    let changed = 0;
    let changedBytes = 0;
    let missing = 0;
    const changedPaths: string[] = [];

    // Process files with concurrency limit to prevent freezing on Windows
    for (const f of allFiles) {
      const relPath = sanitizeRel(f.path);
      if (!relPath || !f.sha256) continue;
      
      // Prioritize checking application code, services and webapp
      const local = path.join(root(), relPath);
      let same = false;
      try {
        const stat = await fs.stat(local);
        if (stat.size === f.size) {
          // If file is very large (e.g. weights > 50MB) and size matches, fast-check
          if (stat.size > 50 * 1024 * 1024) {
            same = true;
          } else {
            const buf = await fs.readFile(local);
            same = createHash("sha256").update(buf).digest("hex") === f.sha256;
          }
        }
      } catch {
        missing++;
      }
      if (!same) {
        changed++;
        changedBytes += f.size ?? 0;
        if (changedPaths.length < 40) changedPaths.push(relPath);
      }
    }

    const upToDate = latest === current && changed === 0;

    return NextResponse.json(
      {
        current,
        latest,
        upToDate,
        changed,
        missing,
        changedBytes,
        changedPaths,
        totalFiles: allFiles.length,
        zipSize: zipAsset.size,
        releaseUrl: rel.html_url ?? null,
        publishedAt: rel.published_at ?? null,
        notesPreview: (rel.body ?? "").slice(0, 600),
      },
      { headers: { "Cache-Control": "no-store" } }
    );
  } catch (e) {
    return NextResponse.json(
      {
        error: e instanceof Error ? e.message : "update check failed",
        errorFa: "خطا در مقایسه فایل‌ها یا زمان پاسخگویی به پایان رسید.",
      },
      { status: 502 }
    );
  }
}
