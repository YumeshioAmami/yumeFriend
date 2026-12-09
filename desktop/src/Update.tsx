import { useCallback, useEffect, useRef, useState } from "react";
import { build } from "../package.json";

export const DEFAULT_UPDATE_URL = build.publish.url;

export function useUpdate() {
  const [info, setInfo] = useState<{ version: string; notes: string } | null>(null);
  const [prompt, setPrompt] = useState(false);
  const [checking, setChecking] = useState(false);
  const [percent, setPercent] = useState<number | null>(null);
  const [downloaded, setDownloaded] = useState(false);
  const [message, setMessage] = useState("");
  const busy = useRef(false);

  useEffect(() => window.yumeFriend?.onUpdateStatus?.((status) => {
    if (status.state === "downloading") setPercent(Math.round(status.percent ?? 0));
  }), []);

  const check = useCallback(async (url: string, atStartup = false) => {
    const checkUpdate = window.yumeFriend?.checkUpdate;
    if (!checkUpdate || busy.current) return;
    busy.current = true;
    setChecking(true);
    setInfo(null);
    setDownloaded(false);
    setMessage("");
    try {
      const available = await checkUpdate(url.trim() || DEFAULT_UPDATE_URL);
      setInfo(available);
      if (available && atStartup) setPrompt(true);
      if (!available && !atStartup) setMessage("已是最新版本");
    } catch (error) {
      setMessage(String(error));
    } finally {
      busy.current = false;
      setChecking(false);
    }
  }, []);

  async function download() {
    const downloadUpdate = window.yumeFriend?.downloadUpdate;
    if (!info || !downloadUpdate || busy.current || downloaded) return;
    busy.current = true;
    setMessage("");
    setPercent(0);
    try {
      await downloadUpdate();
      setDownloaded(true);
    } catch (error) {
      setMessage(String(error));
    } finally {
      busy.current = false;
      setPercent(null);
    }
  }

  return { info, prompt, setPrompt, checking, percent, downloaded, message, check, download };
}

type Update = ReturnType<typeof useUpdate>;

const buttonClass = "rounded border border-[var(--border)] px-3 py-1.5 text-xs text-[var(--text)] disabled:opacity-50";

export function UpdateSummary({ update }: { update: Update }) {
  return (
    <div className="space-y-2 text-sm text-[var(--text)]">
      {update.info && (
        <p className="max-h-[40vh] overflow-auto whitespace-pre-wrap break-words">
          {update.info.notes || "暂无更新摘要"}
        </p>
      )}
      {update.percent !== null && (
        <div className="flex items-center gap-2">
          <progress className="w-full accent-[var(--accent)]" aria-label="下载进度" value={update.percent} max={100} />
          <span>{update.percent}%</span>
        </div>
      )}
      {update.message && <p role="status" className="break-words text-xs text-[var(--muted)]">{update.message}</p>}
    </div>
  );
}

export function UpdateAction({ update, label }: { update: Update; label: string }) {
  if (!update.info || update.checking) return null;
  return update.downloaded ? (
    <button type="button" className={buttonClass} onClick={() => void window.yumeFriend?.installUpdate?.()}>
      安装并重启
    </button>
  ) : (
    <button type="button" className={buttonClass} disabled={update.percent !== null} onClick={() => void update.download()}>
      {label}
    </button>
  );
}

export function UpdatePrompt({ update }: { update: Update }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (update.prompt) dialog.current?.showModal();
  }, [update.prompt]);

  if (!update.prompt) return null;

  return (
    <dialog
      ref={dialog}
      aria-labelledby="update-title"
      className="modal-card m-auto w-[460px] backdrop:bg-black/30"
      onCancel={(event) => {
        event.preventDefault();
        update.setPrompt(false);
      }}
    >
      <h2 id="update-title" className="mb-3 text-base font-medium text-[var(--text)]">发现新版本 {update.info?.version}</h2>
      <UpdateSummary update={update} />
      <div className="mt-4 flex justify-end gap-2">
        <button type="button" className={buttonClass} onClick={() => update.setPrompt(false)}>稍后再说</button>
        <UpdateAction update={update} label="立即更新" />
      </div>
    </dialog>
  );
}
