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
          return;
        }
        if (!prompt) {
          controller.enqueue(sse({ type: "status", status: "Failed" }));
          controller.enqueue(sse({ type: "message", text: "Task prompt is empty." }));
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
                  "You are NEURO Full-Stack Application Builder. Generate a complete, working full-stack application.\n" +
                  "Return ONLY valid JSON with this exact schema (no markdown fences):\n" +
                  '{"files":[{"name":"index.html","content":"..."},{"name":"server.py","content":"..."},{"name":"schema.sql","content":"..."},{"name":"requirements.txt","content":"..."},{"name":"README.md","content":"..."}],"summary":"..."}\n' +
                  "index.html must be a complete, self-contained responsive frontend with interactive UI. " +
                  "server.py must be a complete FastAPI backend matching the app. schema.sql must define the PostgreSQL/SQLite tables.\n\n" +
                  `Existing files: ${Object.keys(existingFiles).join(", ")}\n` +
                  `Request: ${prompt}`,
              },
            ],
            "build",
            4096
          );

          let raw = res.content.trim();
          if (raw.startsWith("```")) {
            raw = raw.split("\n").slice(1).join("\n");
            if (raw.endsWith("```")) raw = raw.slice(0, -3).trim();
          }

          let emitted = 0;
          try {
            const spec = JSON.parse(raw) as { files?: { name: string; content: string }[]; summary?: string };
            if (Array.isArray(spec.files) && spec.files.length > 0) {
              for (const f of spec.files) {
                if (f.name && typeof f.content === "string") {
                  controller.enqueue(sse({ type: "file", name: f.name, content: f.content }));
                  emitted++;
                }
              }
              controller.enqueue(
                sse({
                  type: "message",
                  text: (spec.summary || `Generated ${emitted} full-stack files.`) + " Inspect them in Code, Files, or Preview.",
                })
              );
            }
          } catch {
            // Fallback if model returned raw HTML
            controller.enqueue(sse({ type: "file", name: "index.html", content: raw }));
            controller.enqueue(sse({ type: "message", text: `Generated index.html (${raw.length} characters).` }));
          }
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
        try { controller.close(); } catch {}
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
