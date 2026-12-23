import { useState, useEffect, useRef, useCallback } from "react";
import type { ChatMessage, Deal } from "../types";
import { wsUrl } from "../api";

// crypto.randomUUID() only exists on HTTPS or localhost; other machines open the app over plain http.
let lastId = 0;
const newId = () => `${Date.now()}-${++lastId}`;

export function useChat(token: string) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [deals, setDeals] = useState<Deal[]>([]);
  const [connected, setConnected] = useState(false);
  const [trialExpired, setTrialExpired] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return;

    const ws = new WebSocket(wsUrl(token));

    ws.onopen = () => setConnected(true);

    ws.onclose = () => {
      setConnected(false);
      // Auto-reconnect after 3s
      reconnectTimer.current = setTimeout(connect, 3000);
    };

    ws.onmessage = (event) => {
      const data = JSON.parse(event.data);

      if (data.type === "init") {
        setDeals(data.deals || []);
        if (data.trial && !data.trial.active) {
          setTrialExpired(true);
        }
      } else if (data.type === "message") {
        setMessages((prev) => [
          ...prev,
          {
            id: newId(),
            direction: "in",
            role: data.role,
            ref: data.ref,
            text: data.text,
            at: data.at,
          },
        ]);
      } else if (data.type === "error") {
        if (data.text?.includes("trial")) {
          setTrialExpired(true);
        }
        setMessages((prev) => [
          ...prev,
          {
            id: newId(),
            direction: "in",
            role: "system",
            ref: "",
            text: data.text,
            at: new Date().toISOString(),
          },
        ]);
      } else if (data.type === "ack") {
        if (data.understood === false) {
          // Message wasn't understood — show the problems to the user
          // The backend says what is missing and gives an example: show its lines as they are.
          const problems = (data.problems || ["Message not understood"]).map((p: string) => `• ${p}`).join("\n");
          setMessages((prev) => [
            ...prev,
            {
              id: newId(),
              direction: "in",
              role: "system",
              ref: "",
              text: `Sorry, I couldn't process that:\n${problems}`,
              at: new Date().toISOString(),
            },
          ]);
        }
        // Successfully understood messages arrive as separate "message" events
        // via the WebSocket push, so we don't double-add them here.
      }
    };

    wsRef.current = ws;
  }, [token]);

  useEffect(() => {
    connect();
    return () => {
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current);
      wsRef.current?.close();
    };
  }, [connect]);

  const send = useCallback(
    (text: string) => {
      if (wsRef.current?.readyState !== WebSocket.OPEN) return;
      wsRef.current.send(JSON.stringify({ type: "message", text }));
      setMessages((prev) => [
        ...prev,
        {
          id: newId(),
          direction: "out",
          role: "user",
          ref: "",
          text,
          at: new Date().toISOString(),
        },
      ]);
    },
    []
  );

  return { messages, deals, connected, trialExpired, send };
}
