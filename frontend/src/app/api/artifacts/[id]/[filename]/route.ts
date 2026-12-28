import { NextRequest, NextResponse } from "next/server";
import { callVirtualComputer } from "@/lib/server/worker";

const MIME_MAP: Record<string, string> = {
  pdf: "application/pdf",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  zip: "application/zip",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  svg: "image/svg+xml",
  html: "text/html; charset=utf-8",
  csv: "text/csv; charset=utf-8",
  json: "application/json",
};

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ id: string; filename: string }> }
) {
  try {
    const { id, filename } = await context.params;
    const inline = req.nextUrl.searchParams.get("inline") === "1";
    const resp = await callVirtualComputer(
      `/api/v1/artifacts/download/${encodeURIComponent(id)}/${encodeURIComponent(filename)}`,
      { method: "GET" }
    );
    if (!resp.ok) {
      return NextResponse.json({ detail: "Artifact not found" }, { status: resp.status });
    }
    const ext = filename.split(".").pop()?.toLowerCase() || "";
    const ct = MIME_MAP[ext] || resp.headers.get("content-type") || "application/octet-stream";
    const buf = await resp.arrayBuffer();
    return new NextResponse(buf, {
      status: 200,
      headers: {
        "Content-Type": ct,
        "Content-Disposition": `${inline ? "inline" : "attachment"}; filename="${filename}"`,
      },
    });
  } catch (err) {
    return NextResponse.json(
      { detail: err instanceof Error ? err.message : "Artifact service unavailable" },
      { status: 503 }
    );
  }
}
