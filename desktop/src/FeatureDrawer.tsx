import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import {
  assetUrl,
  createMemory,
  createSample,
  createSchedule,
  createThought,
  createVisualPack,
  clearLogs,
  deleteDocument,
  deleteFile,
  deleteMemory,
  deleteSample,
  deleteSchedule,
  deleteThought,
  deleteVisualPack,
  doneThought,
  getLife,
  saveSetting,
  getLogs,
  getStyle,
  listDocuments,
  listFiles,
  listMemories,
  listMemoryEvents,
  listSamples,
  listStyleEvents,
  listSchedules,
  listThoughts,
  listVisualPacks,
  listVoices,
  moveFile,
  patchFriend,
  pauseLife,
  polishPersona,
  readFile,
  resumeLife,
  rollbackStyle,
  resetStyle,
  saveStyleChanges,
  searchDocuments,
  settleSchedule,
  uploadDocument,
  uploadAsset,
  updateMemory,
  updateSchedule,
  updateThought,
  writeFile,
  type Document,
  type ExpressionSample,
  type FileItem,
  type Friend,
  type LifeState,
  type Memory,
  type MemoryEvent,
  type Schedule,
  type SearchHit,
  type StyleChangeInput,
  type StyleEvent,
  type StyleProfile,
  type StyleSectionKey,
  type Thought,
  type Voice,
  type VisualPack,
} from "./api";
import { useApp, type Panel } from "./store";
import { Live2DCharacter } from "./Live2DCharacter";

const panelTitles: Record<Exclude<Panel, null>, string> = {
  memory: "记忆",
  schedule: "日程",
  knowledge: "知识",
  life: "生活",
  persona: "人格",
  logs: "日志",
};

function Drawer({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <aside className="drawer">
      <div className="drawer-head">
        <span className="text-sm font-medium text-[var(--text)]">{title}</span>
        <button className="text-xs text-[var(--muted)] hover:text-[var(--text)]" onClick={onClose}>
          关闭
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-4">{children}</div>
    </aside>
  );
}

const MEMORY_LAYERS = ["pinned", "permanent", "long_term", "short_term"] as const;
const MEMORY_LAYER_LABEL: Record<string, string> = {
  pinned: "钉住",
  permanent: "永久",
  long_term: "长期",
  short_term: "短期",
};
const MEMORY_LAYER_HINT: Record<string, string> = {
  pinned: "用户明确要求记住的，每轮都注入",
  permanent: "过一年也成立的事实",
  long_term: "这阵子的状态、计划和经历",
  short_term: "只在这几天有意义，7 天后过期",
};
const MEMORY_SORTS = [
  { key: "recent", label: "最近提起" },
  { key: "importance", label: "重要度" },
  { key: "created", label: "写入时间" },
] as const;

function shortDay(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
}

