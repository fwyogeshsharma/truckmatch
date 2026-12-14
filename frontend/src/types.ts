export interface User {
  phone: string;
  name: string;
  role: "load_provider" | "vehicle_provider";
  company: string;
  token: string;
  trial: TrialInfo;
}

export interface TrialInfo {
  active: boolean;
  days_remaining: number;
  expires_at: string;
}

export interface ChatMessage {
  id: string;
  direction: "in" | "out";
  role: string;
  ref: string;
  text: string;
  at: string;
}

export interface Deal {
  load_id: string;
  route: string;
  state: string;
  price: number | null;
  band: [number, number, number];
  truck: string | null;
}
