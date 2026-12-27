import { NextRequest, NextResponse } from "next/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const endpoint = body.session_id ? "/api/v1/browser/actions" : "/api/v1/browser/sessions";
    const resp = await callVirtualComputer(endpoint, {
      method: "POST",
      body: JSON.stringify(body),
      headers: { Authorization: req.headers.get("authorization") || "" },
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
