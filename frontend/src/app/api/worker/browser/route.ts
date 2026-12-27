import { NextRequest, NextResponse } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function POST(req: NextRequest) {
  try {
    const { userId } = await auth();
    const body = await req.json();
    const resp = await callVirtualComputer("/api/v1/worker/browse", {
      method: "POST",
      body: JSON.stringify({
        user_key: userId || "guest",
        session_id: body.session_id || null,
        action: body.action || "navigate",
        url: body.url || null,
        x: body.x ?? null,
        y: body.y ?? null,
        text: body.text || null,
        delta_y: body.delta_y ?? 400,
      }),
    });
    const data = await resp.json();
    return NextResponse.json(data, { status: resp.status });
  } catch (err) {
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Virtual computer unavailable" },
      { status: 503 }
    );
  }
}
