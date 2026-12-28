import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function GET(_req: NextRequest, ctx: { params: Promise<{ id: string }> }) {
  const { userId } = await auth();
  const { id } = await ctx.params;
  const u = encodeURIComponent(userId || "guest");
  const r = await callVirtualComputer(`/api/v1/ui/tasks/${encodeURIComponent(id)}/export-zip?user_key=${u}`);
  return new Response(r.body, {
    status: r.status,
    headers: {
      "Content-Type": "application/zip",
      "Content-Disposition": `attachment; filename="neuro-${id}.zip"`,
    },
  });
}
