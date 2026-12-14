import { useState, useRef, useEffect } from "react";
import { useChat } from "../hooks/useChat";
import MessageBubble from "./MessageBubble";
import DealsList from "./DealsList";
import type { User } from "../types";

interface Props {
  user: User;
}

export default function ChatWindow({ user }: Props) {
  const { messages, deals, connected, trialExpired, send } = useChat(user.token);
  const [input, setInput] = useState("");
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const handleSend = () => {
    const text = input.trim();
    if (!text || trialExpired) return;
    send(text);
    setInput("");
  };

  const placeholder = user.role === "load_provider"
    ? 'Post a load: "Need truck Pune to Chennai 12 ton container today"'
    : 'Register truck: "Gaadi khali MH 04 KL 7781 32ft at Bhiwandi"';

  return (
    <div className="chat-layout">
      <div className="chat-sidebar">
        <DealsList deals={deals} />
      </div>

      <div className="chat-main">
        <div className="chat-messages">
          {messages.length === 0 && (
            <div className="chat-empty">
              <p>Welcome, {user.name}!</p>
              <p className="hint">
                {user.role === "load_provider"
                  ? "Post your load requirement to get started. Describe the route, weight, truck type, and pickup date."
                  : "Register your available truck to receive load offers. Share your vehicle details and location."}
              </p>
            </div>
          )}
          {messages.map((m) => (
            <MessageBubble key={m.id} message={m} />
          ))}
          <div ref={bottomRef} />
        </div>

        <div className="chat-input-bar">
          {trialExpired ? (
            <div className="trial-expired-input">
              Your free trial has expired. Contact us to upgrade your account.
            </div>
          ) : (
            <>
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && handleSend()}
                placeholder={connected ? placeholder : "Connecting..."}
                disabled={!connected}
              />
              <button onClick={handleSend} disabled={!connected || !input.trim()}>
                Send
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
