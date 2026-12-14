import type { ChatMessage } from "../types";

interface Props {
  message: ChatMessage;
}

export default function MessageBubble({ message }: Props) {
  const isOut = message.direction === "out";
  const time = new Date(message.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  return (
    <div className={`bubble-row ${isOut ? "out" : "in"}`}>
      <div className={`bubble ${isOut ? "bubble-out" : "bubble-in"}`}>
        {!isOut && message.role && (
          <div className="bubble-role">{message.role === "carrier" ? "Carrier Agent" : "TruckMatch"}</div>
        )}
        <div className="bubble-text">{message.text}</div>
        <div className="bubble-time">{time}</div>
      </div>
    </div>
  );
}
