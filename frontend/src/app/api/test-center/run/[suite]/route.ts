import { NextRequest } from "next/server";
import { callVirtualComputer } from "@/lib/server/worker";

export const maxDuration = 60;

export async function POST(_req: NextRequest, ctx: { params: Promise<{ suite: string }> }) {
  const { suite } = await ctx.params;
  const r = await callVirtualComputer(`/api/v1/test-center/run/${encodeURIComponent(suite)}`, { method: "POST" });
  return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
}
