import { useEffect, useState } from "react";
import {
  getStudySummaries, linkStudySummary, setStudySummaryGrant, syncStudySummaries,
  type Friend, type StudySummaries,
} from "./api";

const buttonStyle = "rounded border border-[var(--border)] px-2 py-1 text-xs disabled:opacity-40";

export function StudySummarySettings({ peerId, friends, host, port }: {
  peerId: string;
  friends: Friend[];
  host: string;
  port: number;
}) {
  const [summaries, setSummaries] = useState<StudySummaries | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  useEffect(() => {
    let mounted = true;
    void getStudySummaries(peerId).then(
      (data) => { if (mounted) setSummaries(data); },
      (error: unknown) => { if (mounted) setStatus(String(error)); },
    );
    return () => { mounted = false; };
  }, [peerId]);

  async function change(action: () => Promise<void>, success = "") {
    setBusy(true);
    setStatus("");
    try {
      await action();
      setSummaries(await getStudySummaries(peerId));
      setStatus(success);
    } catch (reason) {
      setStatus(String(reason));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 space-y-3 rounded-xl border border-[var(--border)] p-3 text-xs">
      <button type="button" className={buttonStyle} disabled={busy}
        onClick={() => void change(() => syncStudySummaries(peerId, host, port), "摘要同步完成")}>
        同步摘要
      </button>
      {status && <p role="status" className="text-[var(--muted)]">{status}</p>}
      {summaries && <>
        <section>
          <h4 className="mb-1 text-[var(--muted)]">授权共享伙伴摘要</h4>
          {friends.map((friend) => {
            const shared = summaries.outgoing.some((item) => item.friend_id === friend.id);
            return <label key={friend.id} className="flex items-center gap-2 py-0.5">
              <input type="checkbox" checked={shared} disabled={busy}
                onChange={(event) => void change(() => setStudySummaryGrant(peerId, friend.id, event.target.checked))} />
              {friend.name}
            </label>;
          })}
        </section>
        <section>
          <h4 className="mb-1 text-[var(--muted)]">收到的学习摘要</h4>
          {summaries.incoming.length === 0 && <p className="text-[var(--muted)]">暂无摘要</p>}
          {summaries.incoming.map((item) => <div key={item.id} className="my-2 space-y-1">
            <p className="whitespace-pre-wrap">{item.content}</p>
            <select aria-label="关联到伙伴" className={buttonStyle} value={item.friend_id ?? ""} disabled={busy}
              onChange={(event) => void change(() => linkStudySummary(peerId, item.remote_friend_id, event.target.value))}>
              <option value="" disabled>关联到伙伴</option>
              {friends.map((friend) => <option key={friend.id} value={friend.id}>{friend.name}</option>)}
            </select>
          </div>)}
        </section>
      </>}
    </div>
  );
}
