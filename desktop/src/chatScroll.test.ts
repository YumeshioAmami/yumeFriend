import { expect, test } from "vitest";
import {
  isChatNearBottom,
  preserveChatViewport,
  scrollChatToLatest,
  type ChatScrollBox,
} from "./chatScroll";

test("opening chat lands at the newest message", () => {
  const box: ChatScrollBox = { scrollHeight: 1200, clientHeight: 400, scrollTop: 0 };
  scrollChatToLatest(box);
  expect(box.scrollTop).toBe(800);
});

test("chat follows new messages only while near the bottom", () => {
  const box: ChatScrollBox = { scrollHeight: 1200, clientHeight: 400, scrollTop: 800 };
  expect(isChatNearBottom(box)).toBe(true);
  box.scrollTop = 300;
  expect(isChatNearBottom(box)).toBe(false);
});

test("loading older messages preserves the reading position", () => {
  const box: ChatScrollBox = { scrollHeight: 1600, clientHeight: 400, scrollTop: 200 };
  preserveChatViewport(box, 1200, 200);
  expect(box.scrollTop).toBe(600);
});
