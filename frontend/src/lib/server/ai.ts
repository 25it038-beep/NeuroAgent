export interface AIResult {
  content: string;
  model: string;
  tokens: number;
}

export function isAIConfigured(): boolean {
  return Boolean(
    (process.env.MACHINE_VAI_API_KEY && process.env.MACHINE_VAI_BASE_URL) ||
      process.env.NVIDIA_API_KEY
  );
}

export function selectAutoModel(mode: string, prompt: string): string {
  if (process.env.MACHINE_VAI_API_KEY && process.env.MACHINE_VAI_MODEL) {
    return process.env.MACHINE_VAI_MODEL;
  }
  const m = (mode || "").toLowerCase();
  const p = (prompt || "").toLowerCase();
  if (m === "build" || m === "fullstack" || /\b(app|website|api|code|react|next)\b/.test(p)) {
    return "qwen/qwen4-35b-a3b";
  }
  if (m === "fast" || m === "chat") {
    return "nvidia/nemotron-3.5-lightning-30b-a3b";
  }
  return "qwen/qwen4-35b-a3b";
}

export async function runAICompletion(
  messages: { role: string; content: string }[],
  mode = "agent",
  maxTokens = 2048
): Promise<AIResult> {
  const useMachineVai = Boolean(process.env.MACHINE_VAI_API_KEY && process.env.MACHINE_VAI_BASE_URL);
  const apiKey = (useMachineVai ? process.env.MACHINE_VAI_API_KEY : process.env.NVIDIA_API_KEY) || "";
  const baseUrl = (
    (useMachineVai ? process.env.MACHINE_VAI_BASE_URL : process.env.NVIDIA_BASE_URL) ||
    "https://integrate.api.nvidia.com/v1"
  ).replace(/\/$/, "");

  if (!apiKey) {
    throw new Error("AI provider key is not configured on the Vercel backend.");
  }

  const promptText = messages[messages.length - 1]?.content || "";
  const model = selectAutoModel(mode, promptText);

  const res = await fetch(`${baseUrl}/chat/completions`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      model,
      messages,
      temperature: 0.2,
      max_tokens: maxTokens,
      stream: false,
    }),
  });

  if (!res.ok) {
    const errText = await res.text();
    throw new Error(`AI upstream error (${res.status}): ${errText.slice(0, 200)}`);
  }

  const data = await res.json();
  const content = data?.choices?.[0]?.message?.content || "";
  const tokens = Number(data?.usage?.total_tokens || 0);
  return { content, model, tokens };
}
