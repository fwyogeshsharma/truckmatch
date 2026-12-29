import { useState } from "react";
import type { CompanySizes, LoadFormFields } from "../types";
import CompanyLogo from "./CompanyLogo";

interface Props {
  companies: string[];                       // what a load can be for: the default company, then the user's own
  defaultCompany: string;                    // preselected
  defaultSet: boolean;                       // the user chose it with "Set as default" (not just the built-in first one)
  companyDefaults: Record<string, { goods?: string; truck_type?: string; truck_ton?: string }>;    // what the form starts with, per company
  companySizes: Record<string, CompanySizes>;                                  // companies that take only some truck sizes
  onSubmit: (form: LoadFormFields, makeDefault: boolean) => void;
  onClose: () => void;
}

const TRUCK_TYPES: [string, string][] = [
  ["open_body", "Open body"], ["container", "Container"], ["trailer", "Trailer"], ["tanker", "Tanker"],
  ["reefer", "Reefer (cold)"], ["tipper", "Tipper"], ["lcv", "LCV (small)"],
];
const GOODS = ["paint", "solar structure", "wire", "steel", "cement", "furniture", "fmcg", "food grains", "machinery", "chemicals", "textiles",
  "electronics", "auto parts", "pipes", "plastic", "paper", "fertilizer"];

const GENERIC = {           // the boxes of a company with no size rule
  ton: ["5 ton", "9 ton", "10 ton", "12 ton", "15 ton", "18 ton", "20 ton", "25 ton", "30 ton", "35 ton", "40 ton"],
  wheel: ["6 wheel", "10 wheel", "12 wheel", "14 wheel", "16 wheel", "18 wheel"],
  feet: ["17 feet", "19 feet", "20 feet", "22 feet", "24 feet", "32 feet", "40 feet"],
};

const LINKS: Record<string, string> = {   // the same truck said both ways
  "9 ton": "6 wheel", "6 wheel": "9 ton", "18 ton": "10 wheel", "10 wheel": "18 ton",
  "25 ton": "12 wheel", "12 wheel": "25 ton", "30 ton": "14 wheel", "14 wheel": "30 ton",
};

const today = () => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};

// The load as fields: nothing to guess. Route and weight are required; the rest has defaults.
const empty = (company = ""): LoadFormFields => ({
  from: "", to: "", weight: "", truck_type: "open_body", date: today(), goods: "", budget: "", notes: "", company, truck_ton: "", truck_wheels: "", truck_feet: "",
});

