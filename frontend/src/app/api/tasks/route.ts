import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { callVirtualComputer, getWorkerUrl } from "@/lib/server/worker";

export const maxDuration = 60;

export async function POST(req: NextRequest) {
  const { userId } = await auth();
  const userKey = userId || "guest";

  const ct = (req.headers.get("content-type") || "").toLowerCase();
  let prompt = "";
  let mode = "Plan first";
  let projectKey = "default";

  if (ct.includes("multipart/form-data")) {
    const form = await req.formData();
    const raw = form.get("task");
    if (typeof raw === "string") {
      const parsed = JSON.parse(raw);
      prompt = String(parsed.prompt || "").trim();
      mode = String(parsed.mode || "Plan first");
      projectKey = String(parsed.id || "default");
    }
  } else {
    const body = await req.json().catch(() => ({}));
    prompt = String(body.prompt || "").trim();
    mode = String(body.mode || "Plan first");
    projectKey = String(body.id || "default");
  }

  if (!getWorkerUrl()) {
    return new Response(
      `data: ${JSON.stringify({ type: "status", status: "Failed" })}\n\ndata: ${JSON.stringify({ type: "message", text: "Computer execution service (NEURO_WORKER_URL) is disconnected." })}\n\n`,
      { headers: { "Content-Type": "text/event-stream" } }
    );
  }

  const agentMode = mode === "Build" ? "build" : mode === "Research" ? "research" : "agent";
  const upstream = await callVirtualComputer("/api/v1/agent/execute-stream", {
    method: "POST",
    body: JSON.stringify({
      prompt,
      user_key: userKey,
      project_key: projectKey,
      mode: agentMode,
    }),
  });

  if (!upstream.ok || !upstream.body) {
    const errText = await upstream.text().catch(() => "Worker error");
    return new Response(
      `data: ${JSON.stringify({ type: "status", status: "Failed" })}\n\ndata: ${JSON.stringify({ type: "message", text: `Computer worker error (${upstream.status}): ${errText}` })}\n\n`,
      { headers: { "Content-Type": "text/event-stream" } }
    );
  }

  return new Response(upstream.body, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
    },
  });
}
