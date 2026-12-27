import { NextRequest, NextResponse } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function POST(req: NextRequest) {
  try {
    const { userId } = await auth();
    const body = await req.json();
    const resp = await callVirtualComputer("/api/v1/worker/run", {
      method: "POST",
      body: JSON.stringify({
        user_key: userId || "guest",
        project_key: String(body.project_key || "default"),
        command: String(body.command || ""),
        files: body.files || {},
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
