import { callVirtualComputer } from "@/lib/server/worker";

export async function GET() {
  const r = await callVirtualComputer("/api/v1/test-center/report");
  return new Response(r.body, {
    status: r.status,
    headers: {
      "Content-Type": "text/markdown; charset=utf-8",
      "Content-Disposition": 'attachment; filename="neuro-verification-report.md"',
    },
  });
}