export default function LoadForm({ companies, defaultCompany, defaultSet, companyDefaults, onSubmit, onClose }: Props) {
  const first = companies.includes(defaultCompany) ? defaultCompany : companies[0] || "";   // e.g. Berger
  // A company's own starting values (e.g. Berger: paint and putty, open body) fill the form until the user types over them.
  const start = (company: string): LoadFormFields => ({ ...empty(company), ...companyDefaults[company] });
  const [f, setF] = useState<LoadFormFields>(() => start(first));
  const [asDefault, setAsDefault] = useState(defaultSet && first === defaultCompany);
  const [touched, setTouched] = useState<Set<string>>(new Set());
  const set = (k: keyof LoadFormFields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => {
    setTouched(new Set(touched).add(k));
    setF({ ...f, [k]: e.target.value });
  };
  const pickCompany = (e: React.ChangeEvent<HTMLSelectElement>) => {
    const company = e.target.value, d = companyDefaults[company] || {};
    setF({ ...f, company, truck_ton: d.truck_ton || "", truck_wheels: "", truck_feet: "", ...(touched.has("goods") ? {} : { goods: d.goods || "" }),
      ...(touched.has("truck_type") ? {} : { truck_type: d.truck_type || "open_body" }) });
    setAsDefault(defaultSet && company === defaultCompany);          // the box shows whether THIS company is the default
  };
  // One format for every company: the same boxes, the same choices, nothing required. The user only selects. The company's
  // own size rule is checked by the agent (in chat, and again before a call), not by changing the form.
  const picked = { ton: f.truck_ton, wheel: f.truck_wheels };
  const mismatch = !!(picked.ton && picked.wheel && LINKS[picked.ton] && LINKS[picked.ton] !== picked.wheel);   // 25 ton with 10 wheel
  const pickSize = (k: "truck_ton" | "truck_wheels" | "truck_feet") => (e: React.ChangeEvent<HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.value });
  const ok = f.from.trim() && f.to.trim() && Number(f.weight) > 0 && !mismatch;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <form
        className="load-form"
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e) => { e.preventDefault(); if (ok) onSubmit(f, asDefault); }}
        aria-labelledby="lf-title"
      >
        <h3 id="lf-title">Post a load</h3>

        <div className="lf-body">
          <div className="lf-grid">
            <div className="lf-field lf-wide">
              <label htmlFor="lf-company">Company <span className="lf-req">*</span></label>
              <div className="lf-company">
                <select id="lf-company" value={f.company} onChange={pickCompany} disabled={companies.length === 0}>
                  {companies.length === 0 && <option value="">No company available for this account</option>}
                  {companies.map((c) => <option key={c} value={c}>{c}</option>)}
                </select>
                <div className="lf-logo"><CompanyLogo key={f.company} company={f.company} /></div>
              </div>
              <label className="lf-check" htmlFor="lf-default">
                <input id="lf-default" type="checkbox" checked={asDefault} onChange={(e) => setAsDefault(e.target.checked)} disabled={!f.company} />
                <span>Set {f.company || "this company"} as my default for new chats</span>
              </label>
              <small className="lf-hint">This chat will be for this company's loads only.</small>
            </div>

            <div className="lf-field">
              <label htmlFor="lf-from">From <span className="lf-req">*</span></label>
              <input id="lf-from" value={f.from} onChange={set("from")} placeholder="e.g. Mumbai" autoFocus autoComplete="off" />
            </div>
            <div className="lf-field">
              <label htmlFor="lf-to">To <span className="lf-req">*</span></label>
              <input id="lf-to" value={f.to} onChange={set("to")} placeholder="e.g. Delhi" autoComplete="off" />
            </div>

            <div className="lf-field">
              <label htmlFor="lf-weight">Weight (ton) <span className="lf-req">*</span></label>
              <input id="lf-weight" type="number" inputMode="decimal" min="0.1" step="0.1" value={f.weight} onChange={set("weight")} placeholder="e.g. 10" />
            </div>
            <div className="lf-field">
              <label htmlFor="lf-truck">Truck type</label>
              <select id="lf-truck" value={f.truck_type} onChange={set("truck_type")}>
                {TRUCK_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select>
            </div>

            <div className="lf-size lf-wide">
              <div className="lf-size-title">Truck size <span className="lf-opt">(optional)</span></div>
              <div className="lf-size-boxes">
                <div className="lf-field">
                  <label htmlFor="lf-size-ton">Ton</label>
                  <select id="lf-size-ton" value={f.truck_ton} onChange={pickSize("truck_ton")}>
                    <option value="">Any</option>
                    {GENERIC.ton.map((o) => <option key={o} value={o}>{o.replace(" ton", "")} ton</option>)}
                  </select>
                </div>
                <div className="lf-field">
                  <label htmlFor="lf-size-wheel">Wheels</label>
                  <select id="lf-size-wheel" value={f.truck_wheels} onChange={pickSize("truck_wheels")}>
                    <option value="">Any</option>
                    {GENERIC.wheel.map((o) => <option key={o} value={o}>{o.replace(" wheel", "")} wheel</option>)}
                  </select>
                </div>
                <div className="lf-field lf-size-feet">
                  <label htmlFor="lf-size-feet">Body length (feet)</label>
                  <select id="lf-size-feet" value={f.truck_feet} onChange={pickSize("truck_feet")}>
                    <option value="">Any</option>
                    {GENERIC.feet.map((o) => <option key={o} value={o}>{o.replace(" feet", "")} feet</option>)}
                  </select>
                </div>
              </div>
              <small className={`lf-hint lf-size-hint${mismatch ? " lf-bad" : ""}`}>
                {mismatch ? `${picked.ton} is a ${LINKS[picked.ton]} truck, not ${picked.wheel}. Choose the same truck in both boxes.`
                  : "Pick the size you need. If the company takes only some sizes, the agent asks you in the chat."}
              </small>
            </div>

            <div className="lf-field">
              <label htmlFor="lf-date">Loading date</label>
              <input id="lf-date" type="date" value={f.date} min={today()} onChange={set("date")} />
            </div>
            <div className="lf-field">
              <label htmlFor="lf-goods">Goods</label>
              <input id="lf-goods" list="goods-list" value={f.goods} onChange={set("goods")} placeholder="e.g. paint" autoComplete="off" />
              <datalist id="goods-list">{GOODS.map((g) => <option key={g} value={g} />)}</datalist>
            </div>

            <div className="lf-field lf-wide">
              <label htmlFor="lf-budget">Route rate ₹ <span className="lf-opt">(told to truck owners, optional)</span></label>
              <input id="lf-budget" type="number" inputMode="numeric" min="0" step="100" value={f.budget} onChange={set("budget")} placeholder="market rate if empty" />
            </div>
            <div className="lf-field lf-wide">
              <label htmlFor="lf-notes">Notes <span className="lf-opt">(optional)</span></label>
              <textarea id="lf-notes" value={f.notes} onChange={set("notes")} rows={2} maxLength={300} placeholder="loading point, timing, anything else" />
            </div>
          </div>
        </div>

        <div className="lf-actions">
          <button type="button" className="lf-btn lf-ghost" onClick={() => { setF(start(first)); setTouched(new Set()); }}>Clear</button>
          <span className="lf-spacer" />
          <button type="button" className="lf-btn lf-secondary" onClick={onClose}>Cancel</button>
          <button type="submit" className="lf-btn lf-primary" disabled={!ok}>Post load</button>
        </div>
      </form>
    </div>
  );
}
