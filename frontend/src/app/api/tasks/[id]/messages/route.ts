import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function POST(req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { userId } = await auth();
  const { id } = await ctx.params;
  const u = encodeURIComponent(userId || "guest");
  const body = await req.text();
  const r = await callVirtualComputer(`/api/v1/ui/tasks/${encodeURIComponent(id)}/messages?user_key=${u}`, { method: "POST", body });
  return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
}
