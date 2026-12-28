import type { ChatMeta } from "../types";
import CompanyLogo from "./CompanyLogo";

interface Props {
  chats: ChatMeta[];
  current: string;
  onOpen: (chat: string) => void;
  onNew: () => void;
  onRepeat: (loadId: string) => void;
}

const STATE_LABELS: Record<string, string> = {
  new: "New",
  quoted: "Quoted",
  searching: "Finding trucks...",
  need_approval: "Needs approval",
  booked: "Booked",
  no_trucks: "No trucks found",
  cancelled: "Cancelled",
};

// One chat per load. Repeat copies a chat's load into a new chat (only the date changes).
export default function ChatList({ chats, current, onOpen, onNew, onRepeat }: Props) {
  return (
    <div className="chat-list">
      <div className="chat-list-head">
        <h3>Your chats</h3>
        <button className="new-chat-btn" onClick={onNew}>+ New chat</button>
      </div>
      {chats.length === 0 && <p className="chat-list-empty">No chats yet.</p>}
      {chats.map((c) => (
        <div
          key={c.chat}
          className={`chat-card ${c.chat === current ? "active" : ""} ${c.state ? `deal-${c.state}` : ""}`}
          onClick={() => onOpen(c.chat)}
        >
          <div className="chat-card-row">
            <div className="logo-slot"><CompanyLogo company={c.company} /></div>
            <div className="chat-card-body">
              <div className="chat-card-title">{c.company ? c.title.replace(` · ${c.company}`, "") : c.title}</div>
              {c.company && <div className="chat-card-company">{c.company}</div>}
              <div className="chat-card-meta">
                <span>{c.state ? STATE_LABELS[c.state] || c.state : c.load_id ? "" : "No load yet"}</span>
                {c.price ? <span className="chat-card-price">₹{c.price.toLocaleString("en-IN")}</span> : null}
              </div>
            </div>
          </div>
          {c.load_id && (
            <button
              className="repeat-btn"
              title="Post this load again in a new chat"
              onClick={(e) => { e.stopPropagation(); onRepeat(c.load_id!); }}
            >
              Repeat
            </button>
          )}
        </div>
      ))}
    </div>
  );
}
