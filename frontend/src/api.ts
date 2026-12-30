import type { User, Deal } from "./types";

export const BASE = import.meta.env.VITE_API_URL || "http://localhost:8000";

export async function registerUser(data: {
  phone: string;
  name: string;
  role: string;
  company: string;
  company2?: string;
  company3?: string;
}): Promise<User> {
  const res = await fetch(`${BASE}/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Registration failed" }));
    throw new Error(err.detail || "Registration failed");
  }
  return res.json();
}

export async function getMe(token: string): Promise<User> {
  const res = await fetch(`${BASE}/me`, {
    headers: { Authorization: token },
  });
  if (!res.ok) throw new Error("Unauthorized");
  return res.json();
}

export async function saveCompanies(token: string, data: { company: string; company2: string; company3: string }): Promise<User> {
  const res = await fetch(`${BASE}/me/companies`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Authorization: token },
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not save" }));
    throw new Error(err.detail || "Could not save");
  }
  return res.json();
}

export async function setDefaultCompany(token: string, company: string): Promise<User> {
  const res = await fetch(`${BASE}/me/default-company`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", Authorization: token },
    body: JSON.stringify({ company }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Could not save" }));
    throw new Error(err.detail || "Could not save");
  }
  return res.json();
}

export async function getDeals(token: string): Promise<Deal[]> {
  const res = await fetch(`${BASE}/deals`, {
    headers: { Authorization: token },
  });
  return res.json();
}

export function wsUrl(token: string): string {
  const wsBase = BASE.replace(/^http/, "ws");
  return `${wsBase}/ws?token=${token}`;
}
