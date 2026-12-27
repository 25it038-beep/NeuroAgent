export function getWorkerUrl(): string {
  return (process.env.NEURO_WORKER_URL || "").replace(/\/$/, "");
}

export async function callVirtualComputer(path: string, init: RequestInit = {}): Promise<Response> {
  const base = getWorkerUrl();
  if (!base) {
    throw new Error("NEURO_WORKER_URL is not configured. Connect a persistent virtual computer worker.");
  }
  const headers = new Headers(init.headers || {});
  if (!headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (process.env.NEURO_WORKER_TOKEN) {
    headers.set("X-Worker-Token", process.env.NEURO_WORKER_TOKEN);
  }
  return fetch(`${base}${path}`, { ...init, headers });
}
