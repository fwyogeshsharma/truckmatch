import { useState } from "react";
import type { LoadFormFields } from "../types";

interface Props {
  onSubmit: (form: LoadFormFields) => void;
  onClose: () => void;
}

const TRUCK_TYPES: [string, string][] = [
  ["open_body", "Open body"], ["container", "Container"], ["trailer", "Trailer"], ["tanker", "Tanker"],
  ["reefer", "Reefer (cold)"], ["tipper", "Tipper"], ["lcv", "LCV (small)"],
];
const GOODS = ["paint", "steel", "cement", "furniture", "fmcg", "food grains", "machinery", "chemicals", "textiles",
  "electronics", "auto parts", "pipes", "plastic", "paper", "fertilizer"];

const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

// The load as fields: nothing to guess. Route and weight are required; the rest has defaults.
const empty = (): LoadFormFields => ({
  from: "", to: "", weight: "", truck_type: "open_body", date: today(), goods: "", budget: "", notes: "",
});

export default function LoadForm({ onSubmit, onClose }: Props) {
  const [f, setF] = useState<LoadFormFields>(empty);
  const set = (k: keyof LoadFormFields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setF({ ...f, [k]: e.target.value });
  const ok = f.from.trim() && f.to.trim() && Number(f.weight) > 0;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form
        className="load-form"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => { e.preventDefault(); if (ok) onSubmit(f); }}
      >
        <h3>Post a load</h3>
        <div className="form-row">
          <label>From *<input value={f.from} onChange={set("from")} placeholder="e.g. Mumbai" autoFocus /></label>
          <label>To *<input value={f.to} onChange={set("to")} placeholder="e.g. Delhi" /></label>
        </div>
        <div className="form-row">
          <label>Weight (ton) *
            <input type="number" min="0.1" step="0.1" value={f.weight} onChange={set("weight")} placeholder="e.g. 10" />
          </label>
          <label>Truck type
            <select value={f.truck_type} onChange={set("truck_type")}>
              {TRUCK_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
        </div>
        <div className="form-row">
          <label>Loading date<input type="date" value={f.date} min={today()} onChange={set("date")} /></label>
          <label>Goods
            <input list="goods-list" value={f.goods} onChange={set("goods")} placeholder="e.g. paint" />
            <datalist id="goods-list">{GOODS.map((g) => <option key={g} value={g} />)}</datalist>
          </label>
        </div>
        <div className="form-row">
          <label>Budget ₹ (optional)
            <input type="number" min="0" step="100" value={f.budget} onChange={set("budget")} placeholder="market rate if empty" />
          </label>
        </div>
        <label className="form-notes">Notes (optional)
          <textarea value={f.notes} onChange={set("notes")} rows={2} maxLength={300} placeholder="loading point, timing, anything else" />
        </label>
        <div className="form-actions">
          <button type="button" className="secondary clear-form" onClick={() => setF(empty())}>Clear</button>
          <button type="button" className="secondary" onClick={onClose}>Cancel</button>
          <button type="submit" disabled={!ok}>Post load</button>
        </div>
      </form>
    </div>
  );
}
