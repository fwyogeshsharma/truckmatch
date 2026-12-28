import { useState, useEffect, useRef, useCallback } from "react";
import type { ChatMessage, ChatMeta, Deal, LoadFormFields } from "../types";
import { wsUrl } from "../api";

// crypto.randomUUID() only exists on HTTPS or localhost; other machines open the app over plain http.
let lastId = 0;
const newId = () => `${Date.now()}-${++lastId}`;
const newChatId = () => `c${Date.now().toString(36)}${Math.floor(Math.random() * 1296).toString(36)}`;

// The backend's list, plus new chats not saved there yet (nothing sent in them).
const merge = (list: ChatMeta[], prev: ChatMeta[]) =>
  [...prev.filter((c) => !c.load_id && c.title === "New chat" && !list.some((l) => l.chat === c.chat)), ...list];

const line = (chat: string, direction: "in" | "out", role: string, text: string, at?: string): ChatMessage & { chat: string } => ({
  id: newId(), chat, direction, role, ref: "", text, at: at || new Date().toISOString(),
});

// One chat per load. The backend keeps each chat's lines and state in files, so a chat opened again (or after a
// restart) asks for its history.
export function useChat(token: string) {
  const [chats, setChats] = useState<ChatMeta[]>([]);
  const [current, setCurrent] = useState<string>("");
  const [byChat, setByChat] = useState<Record<string, ChatMessage[]>>({});
  const [deals, setDeals] = useState<Deal[]>([]);
  const [connected, setConnected] = useState(false);
  const [trialExpired, setTrialExpired] = useState(false);
  const [formAsked, setFormAsked] = useState(0);        // "give form" typed: the window opens the form
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentRef = useRef("");
  const loaded = useRef<Set<string>>(new Set());

  const add = useCallback((chat: string, m: ChatMessage) => {
    setByChat((prev) => ({ ...prev, [chat]: [...(prev[chat] || []), m] }));
  }, []);

  const askHistory = useCallback((chat: string) => {
    if (loaded.current.has(chat) || wsRef.current?.readyState !== WebSocket.OPEN) return;
    loaded.current.add(chat);
    wsRef.current.send(JSON.stringify({ type: "history", chat }));
  }, []);

  const openChat = useCallback((chat: string) => {
    currentRef.current = chat;
    setCurrent(chat);
    askHistory(chat);
  }, [askHistory]);

  const newChat = useCallback(() => {
    const chat = newChatId();
    loaded.current.add(chat);                       // nothing saved yet
    setChats((prev) => [{ chat, title: "New chat", load_id: null, state: null, price: null, route: null }, ...prev]);
    setByChat((prev) => ({ ...prev, [chat]: [] }));
    currentRef.current = chat;
    setCurrent(chat);
    return chat;
  }, []);

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return;
    const ws = new WebSocket(wsUrl(token));
    wsRef.current = ws;

    ws.onopen = () => {
      setConnected(true);
      loaded.current.clear();                       // lines may have come while away: read them again
      if (currentRef.current) askHistory(currentRef.current);
    };

    ws.onclose = () => {
      setConnected(false);
      reconnectTimer.current = setTimeout(connect, 3000);   // auto-reconnect after 3s
    };

    ws.onmessage = (event) => {
      const data = JSON.parse(event.data);
      const chat: string = data.chat || "main";

      if (data.type === "init") {
        setDeals(data.deals || []);
        if (data.trial && !data.trial.active) setTrialExpired(true);
        const list: ChatMeta[] = data.chats || [];
        setChats((prev) => merge(list, prev));
        if (!currentRef.current) {
          if (list.length) {
            currentRef.current = list[0].chat;
            setCurrent(list[0].chat);
            loaded.current.add(list[0].chat);
            ws.send(JSON.stringify({ type: "history", chat: list[0].chat }));
          } else {
            const c = newChatId();
            loaded.current.add(c);
            setChats([{ chat: c, title: "New chat", load_id: null, state: null, price: null, route: null }]);
            currentRef.current = c;
            setCurrent(c);
          }
        }
      } else if (data.type === "chats") {
        const list: ChatMeta[] = data.chats || [];
        setChats((prev) => merge(list, prev));
      } else if (data.type === "open_form") {
        if (chat === currentRef.current) setFormAsked((n) => n + 1);
      } else if (data.type === "history") {
        const lines = (data.lines || []).map((l: { who: string; text: string; at: string }) =>
          line(chat, l.who === "user" ? "out" : "in", l.who === "user" ? "user" : "shipper", l.text, l.at));
        setByChat((prev) => ({ ...prev, [chat]: lines }));
      } else if (data.type === "message") {
        add(chat, { id: newId(), direction: "in", role: data.role, ref: data.ref, text: data.text, at: data.at });
        setChats((prev) => prev.some((c) => c.chat === chat) ? prev
          : [{ chat, title: chat === "main" ? "Main" : "Chat", load_id: null, state: null, price: null, route: null }, ...prev]);
      } else if (data.type === "error") {
        if (data.text?.includes("trial")) setTrialExpired(true);
        add(chat, line(chat, "in", "system", data.text));
      } else if (data.type === "ack") {
        if (data.understood === false) {
          // The backend says what is missing and gives an example: show its lines as they are.
          const problems = (data.problems || ["Message not understood"]).map((p: string) => `• ${p}`).join("\n");
          add(chat, line(chat, "in", "system", `Sorry, I couldn't process that:\n${problems}`));
        }
        // Understood messages arrive as separate "message" events.
      }
    };
  }, [token, add, askHistory]);

  useEffect(() => {
    connect();
    return () => {
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close();
      }
    };
  }, [connect]);

  const ready = () => wsRef.current?.readyState === WebSocket.OPEN && currentRef.current;

  const send = useCallback((text: string) => {
    if (!ready()) return;
    const chat = currentRef.current;
    wsRef.current!.send(JSON.stringify({ type: "message", text, chat }));
    add(chat, line(chat, "out", "user", text));
  }, [add]);

  const sendForm = useCallback((form: LoadFormFields) => {
    if (!ready()) return;
    const chat = currentRef.current;
    wsRef.current!.send(JSON.stringify({ type: "form", load: form, chat }));
    const parts = [`${form.from} → ${form.to}`, `${form.weight} t`, form.truck_type.replace("_", " "),
      form.date || "today", form.goods || "goods not given"];
    const sizes = [form.truck_ton, form.truck_wheels, form.truck_feet].filter(Boolean);
    if (sizes.length) parts.push(`truck size ${sizes.join(", ")}`);
    if (form.budget) parts.push(`budget ₹${form.budget}`);
    add(chat, line(chat, "out", "user", "Form: " + parts.join(", ")));
  }, [add]);

  // A past load again: opens a new chat for it.
  const repeat = useCallback((loadId: string) => {
    if (wsRef.current?.readyState !== WebSocket.OPEN) return;
    const chat = newChat();
    wsRef.current.send(JSON.stringify({ type: "repeat", load_id: loadId, chat }));
    add(chat, line(chat, "out", "user", "Repeat"));
  }, [add, newChat]);

  // Clear: the lines go, the chat's load stays.
  const clearChat = useCallback((chat: string) => {
    wsRef.current?.send(JSON.stringify({ type: "clear", chat }));
    setByChat((prev) => ({ ...prev, [chat]: [] }));
  }, []);

  // Delete: the chat and its load go; the next chat opens (or a new one if none is left).
  const deleteChat = useCallback((chat: string) => {
    wsRef.current?.send(JSON.stringify({ type: "delete", chat }));
    setByChat((prev) => { const next = { ...prev }; delete next[chat]; return next; });
    setChats((prev) => {
      const left = prev.filter((c) => c.chat !== chat);
      if (currentRef.current === chat) {
        if (left.length) {
          currentRef.current = left[0].chat;
          setCurrent(left[0].chat);
          askHistory(left[0].chat);
        } else {
          const c = newChatId();
          loaded.current.add(c);
          currentRef.current = c;
          setCurrent(c);
          return [{ chat: c, title: "New chat", load_id: null, state: null, price: null, route: null }];
        }
      }
      return left;
    });
  }, [askHistory]);

  const messages = byChat[current] || [];
  const currentChat = chats.find((c) => c.chat === current) || null;

  return { chats, current, currentChat, messages, deals, connected, trialExpired, formAsked, send, sendForm, repeat,
    newChat, openChat, clearChat, deleteChat };
}
