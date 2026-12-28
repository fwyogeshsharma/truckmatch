export interface User {
  phone: string;
  name: string;
  role: "load_provider" | "vehicle_provider";
  company: string;
  company2?: string;
  company3?: string;
  default_company?: string;                 // the company new chats start with
  default_set?: boolean;                    // the user chose it ("set as default" in the load form)
  default_companies?: string[];
  company_defaults?: Record<string, { goods?: string; truck_type?: string }>;   // what the form starts with per company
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

export interface ChatMeta {
  chat: string;
  title: string;
  created?: string | null;
  updated?: string | null;
  load_id: string | null;
  state: string | null;
  price: number | null;
  route: string | null;
  company?: string | null;
}

export interface LoadFormFields {
  from: string;
  to: string;
  weight: string;
  truck_type: string;
  date: string;
  goods: string;
  budget: string;
  notes: string;
  company: string;
}
