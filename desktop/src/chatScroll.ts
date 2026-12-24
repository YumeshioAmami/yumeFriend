export type ChatScrollBox = {
  scrollHeight: number;
  scrollTop: number;
  clientHeight: number;
};

const STICK_THRESHOLD = 80;

export function scrollChatToLatest(box: ChatScrollBox): void {
  box.scrollTop = Math.max(0, box.scrollHeight - box.clientHeight);
}

export function isChatNearBottom(box: ChatScrollBox): boolean {
  return box.scrollHeight - box.scrollTop - box.clientHeight <= STICK_THRESHOLD;
}

export function preserveChatViewport(
  box: ChatScrollBox,
  previousHeight: number,
  previousTop: number,
): void {
  box.scrollTop = previousTop + Math.max(0, box.scrollHeight - previousHeight);
}
