import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function GET(_req: NextRequest, ctx: { params: Promise<{ id: string; filename: string }> }) {
  const { userId } = await auth();
  const { id, filename } = await ctx.params;
  const u = encodeURIComponent(userId || "guest");
  const r = await callVirtualComputer(
    `/api/v1/ui/tasks/${encodeURIComponent(id)}/artifact-html/${encodeURIComponent(filename)}?user_key=${u}`
  );
  return new Response(r.body, {
    status: r.status,
    headers: { "Content-Type": r.headers.get("content-type") || "text/html" },
  });
}