function shortTime(value: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? ""
    : date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function eventJson(raw: string | null): Record<string, unknown> {
  if (!raw) return {};
  try {
    const value = JSON.parse(raw);
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}

function describeMemoryEvent(event: MemoryEvent): string {
  const before = eventJson(event.before_json);
  const after = eventJson(event.after_json);
  if (event.action === "create") return "记下了一条新记忆";
  if (event.action === "delete") return "删掉了一条记忆";
  const parts: string[] = [];
  if (typeof before.layer === "string" && typeof after.layer === "string" && before.layer !== after.layer) {
    parts.push(`层：${MEMORY_LAYER_LABEL[before.layer] ?? before.layer} → ${MEMORY_LAYER_LABEL[after.layer] ?? after.layer}`);
  }
  if (typeof after.content === "string" && before.content !== after.content) {
    parts.push(after.reason === "dedup_merge" ? "内容：去重合并（换成了新说法）" : "改了内容");
  }
  if (before.importance !== undefined && after.importance !== undefined && before.importance !== after.importance) {
    parts.push(`重要度 ${before.importance} → ${after.importance}`);
  }
  return parts.length ? parts.join(" · ") : "改了这条记忆";
}

function memoryEventText(event: MemoryEvent): string {
  const after = eventJson(event.after_json);
  const before = eventJson(event.before_json);
  return typeof after.content === "string"
    ? after.content
    : typeof before.content === "string"
      ? before.content
      : "";
}

function MemoryRow({
  memory,
  onChanged,
  onError,
}: {
  memory: Memory;
  onChanged: () => Promise<void>;
  onError: (message: string) => void;
}) {
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const [editing, setEditing] = useState(false);
  const [content, setContent] = useState(memory.content);
  const [importance, setImportance] = useState(memory.importance);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (editing) editorRef.current?.focus();
  }, [editing]);

  const save = async () => {
    setBusy(true);
    onError("");
    try {
      await updateMemory(memory.id, { content, importance });
      setEditing(false);
      await onChanged();
    } catch (reason) {
      onError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    setBusy(true);
    onError("");
    try {
      await deleteMemory(memory.id);
      await onChanged();
    } catch (reason) {
      onError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  const changeLayer = async (next: Memory["layer"]) => {
    if (next === memory.layer) return;
    setBusy(true);
    onError("");
    try {
      await updateMemory(memory.id, { layer: next });
      await onChanged();
    } catch (reason) {
      onError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  if (editing) {
    return (
      <div className="rounded border border-stone-300 bg-white/70 p-2">
        <textarea
          ref={editorRef}
          className="h-20 w-full resize-none rounded border border-stone-300 px-2 py-1.5 text-sm"
          value={content}
          onChange={(event) => setContent(event.target.value)}
        />
        <div className="mt-1 flex items-center gap-2 text-xs text-stone-500">
          重要度
          <input
            type="range"
            min={0}
            max={1}
            step={0.1}
            value={importance}
            onChange={(event) => setImportance(Number(event.target.value))}
          />
          <span className="w-6 tabular-nums">{importance.toFixed(1)}</span>
          <button
            className="ml-auto rounded bg-stone-800 px-2.5 py-1 text-white disabled:opacity-40"
            disabled={busy || !content.trim()}
            onClick={() => void save()}
          >
            保存
          </button>
          <button
            className="rounded border border-stone-300 px-2.5 py-1"
            onClick={() => {
              setContent(memory.content);
              setImportance(memory.importance);
              setEditing(false);
            }}
          >
            取消
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="group flex items-start gap-2 rounded border border-stone-200 p-2">
      <p className="flex-1 whitespace-pre-wrap break-words text-sm text-stone-800">{memory.content}</p>
      <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
        <select
          value={memory.layer}
          disabled={busy}
          title={MEMORY_LAYER_HINT[memory.layer]}
          onChange={(event) => void changeLayer(event.target.value)}
          className="rounded border border-stone-300 bg-white px-1 py-0.5 text-[11px] text-stone-600"
        >
          {MEMORY_LAYERS.map((key) => (
            <option key={key} value={key}>
              {MEMORY_LAYER_LABEL[key]}
            </option>
          ))}
        </select>
        {memory.tag === "notebook" && (
          <span className="rounded bg-stone-100 px-1 text-[10px] text-stone-500">我告诉它的</span>
        )}
        <span className="text-[10px] text-stone-400">近 {shortDay(memory.refreshed_at)}</span>
        <button className="text-xs text-stone-500" onClick={() => setEditing(true)}>
          编辑
        </button>
        <button className="text-xs text-red-500 disabled:opacity-40" disabled={busy} onClick={() => void remove()}>
          删除
        </button>
      </div>
    </div>
  );
}

function MemoryPanel({ friendId }: { friendId: string }) {
  const PAGE_SIZE = 50;
  const errorRef = useRef<HTMLDivElement>(null);
  const [view, setView] = useState<"memories" | "events">("memories");
  const [items, setItems] = useState<Memory[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [layer, setLayer] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"recent" | "importance" | "created">("recent");
  const [loading, setLoading] = useState(true);
  const [moreBusy, setMoreBusy] = useState(false);
  const [draft, setDraft] = useState("");
  const [draftLayer, setDraftLayer] = useState("pinned");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [events, setEvents] = useState<MemoryEvent[]>([]);
  const [eventsBusy, setEventsBusy] = useState(false);

  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  const load = useCallback(
    async (offset: number, append: boolean) => {
      try {
        const page = await listMemories(friendId, {
          layer: layer || undefined,
          search: search || undefined,
          sort,
          limit: PAGE_SIZE,
          offset,
        });
        setItems((previous) => (append ? [...previous, ...page.items] : page.items));
        setTotal(page.total);
        setCounts(page.layer_counts ?? {});
        setError("");
      } catch (reason) {
        setError(String(reason));
      } finally {
        setLoading(false);
      }
    },
    [friendId, layer, search, sort],
  );

  const loadEvents = useCallback(async () => {
    setEventsBusy(true);
    try {
      const result = await listMemoryEvents(friendId);
      setEvents(result.items);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setEventsBusy(false);
    }
  }, [friendId]);

  useEffect(() => {
    setLoading(true);
    const timer = window.setTimeout(() => void load(0, false), 220);
    return () => window.clearTimeout(timer);
  }, [load]);

  const add = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await createMemory(friendId, { content: text, layer: draftLayer });
      setDraft("");
      setNote(result.merged ? "这件事它已经记过了，我给它合并了" : "记下了");
      await load(0, false);
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  const hasMore = items.length < total;
  const allCount = Object.values(counts).reduce((sum, value) => sum + value, 0);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-1.5">
        <button
          className={`rounded-full border px-2.5 py-0.5 text-xs ${
            view === "memories" ? "border-stone-700 text-stone-800" : "border-stone-300 text-stone-500"
          }`}
          onClick={() => setView("memories")}
        >
          记忆 {total}
        </button>
        <button
          className={`rounded-full border px-2.5 py-0.5 text-xs ${
            view === "events" ? "border-stone-700 text-stone-800" : "border-stone-300 text-stone-500"
          }`}
          onClick={() => {
            setView("events");
            void loadEvents();
          }}
        >
          改动 {events.length}
        </button>
        <span className="ml-1 text-[11px] text-stone-400">
          {view === "events" ? "谁动过哪条记忆、旧值到新值" : "每层是什么意思，指上去有提示"}
        </span>
      </div>

      {error && (
        <div ref={errorRef} role="alert" className="text-xs text-red-600">
          {error}
        </div>
      )}

      {view === "events" ? (
        <div className="space-y-2">
          {eventsBusy && <p className="py-8 text-center text-xs text-stone-400">加载中…</p>}
          {!eventsBusy && events.length === 0 && (
            <p className="py-8 text-center text-xs text-stone-400">还没有改动记录</p>
          )}
          {events.map((event) => (
            <div key={event.id} className="flex items-start gap-2 rounded border border-stone-200 p-2">
              <span className="shrink-0 rounded-full border border-stone-300 px-1.5 text-[10px] text-stone-500">
                {{ agent: "她", system: "系统", user: "你" }[event.actor] ?? event.actor}
              </span>
              <div className="min-w-0 flex-1">
                <p className="text-sm text-stone-800">{describeMemoryEvent(event)}</p>
                {memoryEventText(event) && (
                  <p className="mt-0.5 whitespace-pre-wrap break-words text-xs text-stone-400">
                    {memoryEventText(event)}
                  </p>
                )}
                <p className="mt-0.5 text-[10px] text-stone-400">{shortTime(event.created_at)}</p>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <>
          <div className="flex items-center gap-2">
            <input
              className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
              placeholder="搜内容（比如「生日」「Rust」）"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            <div className="flex shrink-0 items-center gap-1 text-[11px] text-stone-500">
              排
              {MEMORY_SORTS.map((option) => (
                <button
                  key={option.key}
                  className={`rounded-full border px-2 py-0.5 ${
                    sort === option.key ? "border-stone-700 text-stone-800" : "border-stone-300 text-stone-500"
                  }`}
                  onClick={() => setSort(option.key)}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <button
              className={`rounded-full border px-2.5 py-0.5 text-xs ${
                layer === "" ? "border-stone-700 text-stone-800" : "border-stone-300 text-stone-500"
              }`}
              onClick={() => setLayer("")}
            >
              全部 {allCount}
            </button>
            {MEMORY_LAYERS.map((key) => (
              <button
                key={key}
                title={MEMORY_LAYER_HINT[key]}
                className={`rounded-full border px-2.5 py-0.5 text-xs ${
                  layer === key ? "border-stone-700 text-stone-800" : "border-stone-300 text-stone-500"
                }`}
                onClick={() => setLayer(key)}
              >
                {MEMORY_LAYER_LABEL[key]} {counts[key] ?? 0}
              </button>
            ))}
          </div>

          <form
            className="flex items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void add();
            }}
          >
            <input
              className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1.5 text-sm"
              placeholder="往它的记事本里写一条（它下次就会记得）"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
            />
            <select
              className="rounded border border-stone-300 px-2 py-1.5 text-xs"
              value={draftLayer}
              onChange={(event) => setDraftLayer(event.target.value)}
            >
              {MEMORY_LAYERS.map((key) => (
                <option key={key} value={key}>
                  {MEMORY_LAYER_LABEL[key]}
                </option>
              ))}
            </select>
            <button
              className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white disabled:opacity-40"
              disabled={busy || !draft.trim()}
            >
              写入
            </button>
          </form>
          {note && <p className="text-xs text-stone-500">{note}</p>}
          {layer && <p className="text-[11px] text-stone-400">{MEMORY_LAYER_HINT[layer]}</p>}

          <div className="space-y-2">
            {loading && <p className="py-8 text-center text-xs text-stone-400">加载中…</p>}
            {!loading && items.length === 0 && (
              <p className="py-8 text-center text-xs text-stone-400">
                {search || layer ? "这个条件下没有记忆" : "它现在还什么都不记得 —— 多聊聊，或者在上面写一条"}
              </p>
            )}
            {!loading &&
              items.map((memory) => (
                <MemoryRow
                  key={memory.id}
                  memory={memory}
                  onChanged={() => load(0, false)}
                  onError={setError}
                />
              ))}
            {!loading && hasMore && (
              <button
                className="w-full rounded border border-dashed border-stone-300 py-2 text-xs text-stone-500 disabled:opacity-40"
                disabled={moreBusy}
                onClick={() => {
                  setMoreBusy(true);
                  void load(items.length, true).finally(() => setMoreBusy(false));
                }}
              >
                {moreBusy ? "加载中…" : `加载更多（还有 ${total - items.length} 条）`}
              </button>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function SchedulePanel({ friendId }: { friendId: string }) {
  const editorRef = useRef<HTMLInputElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const [items, setItems] = useState<Schedule[]>([]);
  const [title, setTitle] = useState("");
  const [date, setDate] = useState("");
  const [time, setTime] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  const load = async () => {
    try {
      const result = await listSchedules(friendId);
      setItems(result.items);
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load();
  }, [friendId]);

  return (
    <div className="space-y-4">
      <form
        className="space-y-2"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!title.trim() || !date) return;
          setError("");
          const data = {
            title: title.trim(),
            date_local: date,
            time_local: time || null,
          };
          try {
            if (editingId) {
              await updateSchedule(editingId, data);
            } else {
              await createSchedule(friendId, data);
            }
            setTitle("");
            setDate("");
            setTime("");
            setEditingId(null);
            await load();
          } catch (reason) {
            setError(String(reason));
          }
        }}
      >
        <input
          ref={editorRef}
          className="w-full rounded border border-stone-300 px-2 py-1.5 text-sm"
          placeholder="日程标题"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
        <div className="flex gap-2">
          <input
            type="date"
            className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
            value={date}
            onChange={(event) => setDate(event.target.value)}
          />
          <input
            type="time"
            className="w-28 rounded border border-stone-300 px-2 py-1.5 text-xs"
            value={time}
            onChange={(event) => setTime(event.target.value)}
          />
          <button className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white">
            {editingId ? "保存" : "添加"}
          </button>
        </div>
      </form>
      {error && <div ref={errorRef} role="alert" className="text-xs text-red-600">{error}</div>}
      <div className="space-y-2">
        {items.map((item) => (
          <div key={item.id} className="rounded border border-stone-200 p-2">
            <div className="text-sm text-stone-800">{item.title}</div>
            <div className="mt-1 text-xs text-stone-400">
              {item.date_local} {item.time_local ?? ""} · {item.state}
            </div>
            <div className="mt-2 flex gap-2 text-xs">
              <button
                className="text-stone-500"
                onClick={() => {
                  setEditingId(item.id);
                  setTitle(item.title);
                  setDate(item.date_local);
                  setTime(item.time_local ?? "");
                  setError("");
                  editorRef.current?.focus();
                  editorRef.current?.scrollIntoView({ block: "center" });
                }}
              >
                编辑
              </button>
              {item.state === "pending" && (
                <>
                  <button
                    className="text-stone-500"
                    onClick={async () => {
                      setError("");
                      try {
                        await settleSchedule(item.id, "done");
                        await load();
                      } catch (reason) {
                        setError(String(reason));
                      }
                    }}
                  >
                    完成
                  </button>
                  <button
                    className="text-stone-500"
                    onClick={async () => {
                      setError("");
                      try {
                        await settleSchedule(item.id, "dropped");
                        await load();
                      } catch (reason) {
                        setError(String(reason));
                      }
                    }}
                  >
                    放弃
                  </button>
                </>
              )}
              <button
                className="text-red-500"
                onClick={async () => {
                  setError("");
                  try {
                    await deleteSchedule(item.id);
                    if (editingId === item.id) {
                      setEditingId(null);
                      setTitle("");
                      setDate("");
                      setTime("");
                    }
                    await load();
                  } catch (reason) {
                    setError(String(reason));
                  }
                }}
              >
                删除
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ThoughtPanel({ friendId }: { friendId: string }) {
  const editorRef = useRef<HTMLTextAreaElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const [items, setItems] = useState<Thought[]>([]);
  const [content, setContent] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  const load = async () => {
    try {
      const result = await listThoughts(friendId);
      setItems(result.items);
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load();
  }, [friendId]);

  return (
    <div className="space-y-4">
      <form
        className="space-y-2"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!content.trim()) return;
          setError("");
          try {
            if (editingId) {
              await updateThought(editingId, { content });
            } else {
              await createThought(friendId, { content });
            }
            setContent("");
            setEditingId(null);
            await load();
          } catch (reason) {
            setError(String(reason));
          }
        }}
      >
        <textarea
          ref={editorRef}
          className="h-20 w-full resize-none rounded border border-stone-300 px-2 py-1.5 text-sm"
          placeholder="写一张小纸条……"
          value={content}
          onChange={(event) => setContent(event.target.value)}
        />
        <button className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white">
          {editingId ? "保存" : "添加"}
        </button>
      </form>
      {error && <div ref={errorRef} role="alert" className="text-xs text-red-600">{error}</div>}
      <div className="space-y-2">
        {items.map((item) => (
          <div key={item.id} className="rounded border border-stone-200 p-2">
            <div className="whitespace-pre-wrap text-sm text-stone-800">{item.content}</div>
            <div className="mt-1 text-xs text-stone-400">{item.state}</div>
            <div className="mt-2 flex gap-2 text-xs">
              <button
                className="text-stone-500"
                onClick={() => {
                  setEditingId(item.id);
                  setContent(item.content);
                  setError("");
                  editorRef.current?.focus();
                  editorRef.current?.scrollIntoView({ block: "center" });
                }}
              >
                编辑
              </button>
              {item.state === "pending" && (
                <button
                  className="text-stone-500"
                  onClick={async () => {
                    setError("");
                    try {
                      await doneThought(item.id);
                      await load();
                    } catch (reason) {
                      setError(String(reason));
                    }
                  }}
                >
                  处理
                </button>
              )}
              <button
                className="text-red-500"
                onClick={async () => {
                  setError("");
                  try {
                    await deleteThought(item.id);
                    if (editingId === item.id) {
                      setEditingId(null);
                      setContent("");
                    }
                    await load();
                  } catch (reason) {
                    setError(String(reason));
                  }
                }}
              >
                删除
              </button>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

const STYLE_SECTIONS: StyleSectionKey[] = ["length", "tone", "diction", "structure", "situations", "keep"];
const STYLE_LABELS: Record<StyleSectionKey, string> = {
  length: "长度",
  tone: "语气",
  diction: "用词和口癖",
  structure: "解释和结构",
  situations: "不同场景",
  keep: "做得好的地方",
};
const STYLE_LIMITS: Record<StyleSectionKey, number> = {
  length: 3,
  tone: 4,
  diction: 4,
  structure: 3,
  situations: 4,
  keep: 3,
};
type StyleDraftLine = { id: string; text: string; hits: number; isNew: boolean };
type StyleDraft = Record<StyleSectionKey, StyleDraftLine[]>;

function styleDraft(profile: StyleProfile | null): StyleDraft {
  const next = {} as StyleDraft;
  for (const section of STYLE_SECTIONS) {
    next[section] = (profile?.profile.sections[section] ?? []).map((line) => ({
      id: line.id,
      text: line.text,
      hits: line.hits,
      isNew: false,
    }));
  }
  return next;
}

function styleEventLabel(event: StyleEvent): string {
  if (event.event_type === "manual") return "手动编辑";
  if (event.event_type === "reset") return "清空档案";
  if (event.event_type === "rollback") return "回滚";
  if (event.event_type === "fallback") return "保守兜底";
  return "她学到一条";
}

function styleEventSummary(event: StyleEvent): string {
  if (event.summary) return event.summary;
  let changes: Array<Record<string, unknown>> = event.changes ?? [];
  if (!changes.length && event.changes_json) {
    try {
      const parsed = JSON.parse(event.changes_json);
      if (Array.isArray(parsed)) changes = parsed;
    } catch {
      changes = [];
    }
  }
  const parts = changes.map((item) => {
    const section = String(item.section ?? "");
    const lesson = String(item.lesson ?? "").trim();
    return lesson ? `${STYLE_LABELS[section as StyleSectionKey] ?? section}：${lesson}` : `${section} ${item.action ?? ""}`;
  });
  return parts.filter(Boolean).join("；") || "一次修改";
}

function StylePanel({ friendId }: { friendId: string }) {
  const errorRef = useRef<HTMLDivElement>(null);
  const [profile, setProfile] = useState<StyleProfile | null>(null);
  const [draft, setDraft] = useState<StyleDraft>(() => styleDraft(null));
  const [events, setEvents] = useState<StyleEvent[]>([]);
  const [samples, setSamples] = useState<ExpressionSample[]>([]);
  const [sampleText, setSampleText] = useState("");
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState("");
  const [error, setError] = useState("");
  const [showEvents, setShowEvents] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);

  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  const load = async () => {
    try {
      const [style, sampleResult, eventResult] = await Promise.all([
        getStyle(friendId),
        listSamples(friendId),
        listStyleEvents(friendId),
      ]);
      setProfile(style);
      setDraft(styleDraft(style));
      setSamples(sampleResult.items);
      setEvents(eventResult.items);
      setError("");
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load();
  }, [friendId]);

  const changeLine = (section: StyleSectionKey, id: string, text: string) => {
    setDraft((prev) => ({
      ...prev,
      [section]: prev[section].map((line) => (line.id === id ? { ...line, text } : line)),
    }));
  };

  const addLine = (section: StyleSectionKey) => {
    setDraft((prev) => ({
      ...prev,
      [section]: [
        ...prev[section],
        { id: `new-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`, text: "", hits: 0, isNew: true },
      ],
    }));
  };

  const removeLine = (section: StyleSectionKey, id: string) => {
    setDraft((prev) => ({ ...prev, [section]: prev[section].filter((line) => line.id !== id) }));
  };

  const saveStyle = async () => {
    if (busy) return;
    setBusy(true);
    setHint("");
    setError("");
    try {
      const changes: StyleChangeInput[] = [];
      for (const section of STYLE_SECTIONS) {
        const current = draft[section];
        const oldLines = profile?.profile.sections[section] ?? [];
        const oldById = new Map(oldLines.map((line) => [line.id, line]));
        const currentIds = new Set(current.map((line) => line.id));
        for (const line of current) {
          const text = line.text.trim();
          const old = oldById.get(line.id);
          if (!text) {
            if (old) changes.push({ action: "remove", section, target_id: line.id });
            continue;
          }
          if (!old || line.isNew) changes.push({ action: "add", section, lesson: text });
          else if (text !== old.text) changes.push({ action: "update", section, target_id: line.id, lesson: text });
        }
        for (const old of oldLines) {
          if (!currentIds.has(old.id)) changes.push({ action: "remove", section, target_id: old.id });
        }
      }
      if (!changes.length) {
        setHint("没有改动");
        return;
      }
      for (let index = 0; index < changes.length; index += 6) {
        await saveStyleChanges(friendId, changes.slice(index, index + 6), "手动编辑说话方式档案");
      }
      await load();
      setHint("说话方式档案已保存");
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  const rollback = async (eventId?: string) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await rollbackStyle(friendId, eventId);
      await load();
      setHint("已回到这次修改之前");
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  const reset = async () => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await resetStyle(friendId);
      setConfirmReset(false);
      await load();
      setHint("档案已清空；人格和表达样本没有动");
    } catch (reason) {
      setError(String(reason));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <div className="text-xs font-medium text-stone-700">说话方式档案</div>
        <p className="mt-1 text-[11px] leading-relaxed text-stone-400">
          不是人格，也不是普通记忆；只影响怎么说话。原始反馈留在学习记录里，版本 {profile?.version ?? 0}。
        </p>
        {hint && <p className="mt-2 text-xs text-stone-500">{hint}</p>}
      </div>
      {STYLE_SECTIONS.map((section) => {
        const lines = draft[section];
        const limit = profile?.limits[section] ?? STYLE_LIMITS[section];
        return (
          <div key={section} className="rounded border border-stone-200 p-2">
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-stone-700">{profile?.labels[section] ?? STYLE_LABELS[section]}</span>
              <span className="text-[10px] text-stone-400">{lines.length} / {limit}</span>
              {lines.length < limit && (
                <button
                  className="ml-auto rounded-full border border-stone-300 px-2 py-0.5 text-[10px] text-stone-500 disabled:opacity-40"
                  disabled={busy}
                  onClick={() => addLine(section)}
                >
                  ＋ 加一条
                </button>
              )}
            </div>
            <div className="mt-1.5 space-y-1.5">
              {lines.length === 0 && <p className="text-[11px] text-stone-400">（还没有）</p>}
              {lines.map((line) => (
                <div key={line.id} className="flex items-center gap-1.5">
                  <input
                    className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1 text-xs"
                    maxLength={60}
                    placeholder="一条可执行的说话规则，最多 60 字"
                    value={line.text}
                    disabled={busy}
                    onChange={(event) => changeLine(section, line.id, event.target.value)}
                  />
                  {!line.isNew && line.hits > 1 && <span className="text-[10px] text-stone-400">×{line.hits}</span>}
                  <button
                    className="px-1 text-sm text-stone-400 hover:text-red-500 disabled:opacity-40"
                    disabled={busy}
                    onClick={() => removeLine(section, line.id)}
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          </div>
        );
      })}
      <div className="flex flex-wrap items-center gap-2">
        <button
          className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white disabled:opacity-40"
          disabled={busy}
          onClick={() => void saveStyle()}
        >
          {busy ? "处理中…" : "保存修改"}
        </button>
        <button
          className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600 disabled:opacity-40"
          disabled={busy}
          onClick={() => setShowEvents((value) => !value)}
        >
          学习记录（{events.length}）
        </button>
        {confirmReset ? (
          <span className="flex items-center gap-1">
            <button className="rounded border border-red-300 px-2 py-1 text-xs text-red-500" onClick={() => void reset()}>
              确定清空
            </button>
            <button className="px-2 py-1 text-xs text-stone-400" onClick={() => setConfirmReset(false)}>
              取消
            </button>
          </span>
        ) : (
          <button className="ml-auto px-2 py-1 text-xs text-stone-400 hover:text-red-500" onClick={() => setConfirmReset(true)}>
            清空档案
          </button>
        )}
      </div>
      {showEvents && (
        <div className="space-y-2 border-t border-stone-200 pt-3">
          {events.length === 0 && <p className="text-xs text-stone-400">还没有学习记录。</p>}
          {events.map((event) => (
            <div key={event.id} className="rounded border border-stone-200 p-2">
              <div className="flex items-center gap-2 text-[11px] text-stone-500">
                <span>{styleEventLabel(event)}</span>
                <span>v{event.before_version} → v{event.after_version}</span>
                <span className="ml-auto text-stone-400">{new Date(event.created_at).toLocaleString("zh-CN")}</span>
              </div>
              <p className="mt-1 text-xs text-stone-700">{styleEventSummary(event)}</p>
              {event.user_text && <p className="mt-0.5 truncate text-[11px] text-stone-400">你当时说：{event.user_text}</p>}
              <button
                className="mt-1 text-[11px] text-stone-600 underline disabled:opacity-40"
                disabled={busy}
                onClick={() => void rollback(event.id)}
              >
                回到这次之前
              </button>
            </div>
          ))}
        </div>
      )}
      <div className="border-t border-stone-200 pt-3">
        <div className="text-xs font-medium text-stone-700">表达样本</div>
        <p className="mt-1 text-[11px] leading-relaxed text-stone-400">
          写她平时真实会说的话（每行一段，最多 16 条注入）；用来学语气，不是句式模板，不改人格。
        </p>
        <textarea
          className="mt-2 h-24 w-full resize-none rounded border border-stone-300 px-2 py-1.5 text-xs"
          placeholder={"例如：\n今天也辛苦了，先把饭吃了再说。\n……你昨晚又几点睡的？"}
          value={sampleText}
          onChange={(event) => setSampleText(event.target.value)}
        />
        <button
          className="mt-1 rounded bg-stone-800 px-3 py-1.5 text-xs text-white disabled:opacity-40"
          disabled={busy || !sampleText.trim()}
          onClick={async () => {
            const lines = sampleText.split("\n").map((line) => line.trim()).filter(Boolean);
            if (!lines.length) return;
            setBusy(true);
            setError("");
            try {
              for (const line of lines) {
                await createSample(friendId, { text: line, kind: "voice" });
              }
              setSampleText("");
              await load();
            } catch (reason) {
              setError(String(reason));
            } finally {
              setBusy(false);
            }
          }}
        >
          添加样本
        </button>
        <div className="mt-2 space-y-2">
          {samples.map((sample) => (
            <div key={sample.id} className="flex items-start gap-2 text-sm">
              <span className="min-w-0 flex-1 whitespace-pre-wrap text-stone-700">{sample.text}</span>
              <button
                className="text-xs text-red-500"
                onClick={async () => {
                  setError("");
                  try {
                    await deleteSample(sample.id);
                    await load();
                  } catch (reason) {
                    setError(String(reason));
                  }
                }}
              >
                删除
              </button>
            </div>
          ))}
        </div>
      </div>
      {error && <div ref={errorRef} role="alert" className="text-xs text-red-600">{error}</div>}
    </div>
  );
}

function KnowledgePanel({ friendId }: { friendId: string }) {
  const errorRef = useRef<HTMLDivElement>(null);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  const load = async () => {
    try {
      const result = await listDocuments(friendId);
      setDocuments(result.items);
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load();
  }, [friendId]);

  return (
    <div className="space-y-4">
      <input
        type="file"
        className="w-full text-xs"
        onChange={async (event) => {
          const file = event.target.files?.[0];
          if (!file) return;
          setError("");
          try {
            await uploadDocument(friendId, file);
            await load();
          } catch (reason) {
            setError(String(reason));
          } finally {
            event.target.value = "";
          }
        }}
      />
      <div className="flex gap-2">
        <input
          className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
          placeholder="检索资料"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <button
          className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
          onClick={async () => {
            setError("");
            try {
              const result = await searchDocuments(friendId, query);
              setHits(result.items);
            } catch (reason) {
              setError(String(reason));
            }
          }}
        >
          检索
        </button>
      </div>
      {hits.length > 0 && (
        <div className="space-y-2 rounded bg-stone-50 p-2">
          {hits.map((hit, index) => (
            <div key={`${hit.document_id}-${hit.seq}-${index}`} className="text-xs text-stone-600">
              {hit.text}
            </div>
          ))}
        </div>
      )}
      {error && <div ref={errorRef} role="alert" className="text-xs text-red-600">{error}</div>}
      <div className="space-y-2">
        {documents.map((document) => (
          <div key={document.id} className="flex items-center gap-2 rounded border border-stone-200 p-2">
            <div className="min-w-0 flex-1">
              <div className="truncate text-sm text-stone-800">{document.name}</div>
              <div className="text-xs text-stone-400">
                {document.kind} · {document.chars} 字
              </div>
            </div>
            <button
              className="text-xs text-red-500"
              onClick={async () => {
                setError("");
                try {
                  await deleteDocument(document.id);
                  setHits((items) => items.filter((hit) => hit.document_id !== document.id));
                  await load();
                } catch (reason) {
                  setError(String(reason));
                }
              }}
            >
              删除
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

function FilePanel() {
  const [path, setPath] = useState("");
  const [items, setItems] = useState<FileItem[]>([]);
  const [selected, setSelected] = useState("");
  const [content, setContent] = useState("");
  const [error, setError] = useState("");

  const load = async (nextPath = path) => {
    try {
      const result = await listFiles(nextPath);
      setItems(result.items);
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load("");
  }, []);

  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        <input
          className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
          placeholder="工作区路径"
          value={path}
          onChange={(event) => setPath(event.target.value)}
        />
        <button
          className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
          onClick={() => void load()}
        >
          打开
        </button>
      </div>
      {error && <div className="text-xs text-red-600">{error}</div>}
      <div className="space-y-1">
        {items.map((item) => (
          <button
            key={item.path}
            className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-stone-100"
            onClick={async () => {
              if (item.is_dir) {
                setPath(item.path);
                await load(item.path);
              } else {
                setSelected(item.path);
                const result = await readFile(item.path);
                setContent(result.content);
              }
            }}
          >
            <span className="truncate text-stone-700">
              {item.is_dir ? "📁 " : "📄 "}
              {item.name}
            </span>
            <span className="text-stone-400">{item.size}</span>
          </button>
        ))}
      </div>
      {selected && (
        <div className="space-y-2">
          <div className="text-xs text-stone-500">{selected}</div>
          <textarea
            className="h-40 w-full resize-none rounded border border-stone-300 px-2 py-1.5 font-mono text-xs"
            value={content}
            onChange={(event) => setContent(event.target.value)}
          />
          <div className="flex gap-2">
            <button
              className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white"
              onClick={async () => {
                await writeFile(selected, content);
                await load(path);
              }}
            >
              保存
            </button>
            <button
              className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
              onClick={async () => {
                const destination = window.prompt("移动到", selected);
                if (!destination) return;
                await moveFile(selected, destination);
                await load(path);
              }}
            >
              移动
            </button>
            <button
              className="rounded border border-red-200 px-3 py-1.5 text-xs text-red-500"
              onClick={async () => {
                await deleteFile(selected);
                setSelected("");
                await load(path);
              }}
            >
              删除
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function parseManifest(manifestJson: string): { preview_url?: string; model_url?: string } {
  try {
    return JSON.parse(manifestJson) as { preview_url?: string; model_url?: string };
  } catch {
    return {};
  }
}

function VisualPanel({ friend }: { friend: Friend }) {
  const { loadFriends } = useApp();
  const [packs, setPacks] = useState<VisualPack[]>([]);
  const [kind, setKind] = useState("portrait");
  const [name, setName] = useState("");
  const [manifest, setManifest] = useState('{"preview_url":""}');
  const [error, setError] = useState("");

  const load = async () => {
    try {
      const result = await listVisualPacks();
      setPacks(result.items);
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const selected = packs.find((pack) => pack.id === friend.visual_pack_id);
  const manifestData = selected ? parseManifest(selected.manifest_json) : {};
  const preview =
    selected?.preview_asset_id
      ? assetUrl(selected.preview_asset_id)
      : (manifestData.preview_url ?? "");

  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        <select
          className="flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
          value={friend.visual_mode}
          onChange={async (event) => {
            await patchFriend(friend.id, { visual_mode: event.target.value });
            await loadFriends();
          }}
        >
          <option value="live2d">Live2D</option>
          <option value="portrait">立绘</option>
          <option value="none">不显示</option>
        </select>
        <select
          className="flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
          value={friend.visual_pack_id ?? ""}
          onChange={async (event) => {
            await patchFriend(friend.id, { visual_pack_id: event.target.value || null });
            await loadFriends();
          }}
        >
          <option value="">无外观包</option>
          {packs.map((pack) => (
            <option key={pack.id} value={pack.id}>
              {pack.name}
            </option>
          ))}
        </select>
      </div>
      <div className="flex aspect-[3/4] max-h-72 items-center justify-center overflow-hidden rounded border border-stone-200 bg-stone-50">
        {selected?.kind === "live2d" && manifestData.model_url ? (
          <Live2DCharacter modelUrl={manifestData.model_url} speaking={false} />
        ) : preview ? (
          <img className="h-full w-full object-contain" src={preview} alt="外观预览" />
        ) : (
          <div className="text-5xl text-stone-300">{friend.name.slice(0, 1)}</div>
        )}
      </div>
      <div className="space-y-2 border-t border-stone-200 pt-3">
        <div className="flex gap-2">
          <select
            className="w-24 rounded border border-stone-300 px-2 py-1.5 text-xs"
            value={kind}
            onChange={(event) => setKind(event.target.value)}
          >
            <option value="portrait">立绘</option>
            <option value="live2d">Live2D</option>
          </select>
          <input
            className="min-w-0 flex-1 rounded border border-stone-300 px-2 py-1.5 text-xs"
            placeholder="名称"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <textarea
          className="h-20 w-full resize-none rounded border border-stone-300 px-2 py-1.5 font-mono text-xs"
          value={manifest}
          onChange={(event) => setManifest(event.target.value)}
        />
        <button
          className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white"
          onClick={async () => {
            if (!name.trim()) return;
            try {
              await createVisualPack({ kind, name, manifest_json: manifest });
              setName("");
              await load();
            } catch (reason) {
              setError(String(reason));
            }
          }}
        >
          添加外观包
        </button>
      </div>
      {error && <div className="text-xs text-red-600">{error}</div>}
      <div className="space-y-1">
        {packs.map((pack) => (
          <div key={pack.id} className="flex items-center gap-2 rounded border border-stone-200 p-2">
            <span className="min-w-0 flex-1 truncate text-xs text-stone-600">
              {pack.kind} · {pack.name}
            </span>
            <button
              className="text-xs text-red-500"
              onClick={async () => {
                await deleteVisualPack(pack.id);
                await load();
              }}
            >
              删除
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}

function LifePanel({ friend }: { friend: Friend }) {
  const { loadFriends } = useApp();
  const [life, setLife] = useState<LifeState | null>(null);
  const [error, setError] = useState("");
  const [ownerDraft, setOwnerDraft] = useState("");

  const load = async () => {
    try {
      const result = await getLife(friend.id);
      setLife(result);
      setOwnerDraft(result.life_owner_device_id);
    } catch (reason) {
      setError(String(reason));
    }
  };

  useEffect(() => {
    void load();
  }, [friend.id]);

  return (
    <div className="space-y-4">
      <label className="flex items-center gap-2 text-xs text-stone-600">
        <input
          type="checkbox"
          checked={friend.life_enabled === 1}
          onChange={async (event) => {
            await patchFriend(friend.id, { life_enabled: event.target.checked ? 1 : 0 });
            await loadFriends();
          }}
        />
        开启生活线
      </label>
      {life && (
        <div className="space-y-2 rounded border border-stone-200 p-3">
          <div className="text-xs text-stone-500">本机设备 ID：{life.device_id || "未连接"}</div>
          <label className="block text-xs text-stone-600" htmlFor="life-owner-id">活动设备 ID</label>
          <input
            id="life-owner-id"
            className="w-full rounded border border-stone-300 px-2 py-1.5 text-xs"
            value={ownerDraft}
            onChange={(event) => setOwnerDraft(event.target.value)}
            placeholder="填写电脑设备 ID"
          />
          <div className="flex gap-2">
            <button
              className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
              onClick={async () => {
                setOwnerDraft(life.device_id);
                await saveSetting("life_owner_device_id", life.device_id);
                await load();
              }}
            >
              设为本机
            </button>
            <button
              className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
              onClick={async () => {
                await saveSetting("life_owner_device_id", ownerDraft.trim());
                await load();
              }}
            >
              保存设备 ID
            </button>
          </div>
          <div className="text-[11px] text-stone-500">
            当前活动设备：{life.life_owner_device_id || "未设置，生活引擎暂停"}
          </div>
        </div>
      )}
      <div className="flex gap-2">
        <button
          className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
          onClick={async () => {
            await pauseLife(friend.id);
            await load();
          }}
        >
          暂停
        </button>
        <button
          className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
          onClick={async () => {
            await resumeLife(friend.id);
            await load();
          }}
        >
          恢复
        </button>
      </div>
      {error && <div className="text-xs text-red-600">{error}</div>}
      {life && (
        <>
          <div className="rounded bg-stone-50 p-2 text-xs text-stone-600">
            最近观察：{life.friend_life.last_observation || "暂无"}
          </div>
          <div>
            <div className="mb-1 text-xs text-stone-500">生活项目</div>
            {life.projects.map((project) => (
              <div key={project.id} className="text-xs text-stone-600">
                {project.topic} · {project.status} · {project.step_count}
                {project.last_thought && <div className="mt-1 text-stone-500">她的想法：{project.last_thought}</div>}
                {project.open_question && <div className="text-stone-500">还在想：{project.open_question}</div>}
              </div>
            ))}
          </div>
          <div>
            <div className="mb-1 text-xs text-stone-500">活动</div>
            {life.activities.map((activity) => (
              <div key={activity.id} className="mt-1 rounded border border-stone-200 p-2">
                <div className="text-xs text-stone-800">{activity.title}</div>
                <div className="mt-1 text-[11px] text-stone-500">{activity.summary}</div>
                {activity.tool_calls_json && (
                  <details className="mt-1 text-[11px] text-stone-500">
                    <summary>阅读来源与证据</summary>
                    {JSON.parse(activity.tool_calls_json).filter((entry: { tool: string }) => entry.tool === "read_webpage").map((entry: { url: string; title: string; content_chars: number }) => (
                      <div key={entry.url} className="mt-1 break-all">
                        <a href={entry.url} target="_blank" rel="noreferrer">{entry.title || entry.url}</a>
                        <div>已读取正文 · {entry.content_chars} 字符</div>
                      </div>
                    ))}
                  </details>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

function LogPanel() {
  const [items, setItems] = useState<string[]>([]);
  const load = async () => {
    const result = await getLogs();
    setItems(result.items);
  };
  useEffect(() => {
    void load();
  }, []);
  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <button
          className="rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600"
          onClick={() => void load()}
        >
          刷新
        </button>
        <button
          className="rounded border border-red-200 px-3 py-1.5 text-xs text-red-500"
          onClick={async () => {
            await clearLogs();
            await load();
          }}
        >
          清空
        </button>
      </div>
      <pre className="max-h-[70vh] overflow-auto whitespace-pre-wrap rounded bg-stone-950 p-3 font-mono text-[11px] leading-5 text-stone-200">
        {items.join("\n") || "暂无日志"}
      </pre>
    </div>
  );
}

const PERSONALITY_TEMPLATE = [
  "# 身份背景",
  "你是谁、多大、做什么、和对方怎么认识的",
  "",
  "# 性格",
  "脾气怎么样、在意什么、讨厌什么。尽量写具体行为，不堆形容词",
  "",
  "# 说话习惯",
  "怎么称呼对方、句子长短、口头禅、会不会用括号写动作或表情",
  "",
  "# 你对对方的态度",
  "亲近还是疏远、怎么关心、什么会不高兴、会不会吐槽",
  "",
  "# 示例对话",
  "对方：……",
  "你：……",
  "",
  "对方：……",
  "你：……",
].join("\n");

function PersonaPanel({ friend }: { friend: Friend }) {
  const { loadFriends, deleteFriend } = useApp();
  const [name, setName] = useState(friend.name);
  const [personality, setPersonality] = useState(friend.personality);
  const [instructions, setInstructions] = useState(friend.custom_instructions);
  const [temperature, setTemperature] = useState<number | null>(friend.temperature ?? null);
  const [presence, setPresence] = useState(friend.presence ?? 1);
  const [avatarId, setAvatarId] = useState(friend.avatar_asset_id ?? null);
  const [description, setDescription] = useState(friend.avatar_description ?? "");
  const [voiceId, setVoiceId] = useState(friend.voice_id ?? "");
  const [voiceReplyEnabled, setVoiceReplyEnabled] = useState(
    friend.voice_reply_enabled === 1,
  );
  const [voices, setVoices] = useState<Voice[]>([]);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [polishing, setPolishing] = useState(false);
  const [polishError, setPolishError] = useState("");

  useEffect(() => {
    void listVoices().then((result) => setVoices(result.items));
  }, []);

  useEffect(() => {
    setName(friend.name);
    setPersonality(friend.personality);
    setInstructions(friend.custom_instructions);
    setTemperature(friend.temperature ?? null);
    setPresence(friend.presence ?? 1);
    setAvatarId(friend.avatar_asset_id ?? null);
    setDescription(friend.avatar_description ?? "");
    setVoiceId(friend.voice_id ?? "");
    setVoiceReplyEnabled(friend.voice_reply_enabled === 1);
    setPolishError("");
  }, [
    friend.id,
    friend.name,
    friend.personality,
    friend.custom_instructions,
    friend.temperature,
    friend.presence,
    friend.avatar_asset_id,
    friend.avatar_description,
    friend.voice_id,
    friend.voice_reply_enabled,
  ]);

  return (
    <div className="space-y-6">
      <section>
        <div className="panel-title">人格</div>
        <div className="space-y-2">
          <div className="flex items-center gap-3">
            <div className="avatar !h-16 !w-16 !text-2xl">
              {avatarId ? (
                <img src={assetUrl(avatarId)} alt={friend.name} />
              ) : (
                friend.name.slice(0, 1)
              )}
            </div>
            <label className="cursor-pointer rounded border border-stone-300 px-3 py-1.5 text-xs text-stone-600">
              上传头像
              <input
                className="hidden"
                type="file"
                accept="image/*"
                onChange={async (event) => {
                  const file = event.target.files?.[0];
                  if (!file) return;
                  const asset = await uploadAsset(file);
                  await patchFriend(friend.id, { avatar_asset_id: asset.id });
                  setAvatarId(asset.id);
                  await loadFriends();
                }}
              />
            </label>
          </div>
          <input
            className="w-full rounded border border-stone-300 px-2 py-1.5 text-sm"
            value={name}
            placeholder="名字"
            onChange={(event) => setName(event.target.value)}
          />
          <div className="flex items-start justify-between gap-2 text-[11px] text-stone-500">
            <span>人格（身份背景 / 性格 / 说话习惯 / 对对方的态度 / 示例对话）</span>
            <div className="flex shrink-0 items-center gap-2">
              <button
                className="rounded border border-stone-300 px-2 py-0.5 text-[11px] text-stone-600 disabled:opacity-40"
                disabled={polishing || !personality.trim()}
                title="写一点设定，AI 会补成标准五块；结果只填入编辑框"
                onClick={async () => {
                  setPolishError("");
                  setPolishing(true);
                  try {
                    const result = await polishPersona(friend.id, name, personality);
                    setPersonality(result.personality);
                  } catch (reason) {
                    setPolishError(reason instanceof Error ? reason.message : String(reason));
                  } finally {
                    setPolishing(false);
                  }
                }}
              >
                {polishing ? "AI 润色中…" : "AI 润色"}
              </button>
              <button
                className="rounded border border-stone-300 px-2 py-0.5 text-[11px] text-stone-500"
                onClick={() => setPersonality(PERSONALITY_TEMPLATE)}
              >
                填入模板
              </button>
            </div>
          </div>
          <textarea
            className="h-48 w-full resize-y rounded border border-stone-300 px-2 py-1.5 text-sm"
            placeholder="性格、说话方式、癖好、对用户的态度……系统不会改写你写的内容"
            value={personality}
            disabled={polishing}
            onChange={(event) => setPersonality(event.target.value)}
          />
          <div className="text-[11px] text-stone-400">
            写一点设定后可点“AI 润色”补成标准五块；结果只填入编辑框，点“保存人格”后才会写入。
          </div>
          {polishError && <div className="text-[11px] text-red-600">{polishError}</div>}
          <textarea
            className="h-20 w-full resize-none rounded border border-stone-300 px-2 py-1.5 text-sm"
            placeholder="补充要求：称呼、语气、禁忌、说话习惯"
            value={instructions}
            onChange={(event) => setInstructions(event.target.value)}
          />
          <div className="text-[11px] text-stone-500">她的样子（会告诉她自己的外貌，动作和照镜子时不穿帮）</div>
          <textarea
            className="h-16 w-full resize-none rounded border border-stone-300 px-2 py-1.5 text-sm"
            placeholder="例如：短发，常穿深色外套，笑起来会眯眼。"
            value={description}
            onChange={(event) => setDescription(event.target.value)}
          />
          <div className="rounded border border-stone-200 p-2 text-xs text-stone-600">
            <div className="flex items-center gap-2">
              <span>温度</span>
              <label className="flex items-center gap-1 text-stone-500">
                <input
                  type="checkbox"
                  checked={temperature === null}
                  onChange={(event) => setTemperature(event.target.checked ? null : 0.7)}
                />
                跟随默认 0.7
              </label>
              {temperature !== null && (
                <>
                  <input
                    type="range"
                    min={0}
                    max={1.5}
                    step={0.1}
                    value={temperature}
                    onChange={(event) => setTemperature(Number(event.target.value))}
                  />
                  <span className="w-8 tabular-nums">{temperature.toFixed(1)}</span>
                </>
              )}
            </div>
            <p className="mt-1 text-[11px] text-stone-400">越高越跳、越低越稳；只影响这个朋友。</p>
          </div>
          <label className="flex items-center gap-2 text-xs text-stone-600">
            <input
              type="checkbox"
              checked={presence === 1}
              onChange={(event) => setPresence(event.target.checked ? 1 : 0)}
            />
            在场（允许主动消息）
          </label>
          <button
            className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white"
            onClick={async () => {
              await patchFriend(friend.id, {
                name,
                personality,
                custom_instructions: instructions,
                avatar_description: description,
                presence,
                temperature,
              });
              await loadFriends();
            }}
          >
            保存人格
          </button>
        </div>
      </section>
      <section>
        <div className="panel-title">声音</div>
        <div className="space-y-2">
          <select
            className="w-full px-3 py-2 text-sm"
            value={voiceId}
            onChange={(event) => setVoiceId(event.target.value)}
          >
            <option value="">不绑定音色</option>
            {voices.map((voice) => (
              <option key={voice.id} value={voice.id}>
                {voice.name}
              </option>
            ))}
          </select>
          <label className="flex items-center gap-2 text-xs text-stone-600">
            <input
              type="checkbox"
              checked={voiceReplyEnabled}
              onChange={(event) => setVoiceReplyEnabled(event.target.checked)}
            />
            回复默认带语音
          </label>
          <button
            className="rounded bg-stone-800 px-3 py-1.5 text-xs text-white"
            onClick={async () => {
              await patchFriend(friend.id, {
                voice_id: voiceId || null,
                voice_reply_enabled: voiceReplyEnabled ? 1 : 0,
              });
              await loadFriends();
            }}
          >
            保存声音
          </button>
        </div>
      </section>
      <section>
        <div className="panel-title">风格与表达</div>
        <StylePanel friendId={friend.id} />
      </section>
      <section>
        <div className="panel-title">呈现</div>
        <VisualPanel friend={friend} />
      </section>
      <section>
        <div className="panel-title">删除朋友</div>
        {confirmDelete ? (
          <div className="flex items-center gap-2 text-xs">
            <span className="text-stone-500">连同聊天、记忆等数据一起删除？</span>
            <button
              className="rounded bg-red-600 px-3 py-1.5 text-white"
              onClick={() => void deleteFriend(friend.id)}
            >
              确认删除
            </button>
            <button
              className="rounded border border-stone-300 px-3 py-1.5 text-stone-600"
              onClick={() => setConfirmDelete(false)}
            >
              取消
            </button>
          </div>
        ) : (
          <button
            className="rounded border border-red-200 px-3 py-1.5 text-xs text-red-500"
            onClick={() => setConfirmDelete(true)}
          >
            删除朋友
          </button>
        )}
      </section>
    </div>
  );
}

export function FeatureDrawer() {
  const { panel, setPanel, selectedId, friends } = useApp();
  if (!panel || (panel !== "logs" && !selectedId)) return null;
  const friendId = selectedId ?? "";
  const friend = friends.find((item) => item.id === selectedId);
  return (
    <Drawer title={panelTitles[panel]} onClose={() => setPanel(null)}>
      {panel === "memory" && <MemoryPanel friendId={friendId} />}
      {panel === "schedule" && (
        <>
          <SchedulePanel friendId={friendId} />
          <div className="panel-title mt-6">小纸条</div>
          <ThoughtPanel friendId={friendId} />
        </>
      )}
      {panel === "knowledge" && (
        <>
          <KnowledgePanel friendId={friendId} />
          <div className="panel-title mt-6">文件</div>
          <FilePanel />
        </>
      )}
      {panel === "persona" && friend && <PersonaPanel friend={friend} />}
      {panel === "life" && friend && <LifePanel friend={friend} />}
      {panel === "logs" && <LogPanel />}
    </Drawer>
  );
}
