import { NextRequest } from "next/server";
import { isAIConfigured, runAICompletion } from "@/lib/server/ai";

export const maxDuration = 60;

export async function POST(req: NextRequest) {
  const ct = (req.headers.get("content-type") || "").toLowerCase();
  let prompt = "";
  let mode = "Plan first";
  let level = "Balanced";
  let existingFiles: Record<string, string> = {};

  if (ct.includes("multipart/form-data")) {
    const form = await req.formData();
    const raw = form.get("task");
    if (typeof raw === "string") {
      const parsed = JSON.parse(raw);
      prompt = String(parsed.prompt || "").trim();
      mode = String(parsed.mode || "Plan first");
      level = String(parsed.level || "Balanced");
      existingFiles = parsed.files || {};
    }
  } else {
    const body = await req.json().catch(() => ({}));
    prompt = String(body.prompt || "").trim();
    mode = String(body.mode || "Plan first");
    level = String(body.level || "Balanced");
  }

  const encoder = new TextEncoder();
  const sse = (obj: Record<string, unknown>) => encoder.encode(`data: ${JSON.stringify(obj)}\n\n`);

  const stream = new ReadableStream({
    async start(controller) {
      try {
        controller.enqueue(sse({ type: "status", status: "Planning" }));
        if (!isAIConfigured()) {
          controller.enqueue(sse({ type: "status", status: "Failed" }));
          controller.enqueue(sse({ type: "message", text: "AI provider key is not configured on Vercel." }));
          controller.close();
          return;
        }
        if (!prompt) {
          controller.enqueue(sse({ type: "status", status: "Failed" }));
          controller.enqueue(sse({ type: "message", text: "Task prompt is empty." }));
          controller.close();
          return;
        }

        const routedMode = level === "Fast" ? "fast" : mode === "Build" ? "build" : "agent";
        controller.enqueue(sse({ type: "status", status: "Running" }));

        if (mode === "Build") {
          const res = await runAICompletion(
            [
              {
                role: "user",
                content:
                  "Generate a complete, clean, responsive single-file HTML+CSS+JS application. " +
                  "Return ONLY raw HTML starting with <!doctype html> (no markdown fences).\n\n" +
                  `Existing index.html chars: ${String(existingFiles["index.html"] || "").length}\n` +
                  `Request: ${prompt}`,
              },
            ],
            "build",
            4096
          );
          let html = res.content.trim();
          if (html.startsWith("```")) {
            html = html.split("\n").slice(1).join("\n");
            if (html.endsWith("```")) html = html.slice(0, -3).trim();
          }
          controller.enqueue(sse({ type: "file", name: "index.html", content: html }));
          controller.enqueue(
            sse({
              type: "message",
              text: `Generated index.html (${html.length} characters). Open the Preview or Code tab to inspect it.`,
            })
          );
        } else {
          const res = await runAICompletion([{ role: "user", content: prompt }], routedMode, 2048);
          controller.enqueue(sse({ type: "message", text: res.content }));
          if (mode === "Research") {
            controller.enqueue(sse({ type: "file", name: "report.md", content: res.content }));
          }
        }
        controller.enqueue(sse({ type: "status", status: "Completed" }));
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Task execution failed";
        controller.enqueue(sse({ type: "status", status: "Failed" }));
        controller.enqueue(sse({ type: "message", text: `Execution error: ${msg}` }));
      } finally {
        controller.close();
      }
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache, no-transform",
      Connection: "keep-alive",
    },
  });
}
