import type { Deal } from "../types";

interface Props {
  deals: Deal[];
}

const STATE_LABELS: Record<string, string> = {
  new: "New",
  quoted: "Quoted",
  searching: "Finding trucks...",
  need_approval: "Needs approval",
  booked: "Booked",
  no_trucks: "No trucks found",
};

export default function DealsList({ deals }: Props) {
  if (deals.length === 0) {
    return (
      <div className="deals-empty">
        <h3>Your Deals</h3>
        <p>No active deals yet. Start a conversation to create one.</p>
      </div>
    );
  }

  return (
    <div className="deals-list">
      <h3>Your Deals</h3>
      {deals.map((d) => (
        <div key={d.load_id} className={`deal-card deal-${d.state}`}>
          <div className="deal-route">{d.route}</div>
          <div className="deal-state">{STATE_LABELS[d.state] || d.state}</div>
          {d.price && <div className="deal-price">₹{d.price.toLocaleString("en-IN")}</div>}
          {d.truck && <div className="deal-truck">{d.truck}</div>}
        </div>
      ))}
    </div>
  );
}
