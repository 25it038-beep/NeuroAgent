import { callVirtualComputer } from "@/lib/server/worker";

export async function GET() {
  const r = await callVirtualComputer("/api/v1/test-center/suites");
  return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
}
