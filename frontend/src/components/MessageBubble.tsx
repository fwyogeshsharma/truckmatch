import type { ChatMessage } from "../types";
import { BASE } from "../api";

interface Props {
  message: ChatMessage;
}

// A line "[[map:/trip/<token>/map]]" in a message is the road map of a trip (the RR agent's check-in call): drawn here.
const MAP = /\n?\[\[map:(\/trip\/[A-Za-z0-9_-]+\/map)\]\]/;

export default function MessageBubble({ message }: Props) {
  const isOut = message.direction === "out";
  const time = new Date(message.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const found = message.text.match(MAP);
  const text = found ? message.text.replace(MAP, "").trim() : message.text;

  return (
    <div className={`bubble-row ${isOut ? "out" : "in"}`}>
      <div className={`bubble ${isOut ? "bubble-out" : "bubble-in"}`}>
        {!isOut && message.role && (
          <div className="bubble-role">{message.role === "carrier" ? "Carrier Agent" : "TruckMatch"}</div>
        )}
        <div className="bubble-text">{text}</div>
        {found && (
          <>
            <iframe className="bubble-map" src={`${BASE}${found[1]}`} title="Trip map" loading="lazy" />
            <a className="bubble-map-link" href={`${BASE}${found[1]}`} target="_blank" rel="noreferrer">Open the map in a new tab</a>
          </>
        )}
        <div className="bubble-time">{time}</div>
      </div>
    </div>
  );
}
