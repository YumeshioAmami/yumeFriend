import { afterEach, expect, test, vi } from "vitest";
import { sendMessage, type Message } from "./api";
import { useApp } from "./store";

vi.mock("./api", async (original) => ({
  ...await original<typeof import("./api")>(),
  sendMessage: vi.fn(),
  markFriendRead: vi.fn().mockResolvedValue({ updated: 1 }),
}));

afterEach(() => vi.unstubAllGlobals());

test("friend preview follows sent text, streamed reply and completed reply", async () => {
  const events = new Map<string, (event: { data: string }) => void>();
  vi.stubGlobal("EventSource", class {
    addEventListener(name: string, callback: (event: { data: string }) => void) {
      events.set(name, callback);
    }
    close() {}
  });
  const reply: Message = {
    id: "reply", friend_id: "f", role: "assistant", content: "", status: "streaming", created_at: "",
  };
  vi.mocked(sendMessage).mockResolvedValue({
    user_message: { ...reply, id: "user", role: "user", content: "新消息\n第二行", status: "completed" },
    reply_message: reply,
  });
  useApp.setState({
    friends: [
      { id: "f", name: "朋友", personality: "人物设定", custom_instructions: "", created_at: "" },
      { id: "other", name: "另一个", personality: "", custom_instructions: "", created_at: "", last_message_preview: "保持原样" },
    ],
    selectedId: "f", messages: [], sending: false,
  });
  await useApp.getState().sendMessage("新消息\n第二行");
  expect(useApp.getState().friends[0].last_message_preview).toBe("新消息 第二行");
  events.get("delta")!({ data: JSON.stringify({ text: "收到<<<MSG>>>\n接着聊" }) });
  expect(useApp.getState().friends[0].last_message_preview).toBe("收到 接着聊");
  events.get("end")!({ data: JSON.stringify({ message: {
    ...reply, content: "最终回复", status: "completed",
  } }) });
  expect(useApp.getState().friends[0].last_message_preview).toBe("最终回复");
  expect(useApp.getState().friends[1].last_message_preview).toBe("保持原样");
});
