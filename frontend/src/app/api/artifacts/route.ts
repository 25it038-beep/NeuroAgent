import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function GET() {
  const { userId } = await auth();
  const u = encodeURIComponent(userId || "guest");
  const r = await callVirtualComputer(`/api/v1/ui/artifacts?user_key=${u}`);
  return new Response(r.body, { status: r.status, headers: { "Content-Type": "application/json" } });
}
