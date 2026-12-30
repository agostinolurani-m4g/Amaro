import { mergeChat } from "../../shared/engine/chatMerge.mjs";
import { getDoc, saveDoc } from "../hooks/useStorage";

const DOC = "coach_chat";

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
  tools?: string[];
  /** Quando: serve a non duplicare fra dispositivi (shared/engine/chatMerge.mjs). */
  at?: string;
  /** Segnaposto di "Pulisci": non si mostra. */
  cleared?: boolean;
}

let lastAt = 0;

/** Messaggio nuovo, con un orario sempre diverso dal precedente. */
export function newMessage(role: ChatMessage["role"], content: string): ChatMessage {
  lastAt = Math.max(Date.now(), lastAt + 1);
  return { role, content, at: new Date(lastAt).toISOString() };
}

/** Quello che resta dopo "Pulisci": il sync cancella i messaggi precedenti anche sugli altri dispositivi. */
export function clearedChat(): ChatMessage[] {
  return [{ ...newMessage("assistant", ""), cleared: true }];
}

const LEGACY_KEY = "wattlab.coach.chat.v2";

export async function loadChatMessages(): Promise<ChatMessage[]> {
  const raw = await getDoc<ChatMessage[]>(DOC).catch(() => null);
  if (Array.isArray(raw) && raw.length) return raw.slice(-30);
  try {
    const legacy = localStorage.getItem(LEGACY_KEY);
    const list = legacy ? (JSON.parse(legacy) as ChatMessage[]) : [];
    if (Array.isArray(list) && list.length) {
      await saveChatMessages(list);
      localStorage.removeItem(LEGACY_KEY);
      return list.slice(-30);
    }
  } catch {
    // ignore
  }
  return [];
}

export async function saveChatMessages(messages: ChatMessage[]): Promise<void> {
  await saveDoc(DOC, mergeChat(messages, []));
}
