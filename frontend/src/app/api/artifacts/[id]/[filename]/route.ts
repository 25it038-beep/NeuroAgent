import { NextRequest, NextResponse } from "next/server";
import { callVirtualComputer } from "@/lib/server/worker";

export async function GET(
  _req: NextRequest,
  context: { params: Promise<{ id: string; filename: string }> }
) {
  try {
    const { id, filename } = await context.params;
    const resp = await callVirtualComputer(
      `/api/v1/artifacts/download/${encodeURIComponent(id)}/${encodeURIComponent(filename)}`,
      { method: "GET" }
    );
    if (!resp.ok) {
      return NextResponse.json({ detail: "Artifact not found" }, { status: resp.status });
    }
    const buf = await resp.arrayBuffer();
    return new NextResponse(buf, {
      status: 200,
      headers: {
        "Content-Type": resp.headers.get("content-type") || "application/octet-stream",
        "Content-Disposition": `attachment; filename="${filename}"`,
      },
    });
  } catch (err) {
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Artifact service unavailable" },
      { status: 503 }
    );
  }
}
