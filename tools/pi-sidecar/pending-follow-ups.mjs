// DAT holds only retractable text follow-ups until Pi has finished the current run.
// It never clears or replays the Pi queue to retract an item.
import { randomUUID } from "node:crypto";

export const MAX_PENDING_CHAT_MESSAGES = 6;
export const FOLLOW_UP_ID = /^[a-f0-9]{32}$/;

export function pendingFollowUps() {
  const waiting = new Map();
  let delivering = null;
  return {
    get size() { return waiting.size; },
    has(text) { return [...waiting.values()].some(message => message.text === text); },
    push(text) {
      const message = { id: randomUUID().replaceAll("-", ""), text };
      waiting.set(message.id, message);
      return message;
    },
    withdraw(id) { return waiting.delete(id); },
    claim() {
      // Synchronous: once removed here, a competing withdrawal must fail.
      delivering = waiting.values().next().value ?? null;
      if (delivering) waiting.delete(delivering.id);
      return delivering;
    },
    delivered() { delivering = null; },
    clear() { waiting.clear(); },
    snapshot() {
      return {
        followUp: [...waiting.values()].map(message => message.text),
        followUpIds: [...waiting.keys()],
        delivering: delivering?.text ?? null,
      };
    },
  };
}
