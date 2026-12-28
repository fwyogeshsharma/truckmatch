import { useState, useRef, useEffect } from "react";
import { useChat } from "../hooks/useChat";
import MessageBubble from "./MessageBubble";
import ChatList from "./ChatList";
import LoadForm from "./LoadForm";
import CompanyLogo from "./CompanyLogo";
import { setDefaultCompany } from "../api";
import type { User } from "../types";

interface Props {
  user: User;
  onUser?: (u: User) => void;              // the user changed (e.g. a new default company)
}

export default function ChatWindow({ user, onUser }: Props) {
  const { chats, current, currentChat, messages, connected, trialExpired, formAsked, send, sendForm, repeat, newChat,
    openChat, clearChat, deleteChat } = useChat(user.token);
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
          <div className="logo-slot"><CompanyLogo company={currentChat?.company} /></div>
          <span className="chat-topbar-title">{currentChat?.title || "New chat"}</span>
          <button
            className="topbar-btn"
            disabled={!connected || messages.length === 0}
            title="Remove this chat's messages. Its load stays."
            onClick={() => window.confirm("Clear the messages of this chat? Its load stays.") && clearChat(current)}
          >
            Clear
          </button>
          <button
            className="topbar-btn danger"
            disabled={!connected}
            title="Delete this chat and its load"
            onClick={() => window.confirm(hasLoad
              ? "Delete this chat and its load? Calls waiting for this load are cancelled too."
              : "Delete this chat?") && deleteChat(current)}
          >
            Delete
          </button>
        </div>

        {currentChat?.company && (
          <div className="chat-company-banner">
            <CompanyLogo company={currentChat.company} />
            <div>
              <div className="chat-company-name">{currentChat.company}</div>
              <div className="chat-company-note">This chat is for {currentChat.company} loads only</div>
            </div>
          </div>
        )}

        <div className="chat-messages">
          {messages.length === 0 && (
            <div className="chat-empty">
              <p>Namaste {user.name}! I'm Tez Setu, your truck booking assistant.</p>
              {shipper ? (
                <div className="hint">
                  <p className="hint-lead">What do you want to move today?</p>
                  <p>Tell me from where to where and how many tons, e.g. "Delhi to Meerut 12 ton paint tomorrow".
                    I'll give you today's market rate and find truck owners for it.</p>
                  <p className="hint-small">Type "need truck" to go step by step, or "form" to fill a form.</p>
                </div>
              ) : (
                <div className="hint">
                  <p className="hint-lead">Is your truck free today?</p>
                  <p>Tell me your truck and where it is, e.g. "Gaadi khali MH 04 KL 7781 32ft at Bhiwandi".
                    I'll send you loads going your way.</p>
                </div>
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
                <button className="form-btn" onClick={() => setShowForm(true)} disabled={!connected}
                        title={`Post a ${user.default_company || ""} load with a form`.replace("  ", " ")}>
                  {user.default_company ? (<><span className="form-btn-logo"><CompanyLogo company={user.default_company} /></span>{user.default_company}</>) : "Form"}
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
          companies={[...(user.default_companies || [user.default_company]), user.company, user.company2, user.company3]
            .filter((c, i, a): c is string => !!c && !!c.trim() && a.findIndex((x) => x?.toLowerCase() === c.toLowerCase()) === i)}
          defaultCompany={user.default_company || ""}
          companyDefaults={user.company_defaults || {}}
          companySizes={user.company_sizes || {}}
          onClose={() => setShowForm(false)}
          defaultSet={!!user.default_set}
          onSubmit={(f, makeDefault) => {
            sendForm(f);
            setShowForm(false);
            const isDefault = !!user.default_set && f.company === user.default_company;
            const next = makeDefault && !isDefault ? f.company : !makeDefault && isDefault ? "" : null;   // null: no change
            if (next !== null) {
              setDefaultCompany(user.token, next).then((u) => onUser?.({ ...u, token: user.token })).catch(() => {});
            }
          }}
        />
      )}
    </div>
  );
}
