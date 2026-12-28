import { useState } from "react";
import type { User } from "../types";
import { registerUser } from "../api";

interface Props {
  onRegistered: (user: User) => void;
}

export default function Registration({ onRegistered }: Props) {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [role, setRole] = useState<"load_provider" | "vehicle_provider">("load_provider");
  const [company, setCompany] = useState("");
  const [company2, setCompany2] = useState("");
  const [company3, setCompany3] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (!name.trim() || !phone.trim()) {
      setError("Name and phone number are required.");
      return;
    }
    setSubmitting(true);
    try {
      const user = await registerUser({ phone: phone.trim(), name: name.trim(), role,
        company: company.trim(),
        // only a load provider posts loads for companies: up to three, chosen from when a load is posted
        company2: role === "load_provider" ? company2.trim() : "",
        company3: role === "load_provider" ? company3.trim() : "",
      });
      onRegistered(user);
    } catch (err: any) {
      setError(err.message || "Registration failed. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="register-page">
      <div className="register-card">
        <div className="register-header">
          <h1>TruckMatch</h1>
          <p className="subtitle">India's freight matching platform</p>
          <div className="trial-badge">First 3 months FREE</div>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="field">
            <label htmlFor="name">Full Name</label>
            <input id="name" type="text" value={name} onChange={(e) => setName(e.target.value)}
                   placeholder="e.g. Sanjay Sharma" required />
          </div>

          <div className="field">
            <label htmlFor="phone">Phone Number</label>
            <input id="phone" type="tel" value={phone} onChange={(e) => setPhone(e.target.value)}
                   placeholder="e.g. 9820011223" required />
          </div>

          <div className="field">
            <label>I am a</label>
            <div className="role-options">
              <label className={`role-option ${role === "load_provider" ? "selected" : ""}`}>
                <input type="radio" name="role" value="load_provider"
                       checked={role === "load_provider"} onChange={() => setRole("load_provider")} />
                <span className="role-icon">📦</span>
                <span>Load Provider</span>
              </label>
              <label className={`role-option ${role === "vehicle_provider" ? "selected" : ""}`}>
                <input type="radio" name="role" value="vehicle_provider"
                       checked={role === "vehicle_provider"} onChange={() => setRole("vehicle_provider")} />
                <span className="role-icon">🚛</span>
                <span>Vehicle Provider</span>
              </label>
            </div>
          </div>

          <div className="field">
            <label htmlFor="company">{role === "load_provider" ? "Company 1" : "Company / Business Name"}</label>
            <input id="company" type="text" value={company} onChange={(e) => setCompany(e.target.value)}
                   placeholder="e.g. Sharma Transport" />
          </div>

          {role === "load_provider" && (
            <>
              <div className="field">
                <label htmlFor="company2">Company 2 (optional)</label>
                <input id="company2" type="text" value={company2} onChange={(e) => setCompany2(e.target.value)}
                       placeholder="e.g. Sharma Logistics" />
              </div>
              <div className="field">
                <label htmlFor="company3">Company 3 (optional)</label>
                <input id="company3" type="text" value={company3} onChange={(e) => setCompany3(e.target.value)}
                       placeholder="e.g. Sharma Exports" />
                <small className="hint-small">With more than one company, the agent asks which one each load is for before calling.</small>
              </div>
            </>
          )}

          {error && <div className="error-msg">{error}</div>}

          <button type="submit" disabled={submitting}>
            {submitting ? "Registering..." : "Start Free Trial"}
          </button>
        </form>
      </div>
    </div>
  );
}
