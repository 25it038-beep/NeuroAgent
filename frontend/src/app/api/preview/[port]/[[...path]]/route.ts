import { NextRequest } from "next/server";
import { callVirtualComputer, getWorkerUrl } from "@/lib/server/worker";

async function proxyPreview(
  req: NextRequest,
  context: { params: Promise<{ port: string; path?: string[] }> }
) {
  if (!getWorkerUrl()) {
    return new Response("Worker URL not configured", { status: 503 });
  }
  const { port, path } = await context.params;
  const sub = path?.length ? "/" + path.join("/") : "/";
  const qs = req.nextUrl.search || "";
  const upstreamPath = `/api/v1/preview/${encodeURIComponent(port)}${sub}${qs}`;

  const body =
    req.method === "GET" || req.method === "HEAD"
      ? undefined
      : await req.arrayBuffer();

  const upstream = await callVirtualComputer(upstreamPath, {
    method: req.method,
    body: body ? Buffer.from(body) : undefined,
    headers: {
      "Content-Type": req.headers.get("content-type") || "application/octet-stream",
    },
  });

  const respHeaders = new Headers();
  const ct = upstream.headers.get("content-type");
  if (ct) respHeaders.set("Content-Type", ct);

  return new Response(upstream.body, {
    status: upstream.status,
    headers: respHeaders,
  });
}

export const GET = proxyPreview;
export const POST = proxyPreview;
export const PUT = proxyPreview;
export const DELETE = proxyPreview;
export const PATCH = proxyPreview;
