import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

async function proxy(req: NextRequest, ctx: { params: Promise<{ id: string; path: string[] }> }) {
  const { userId } = await auth();
  const { id, path } = await ctx.params;
  const u = encodeURIComponent(userId || "guest");
  const sub = path.map(encodeURIComponent).join("/");
  const qs = req.nextUrl.search ? "&" + req.nextUrl.search.slice(1) : "";
  const body = req.method === "GET" || req.method === "HEAD" ? undefined : await req.arrayBuffer();
  const r = await callVirtualComputer(
    `/api/v1/ui/tasks/${encodeURIComponent(id)}/preview/${sub}?user_key=${u}${qs}`,
    {
      method: req.method,
      body: body ? Buffer.from(body) : undefined,
      headers: { "Content-Type": req.headers.get("content-type") || "application/octet-stream" },
    }
  );
  return new Response(r.body, {
    status: r.status,
    headers: { "Content-Type": r.headers.get("content-type") || "application/octet-stream" },
  });
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const DELETE = proxy;
export const PATCH = proxy;
