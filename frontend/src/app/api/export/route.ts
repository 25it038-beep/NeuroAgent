import { NextRequest, NextResponse } from "next/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function POST(req: NextRequest) {
  try {
    const body = await req.json();
    const resp = await callVirtualComputer("/api/v1/export-bundle", {
      method: "POST",
      body: JSON.stringify(body),
    });
    if (!resp.ok) {
      const err = await resp.text();
      return NextResponse.json({ detail: `Export failed: ${err}` }, { status: resp.status });
    }
    const buf = await resp.arrayBuffer();
    return new NextResponse(buf, {
      status: 200,
      headers: {
        "Content-Type": resp.headers.get("content-type") || "application/octet-stream",
        "Content-Disposition": resp.headers.get("content-disposition") || 'attachment; filename="neuro-export"',
      },
    });
  } catch (err) {
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Export service unavailable" },
      { status: 503 }
    );
  }
}
