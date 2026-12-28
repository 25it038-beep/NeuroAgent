import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function GET(_req: NextRequest, ctx: { params: Promise<{ id: string; path: string[] }> }) {
  const { userId } = await auth();
  const { id, path } = await ctx.params;
  const u = encodeURIComponent(userId || "guest");
  const rel = path.map(encodeURIComponent).join("/");
  const r = await callVirtualComputer(`/api/v1/ui/tasks/${encodeURIComponent(id)}/file/${rel}?user_key=${u}`);
  return new Response(r.body, {
    status: r.status,
    headers: { "Content-Type": r.headers.get("content-type") || "text/plain; charset=utf-8" },
  });
}
