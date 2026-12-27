export interface UserProfile {
  id: string;
  email: string;
  name: string;
  email_verified: boolean;
  totp_enabled: boolean;
  token_quota_daily: number;
  tokens_used_today: number;
  google_drive_connected?: boolean;
  nvidia_configured?: boolean;
  telegram_configured?: boolean;
}

export interface ProjectItem {
  id: string;
  owner_id: string;
  name: string;
  description: string;
  project_type: "agent" | "app" | "fullstack";
  framework: string;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface TaskItem {
  id: string;
  project_id: string;
  mode: "agent" | "build" | "fullstack";
  prompt: string;
  model: string;
  status: string;
  plan_json: string;
  result_summary: string;
  error_message: string;
  tokens_used: number;
  estimated_cost_usd: number;
  created_at: string;
  steps?: TaskStep[];
}

export interface TaskStep {
  id: string;
  step_index: number;
  title: string;
  tool_name: string;
  tool_input_json: string;
  tool_output_json: string;
  status: string;
  requires_approval: number;
  approved: number | null;
}

export const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL || process.env.NEXT_PUBLIC_API_URL || "").replace(/\/$/, "");

export function apiUrl(path: string): string {
  return `${API_BASE}${path}`;
}

const ACCESS_KEY = "neuro_access_token";
const REFRESH_KEY = "neuro_refresh_token";

export function getStoredTokens() {
  if (typeof window === "undefined") return { access: "", refresh: "" };
  return {
    access: localStorage.getItem(ACCESS_KEY) || "",
    refresh: localStorage.getItem(REFRESH_KEY) || "",
  };
}

export function setStoredTokens(access: string, refresh: string) {
  if (typeof window === "undefined") return;
  localStorage.setItem(ACCESS_KEY, access);
  localStorage.setItem(REFRESH_KEY, refresh);
}

export function clearStoredTokens() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(ACCESS_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

export async function apiFetch<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  const { access, refresh } = getStoredTokens();
  const headers = new Headers(init.headers || {});
  if (!headers.has("Content-Type") && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (access) {
    headers.set("Authorization", `Bearer ${access}`);
  }

  let res = await fetch(apiUrl(path), { ...init, headers, credentials: "include" });

  if (res.status === 401 && refresh && !path.includes("/auth/refresh")) {
    const r = await fetch(apiUrl("/api/auth/refresh"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: refresh }),
      credentials: "include",
    });
    if (r.ok) {
      const tok = await r.json();
      setStoredTokens(tok.access_token, tok.refresh_token);
      headers.set("Authorization", `Bearer ${tok.access_token}`);
      res = await fetch(apiUrl(path), { ...init, headers, credentials: "include" });
    } else {
      clearStoredTokens();
    }
  }

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const err = await res.json();
      if (err?.detail) detail = typeof err.detail === "string" ? err.detail : JSON.stringify(err.detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }

  return res.json() as Promise<T>;
}
