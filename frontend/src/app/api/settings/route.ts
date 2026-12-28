import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function GET() {
  const { userId } = await auth();
  const u = encodeURIComponent(userId || "guest");
  const r = await callVirtualComputer(`/api/v1/ui/settings?user_key=${u}`);
  return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
}

export async function PUT(req: NextRequest) {
  const { userId } = await auth();
  const u = encodeURIComponent(userId || "guest");
  const body = await req.text();
  const r = await callVirtualComputer(`/api/v1/ui/settings?user_key=${u}`, { method: "PUT", body });
  return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
}
