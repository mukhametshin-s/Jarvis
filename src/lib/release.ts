import { useEffect, useState } from "react";

export const REPO = "mukhametshin-s/Jarvis";
export const REPO_URL = `https://github.com/${REPO}`;
export const INSTALLER_URL = `${REPO_URL}/releases/latest/download/Jarvis-Setup-x64.exe`;
export const CHECKSUM_URL = `${INSTALLER_URL}.sha256`;
export const SCRIPT_URL = `https://raw.githubusercontent.com/${REPO}/main/Install-Jarvis.ps1`;
export const SOURCE_ZIP = `${REPO_URL}/archive/refs/heads/main.zip`;

export interface ReleaseInfo {
  tag: string;
  date: string | null;
  size: number | null;
  sha256: string | null;
  url: string;
  live: boolean;
}

// Значения на случай, если GitHub API недоступен (лимит запросов, офлайн).
const FALLBACK: ReleaseInfo = {
  tag: "v1.1.0",
  date: "2026-12-21T19:12:21Z",
  size: 63700709,
  sha256: "edb5d1981544c2f00bdc0a9ba652d923605b4e98927418af73b8fc7834ff4d32",
  url: `${REPO_URL}/releases/latest`,
  live: false,
};

interface GhAsset {
  name: string;
  size: number;
  digest?: string | null;
}

export function useRelease(): ReleaseInfo & { loading: boolean } {
  const [info, setInfo] = useState<ReleaseInfo>(FALLBACK);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const ctrl = new AbortController();
    fetch(`https://api.github.com/repos/${REPO}/releases/latest`, {
      signal: ctrl.signal,
      headers: { Accept: "application/vnd.github+json" },
    })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((data) => {
        const asset = (data.assets as GhAsset[] | undefined)?.find(
          (a) => a.name === "Jarvis-Setup-x64.exe",
        );
        if (!asset) return;
        setInfo({
          tag: data.tag_name,
          date: data.published_at ?? null,
          size: asset.size,
          sha256: asset.digest?.startsWith("sha256:") ? asset.digest.slice(7) : null,
          url: data.html_url ?? FALLBACK.url,
          live: true,
        });
      })
      .catch(() => undefined)
      .finally(() => setLoading(false));
    return () => ctrl.abort();
  }, []);

  return { ...info, loading };
}

export function formatSize(bytes: number | null) {
  if (!bytes) return "≈ 60 МБ";
  return `${(bytes / 1048576).toFixed(1).replace(".", ",")} МБ`;
}

export function formatDate(iso: string | null) {
  if (!iso) return "";
  return new Date(iso).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "long",
    year: "numeric",
  });
}
