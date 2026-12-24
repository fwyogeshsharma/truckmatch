import { useState, useRef, useEffect } from "react";
import { useChat } from "../hooks/useChat";
import MessageBubble from "./MessageBubble";
import ChatList from "./ChatList";
import LoadForm from "./LoadForm";
import type { User } from "../types";

interface Props {
  user: User;
}

export default function ChatWindow({ user }: Props) {
  const { chats, current, currentChat, messages, connected, trialExpired, formAsked, send, sendForm, repeat, newChat,
    openChat } = useChat(user.token);
  const [input, setInput] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [showList, setShowList] = useState(false);       // phones: the chat list opens over the chat
  const bottomRef = useRef<HTMLDivElement>(null);
  const shipper = user.role === "load_provider";

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {                                       // "form", "give form", "form bhejo" typed in this chat
    if (formAsked && shipper) setShowForm(true);
  }, [formAsked, shipper]);

  const handleSend = () => {
    const text = input.trim();
    if (!text || trialExpired) return;
    send(text);
    setInput("");
  };

  const placeholder = shipper
    ? 'Type "need truck" for step by step, or "Pune to Chennai 12 ton container today"'
    : 'Register truck: "Gaadi khali MH 04 KL 7781 32ft at Bhiwandi"';
  const hasLoad = !!currentChat?.load_id;

  return (
    <div className="chat-layout">
      <div className={`chat-sidebar ${showList ? "open" : ""}`}>
        <ChatList
          chats={chats}
          current={current}
          onOpen={(c) => { openChat(c); setShowList(false); }}
          onNew={() => { newChat(); setShowList(false); }}
          onRepeat={(id) => { repeat(id); setShowList(false); }}
        />
      </div>

      <div className="chat-main">
        <div className="chat-topbar">
          <button className="chats-toggle" onClick={() => setShowList(!showList)}>☰ Chats</button>
          <span className="chat-topbar-title">{currentChat?.title || "New chat"}</span>
          <button className="topbar-new" onClick={newChat}>+ New</button>
        </div>

        <div className="chat-messages">
          {messages.length === 0 && (
            <div className="chat-empty">
              <p>Welcome, {user.name}!</p>
              {shipper ? (
                <div className="hint">
                  <p>Each chat is for one load. Post it any way you like:</p>
                  <div className="start-options">
                    <button onClick={() => setShowForm(true)} disabled={!connected || trialExpired}>Fill a form</button>
                    <button onClick={() => send("need truck")} disabled={!connected || trialExpired}>Step by step</button>
                  </div>
                  <p>or type it, e.g. "Need truck Delhi to Meerut 12 ton open body tomorrow paint".</p>
                </div>
              ) : (
                <p className="hint">
                  Register your available truck to receive load offers. Share your vehicle details and location.
                </p>
              )}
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
              {shipper && !hasLoad && (
                <button className="form-btn" onClick={() => setShowForm(true)} disabled={!connected} title="Post a load with a form">
                  Form
                </button>
              )}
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

      {showForm && (
        <LoadForm
          onClose={() => setShowForm(false)}
          onSubmit={(f) => { sendForm(f); setShowForm(false); }}
        />
      )}
    </div>
  );
}
