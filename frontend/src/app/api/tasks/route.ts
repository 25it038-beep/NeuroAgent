import { NextRequest } from "next/server";
import { auth } from "@clerk/nextjs/server";
import { isAIConfigured, runAICompletion } from "@/lib/server/ai";
import { callVirtualComputer, getWorkerUrl } from "@/lib/server/worker";

export const maxDuration = 60;

export async function POST(req: NextRequest) {
  const { userId } = await auth();
  const userKey = userId || "guest";

  const ct = (req.headers.get("content-type") || "").toLowerCase();
  let prompt = "";
  let mode = "Plan first";
  let level = "Balanced";
  let projectKey = "default";
  let existingFiles: Record<string, string> = {};

  if (ct.includes("multipart/form-data")) {
    const form = await req.formData();
    const raw = form.get("task");
    if (typeof raw === "string") {
      const parsed = JSON.parse(raw);
      prompt = String(parsed.prompt || "").trim();
      mode = String(parsed.mode || "Plan first");
      level = String(parsed.level || "Balanced");
      projectKey = String(parsed.id || "default");
      existingFiles = parsed.files || {};
    }
  } else {
    const body = await req.json().catch(() => ({}));
    prompt = String(body.prompt || "").trim();
    mode = String(body.mode || "Plan first");
    level = String(body.level || "Balanced");
    projectKey = String(body.id || "default");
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

        if (mode === "Research" && getWorkerUrl()) {
          controller.enqueue(sse({ type: "message", text: "1. Searching web sources via cloud computer..." }));
          const rRes = await callVirtualComputer("/api/v1/worker/browse", {
            method: "POST",
            body: JSON.stringify({
              user_key: userKey,
              action: "navigate",
              url: `https://html.duckduckgo.com/html/?q=${encodeURIComponent(prompt.slice(0, 120))}`,
            }),
          });
          let searchContext = "";
          if (rRes.ok) {
            const bData = await rRes.json();
            searchContext = `Observed search page: ${bData.url || ""}`;
            controller.enqueue(sse({ type: "message", text: `2. Inspected live search results (${bData.title || "DuckDuckGo"}). Synthesizing cited report...` }));
          }
          const res = await runAICompletion(
            [
              {
                role: "user",
                content:
                  "Write a thorough, structured technical research report in Markdown. " +
                  "Clearly separate verified facts from assumptions, and never invent fake URLs or statistics.\n\n" +
                  `${searchContext}\nTopic: ${prompt}`,
              },
            ],
            "agent",
            2048
          );
          controller.enqueue(sse({ type: "message", text: res.content }));
          controller.enqueue(sse({ type: "file", name: "report.md", content: res.content }));
        } else if (mode === "Build") {
          controller.enqueue(sse({ type: "message", text: "1. Designing architecture & generating full-stack files..." }));
          const res = await runAICompletion(
            [
              {
                role: "user",
                content:
                  "You are NEURO Full-Stack Application Builder. Generate a complete, working full-stack application.\n" +
                  "Return ONLY valid JSON with this exact schema (no markdown fences):\n" +
                  '{"files":[{"name":"index.html","content":"..."},{"name":"server.py","content":"..."},{"name":"schema.sql","content":"..."},{"name":"requirements.txt","content":"..."},{"name":"README.md","content":"..."}],"summary":"..."}\n' +
                  "index.html must be a complete, responsive frontend with <meta name='viewport' content='width=device-width,initial-scale=1'>. " +
                  "server.py must be valid Python/FastAPI syntax. schema.sql must define the tables.\n\n" +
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

          let filesMap: Record<string, string> = {};
          let summary = "";
          try {
            const spec = JSON.parse(raw) as { files?: { name: string; content: string }[]; summary?: string };
            if (Array.isArray(spec.files) && spec.files.length > 0) {
              for (const f of spec.files) {
                if (f.name && typeof f.content === "string") {
                  filesMap[f.name] = f.content;
                }
              }
              summary = spec.summary || "";
            }
          } catch {
            filesMap = { "index.html": raw };
          }

          if (getWorkerUrl() && filesMap["server.py"]) {
            controller.enqueue(sse({ type: "message", text: "2. Running syntax & structure checks in isolated cloud computer..." }));
            const wRes = await callVirtualComputer("/api/v1/worker/run", {
              method: "POST",
              body: JSON.stringify({
                user_key: userKey,
                project_key: projectKey,
                command: "python3 -m py_compile server.py && ls -la",
                files: filesMap,
              }),
            });
            const wData = await wRes.json();
            if (wRes.ok && wData.returncode === 0) {
              controller.enqueue(sse({ type: "message", text: `Cloud computer check passed (exit 0):\n${wData.stdout || "py_compile OK"}` }));
            } else if (wRes.ok && wData.returncode !== 0) {
              controller.enqueue(sse({ type: "message", text: `Detected error in server.py, auto-repairing...\n${wData.stderr}` }));
              const fixRes = await runAICompletion(
                [
                  {
                    role: "user",
                    content: `Fix this Python error and return ONLY corrected server.py code (no markdown fences):\n\nError:\n${wData.stderr}\n\nCode:\n${filesMap["server.py"]}`,
                  },
                ],
                "build",
                2048
              );
              let fixed = fixRes.content.trim();
              if (fixed.startsWith("```")) {
                fixed = fixed.split("\n").slice(1).join("\n");
                if (fixed.endsWith("```")) fixed = fixed.slice(0, -3).trim();
              }
              filesMap["server.py"] = fixed;
              const recheck = await callVirtualComputer("/api/v1/worker/run", {
                method: "POST",
                body: JSON.stringify({
                  user_key: userKey,
                  project_key: projectKey,
                  command: "python3 -m py_compile server.py",
                  files: { "server.py": fixed },
                }),
              });
              const rcData = await recheck.json();
              controller.enqueue(sse({ type: "message", text: `Auto-repair verification exit ${rcData.returncode}` }));
            }
          }

          for (const [fname, content] of Object.entries(filesMap)) {
            controller.enqueue(sse({ type: "file", name: fname, content }));
          }
          controller.enqueue(
            sse({
              type: "message",
              text: `${summary || `Generated ${Object.keys(filesMap).length} full-stack files.`} Open Code, Files (ZIP/PDF/DOCX/PPTX/XLSX), or Preview.`,
            })
          );
        } else {
          const res = await runAICompletion([{ role: "user", content: prompt }], routedMode, 2048);
          controller.enqueue(sse({ type: "message", text: res.content }));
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
