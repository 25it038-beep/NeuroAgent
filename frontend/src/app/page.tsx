"use client";

import React, { useCallback, useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { motion } from "framer-motion";
import {
  Activity,
  Bot,
  Check,
  Clock,
  Code2,
  Copy,
  Cpu,
  Database,
  Download,
  ExternalLink,
  FileCode,
  FolderGit2,
  Globe,
  HardDrive,
  History,
  Home,
  LayoutDashboard,
  LogOut,
  Monitor,
  PanelLeftClose,
  PanelLeftOpen,
  Pause,
  Play,
  Plus,
  Plug,
  RefreshCw,
  Search,
  Send,
  Settings,
  Shield,
  Sparkles,
  Square,
  Terminal,
  Trash2,
  Upload,
} from "lucide-react";
import { AuthGate } from "@/components/AuthGate";
import {
  apiFetch,
  apiUrl,
  clearStoredTokens,
  getStoredTokens,
  ProjectItem,
  TaskItem,
  TaskStep,
  UserProfile,
} from "@/lib/api";

const MonacoEditor = dynamic(() => import("@monaco-editor/react"), { ssr: false });

type NavTab =
  | "new_task"
  | "dashboard"
  | "workspace"
  | "projects"
  | "browser"
  | "studio"
  | "files"
  | "research"
  | "automations"
  | "history"
  | "integrations"
  | "settings";

interface ModelOption {
  id: string;
  name: string;
  context_window: number;
  supports_tools: boolean;
}

interface UsageStats {
  tokens_used_today: number;
  token_quota_daily: number;
  total_cost_usd: number;
  projects_count: number;
  tasks_total: number;
  tasks_completed: number;
  tasks_failed: number;
  tasks_active: number;
  artifacts_count: number;
  storage_bytes: number;
  recent_files: { id: string; project_id: string; filename: string; rel_path: string; size_bytes: number; created_at: string }[];
}

interface FileEntry {
  rel_path: string;
  size_bytes: number;
}

interface ExportEntry {
  id: string;
  project_id: string;
  format: string;
  filename: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
}

interface MemoryEntry {
  id: string;
  project_id: string | null;
  memory_type: string;
  key: string;
  content: string;
  updated_at: string;
}

interface IntegrationItem {
  id: string;
  name: string;
  connected: boolean;
  configured?: boolean;
  scope: string;
}

interface AutomationItem {
  id: string;
  name: string;
  prompt: string;
  schedule_cron: string;
  enabled: number;
  last_run_at: string | null;
  last_status: string;
}

interface BrowserState {
  session_id: string;
  url: string;
  title: string;
  screenshot_b64: string;
}

const NAV_ITEMS: { id: NavTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { id: "new_task", label: "New Task", icon: Sparkles },
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "workspace", label: "AI Workspace", icon: Bot },
  { id: "projects", label: "Projects", icon: FolderGit2 },
  { id: "browser", label: "Browser", icon: Monitor },
  { id: "studio", label: "Code Studio", icon: Code2 },
  { id: "files", label: "Files & Exports", icon: HardDrive },
  { id: "research", label: "Research", icon: Search },
  { id: "automations", label: "Automations", icon: Clock },
  { id: "history", label: "Task History", icon: History },
  { id: "integrations", label: "Integrations", icon: Plug },
  { id: "settings", label: "Settings", icon: Settings },
];

const EXPORT_FORMATS = ["zip", "pdf", "docx", "pptx", "xlsx", "csv", "json", "md", "html"];

export default function NeuroApp() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [tab, setTab] = useState<NavTab>("dashboard");
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [notice, setNotice] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  const [models, setModels] = useState<ModelOption[]>([]);
  const [selectedModel, setSelectedModel] = useState("qwen/qwen4-35b-a3b");
  const [nvidiaConfigured, setNvidiaConfigured] = useState(false);
  const [backendHealth, setBackendHealth] = useState<{ postgres_healthy?: boolean; redis_healthy?: boolean }>({});
  const [usage, setUsage] = useState<UsageStats | null>(null);

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [activeProjectId, setActiveProjectId] = useState<string>("");
  const [tasks, setTasks] = useState<TaskItem[]>([]);
  const [activeTask, setActiveTask] = useState<TaskItem | null>(null);

  const [promptInput, setPromptInput] = useState("");
  const [launchMode, setLaunchMode] = useState<"agent" | "build" | "fullstack">("agent");
  const [launching, setLaunching] = useState(false);

  const [newProjName, setNewProjName] = useState("");
  const [newProjType, setNewProjType] = useState<"agent" | "app" | "fullstack">("app");
  const [newProjFramework, setNewProjFramework] = useState("nextjs");

  const [files, setFiles] = useState<FileEntry[]>([]);
  const [selectedFile, setSelectedFile] = useState("");
  const [fileContent, setFileContent] = useState("");
  const [previewKey, setPreviewKey] = useState(1);

  // Docker Sandbox Terminal
  const [termCmd, setTermCmd] = useState("python3 --version");
  const [termOutput, setTermOutput] = useState("");
  const [termRunning, setTermRunning] = useState(false);

  // Browser Computer-Use
  const [browserUrl, setBrowserUrl] = useState("https://example.com");
  const [browserState, setBrowserState] = useState<BrowserState | null>(null);
  const [browserBusy, setBrowserBusy] = useState(false);
  const [browserTypeText, setBrowserTypeText] = useState("");

  // Research
  const [researchQuery, setResearchQuery] = useState("");
  const [researchResult, setResearchResult] = useState<{ summary: string; sources: { title: string; url: string; snippet: string }[] } | null>(null);
  const [researchBusy, setResearchBusy] = useState(false);

  // Automations & Integrations
  const [automations, setAutomations] = useState<AutomationItem[]>([]);
  const [autoName, setAutoName] = useState("");
  const [autoPrompt, setAutoPrompt] = useState("");
  const [autoCron, setAutoCron] = useState("manual");
  const [integrations, setIntegrations] = useState<IntegrationItem[]>([]);

  // Exports & Memories & 2FA
  const [exportsList, setExportsList] = useState<ExportEntry[]>([]);
  const [memories, setMemories] = useState<MemoryEntry[]>([]);
  const [memKey, setMemKey] = useState("");
  const [memContent, setMemContent] = useState("");
  const [totpSetup, setTotpSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [totpVerifyCode, setTotpVerifyCode] = useState("");

  const showMsg = (type: "ok" | "err", text: string) => {
    setNotice({ type, text });
    setTimeout(() => setNotice(null), 5000);
  };

  const loadBootstrap = useCallback(async () => {
    try {
      const me = await apiFetch<UserProfile>("/api/auth/me");
      setUser(me);
      const [healthRes, modRes, projRes, taskRes, memRes, usageRes, intRes, autoRes] = await Promise.all([
        apiFetch<{ postgres_healthy?: boolean; redis_healthy?: boolean }>("/api/v1/health"),
        apiFetch<{ nvidia_configured: boolean; default_model: string; models: ModelOption[] }>("/api/v1/ai/models"),
        apiFetch<ProjectItem[]>("/api/projects"),
        apiFetch<TaskItem[]>("/api/tasks"),
        apiFetch<MemoryEntry[]>("/api/memories"),
        apiFetch<UsageStats>("/api/v1/usage"),
        apiFetch<IntegrationItem[]>("/api/v1/integrations"),
        apiFetch<AutomationItem[]>("/api/v1/automations"),
      ]);
      setBackendHealth(healthRes);
      setModels(modRes.models);
      setSelectedModel(modRes.default_model);
      setNvidiaConfigured(modRes.nvidia_configured);
      setProjects(projRes);
      setTasks(taskRes);
      setMemories(memRes);
      setUsage(usageRes);
      setIntegrations(intRes);
      setAutomations(autoRes);
      if (projRes.length > 0 && !activeProjectId) {
        setActiveProjectId(projRes[0].id);
      }
    } catch {
      setUser(null);
    } finally {
      setAuthChecked(true);
    }
  }, [activeProjectId]);

  useEffect(() => {
    loadBootstrap();
  }, [loadBootstrap]);

  const loadProjectDetails = useCallback(async (pid: string) => {
    if (!pid) return;
    try {
      const [fList, expList] = await Promise.all([
        apiFetch<FileEntry[]>(`/api/projects/${pid}/files`),
        apiFetch<ExportEntry[]>(`/api/exports/${pid}`),
      ]);
      setFiles(fList);
      setExportsList(expList);
      if (fList.length > 0 && !fList.some((f) => f.rel_path === selectedFile)) {
        const first = fList[0].rel_path;
        setSelectedFile(first);
        const fc = await apiFetch<{ content: string }>(`/api/projects/${pid}/file?path=${encodeURIComponent(first)}`);
        setFileContent(fc.content);
      }
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Failed to load project");
    }
  }, [selectedFile]);

  useEffect(() => {
    if (user && activeProjectId) {
      loadProjectDetails(activeProjectId);
    }
  }, [user, activeProjectId, loadProjectDetails]);

  async function handleSelectFile(relPath: string) {
    if (!activeProjectId) return;
    setSelectedFile(relPath);
    try {
      const fc = await apiFetch<{ content: string }>(
        `/api/projects/${activeProjectId}/file?path=${encodeURIComponent(relPath)}`
      );
      setFileContent(fc.content);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Failed to read file");
    }
  }

  async function handleSaveFile() {
    if (!activeProjectId || !selectedFile) return;
    try {
      await apiFetch(`/api/projects/${activeProjectId}/file`, {
        method: "PUT",
        body: JSON.stringify({ rel_path: selectedFile, content: fileContent }),
      });
      setPreviewKey((k) => k + 1);
      showMsg("ok", `Saved ${selectedFile}`);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Failed to save file");
    }
  }

  async function handleRunSandboxCommand(e: React.FormEvent) {
    e.preventDefault();
    if (!activeProjectId || !termCmd.trim()) return;
    setTermRunning(true);
    try {
      const res = await apiFetch<{ engine: string; returncode: number; stdout: string; stderr: string }>(
        "/api/v1/code/execute",
        {
          method: "POST",
          body: JSON.stringify({ project_id: activeProjectId, command: termCmd.trim() }),
        }
      );
      setTermOutput(
        `[${res.engine} | exit ${res.returncode}]\n${res.stdout}${res.stderr ? `\nSTDERR:\n${res.stderr}` : ""}`
      );
    } catch (err) {
      setTermOutput(`Error: ${err instanceof Error ? err.message : "Execution failed"}`);
    } finally {
      setTermRunning(false);
    }
  }

  async function handleCreateProject(e: React.FormEvent) {
    e.preventDefault();
    try {
      const p = await apiFetch<ProjectItem>("/api/projects", {
        method: "POST",
        body: JSON.stringify({
          name: newProjName,
          project_type: newProjType,
          framework: newProjFramework,
        }),
      });
      setProjects((prev) => [p, ...prev]);
      setActiveProjectId(p.id);
      setNewProjName("");
      showMsg("ok", `Created project "${p.name}"`);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Failed to create project");
    }
  }

  async function handleRunTask(e: React.FormEvent) {
    e.preventDefault();
    if (!promptInput.trim()) return;
    setLaunching(true);
    try {
      let pid = activeProjectId;
      if (!pid) {
        const autoProj = await apiFetch<ProjectItem>("/api/projects", {
          method: "POST",
          body: JSON.stringify({
            name: `NEURO-${new Date().toISOString().slice(11, 19).replace(/:/g, "")}`,
            description: promptInput.slice(0, 120),
            project_type: launchMode === "agent" ? "agent" : launchMode === "build" ? "app" : "fullstack",
            framework: launchMode === "agent" ? "markdown" : "nextjs",
          }),
        });
        setProjects((prev) => [autoProj, ...prev]);
        setActiveProjectId(autoProj.id);
        pid = autoProj.id;
      }

      const task = await apiFetch<TaskItem>("/api/tasks", {
        method: "POST",
        body: JSON.stringify({
          project_id: pid,
          mode: launchMode,
          prompt: promptInput.trim(),
          model: selectedModel,
        }),
      });
      setActiveTask(task);
      setTasks((prev) => [task, ...prev]);
      setPromptInput("");
      setTab(launchMode === "agent" ? "workspace" : "studio");
      pollTaskUntilDone(task.id, pid);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Failed to start task");
    } finally {
      setLaunching(false);
    }
  }

  function pollTaskUntilDone(taskId: string, pid: string) {
    const timer = setInterval(async () => {
      try {
        const t = await apiFetch<TaskItem>(`/api/tasks/${taskId}`);
        setActiveTask(t);
        setTasks((prev) => prev.map((x) => (x.id === t.id ? t : x)));
        if (["completed", "failed", "cancelled", "awaiting_approval", "paused"].includes(t.status)) {
          clearInterval(timer);
          loadProjectDetails(pid);
          setPreviewKey((k) => k + 1);
          loadBootstrap();
        }
      } catch {
        clearInterval(timer);
      }
    }, 1200);
  }

  async function handleStartOrNavigateBrowser(e: React.FormEvent) {
    e.preventDefault();
    setBrowserBusy(true);
    try {
      if (!browserState) {
        const s = await apiFetch<BrowserState>("/api/v1/browser/sessions", {
          method: "POST",
          body: JSON.stringify({ initial_url: browserUrl }),
        });
        setBrowserState(s);
      } else {
        const s = await apiFetch<BrowserState>("/api/v1/browser/actions", {
          method: "POST",
          body: JSON.stringify({ session_id: browserState.session_id, action: "navigate", url: browserUrl }),
        });
        setBrowserState(s);
      }
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Browser action failed");
    } finally {
      setBrowserBusy(false);
    }
  }

  async function handleBrowserClick(e: React.MouseEvent<HTMLImageElement>) {
    if (!browserState) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = Math.round(((e.clientX - rect.left) / rect.width) * 1280);
    const y = Math.round(((e.clientY - rect.top) / rect.height) * 760);
    setBrowserBusy(true);
    try {
      const s = await apiFetch<BrowserState>("/api/v1/browser/actions", {
        method: "POST",
        body: JSON.stringify({ session_id: browserState.session_id, action: "click", x, y }),
      });
      setBrowserState(s);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Click failed");
    } finally {
      setBrowserBusy(false);
    }
  }

  async function handleRunResearch(e: React.FormEvent) {
    e.preventDefault();
    if (!researchQuery.trim()) return;
    setResearchBusy(true);
    try {
      const res = await apiFetch<{ summary: string; sources: { title: string; url: string; snippet: string }[] }>(
        "/api/v1/research",
        {
          method: "POST",
          body: JSON.stringify({ query: researchQuery.trim(), project_id: activeProjectId || undefined, model: selectedModel }),
        }
      );
      setResearchResult(res);
      if (activeProjectId) loadProjectDetails(activeProjectId);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Research failed");
    } finally {
      setResearchBusy(false);
    }
  }

  async function handleGenerateExport(fmt: string) {
    if (!activeProjectId) return;
    try {
      const exp = await apiFetch<ExportEntry>(`/api/exports/${activeProjectId}`, {
        method: "POST",
        body: JSON.stringify({ format: fmt }),
      });
      setExportsList((prev) => [exp, ...prev]);
      showMsg("ok", `Generated ${exp.filename} (${exp.size_bytes} bytes)`);
    } catch (err) {
      showMsg("err", err instanceof Error ? err.message : "Export failed");
    }
  }

  async function handleDownloadExport(exp: ExportEntry) {
    const { access } = getStoredTokens();
    const res = await fetch(apiUrl(`/api/exports/download/${exp.id}`), {
      headers: access ? { Authorization: `Bearer ${access}` } : {},
      credentials: "include",
    });
    if (!res.ok) {
      showMsg("err", "Download failed");
      return;
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = exp.filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleLogout() {
    try {
      await apiFetch("/api/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    clearStoredTokens();
    setUser(null);
  }

  if (!authChecked) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-zinc-400">
        Initializing NEURO Platform...
      </div>
    );
  }

  if (!user) {
    return <AuthGate onAuthenticated={loadBootstrap} />;
  }

  return (
    <div className="min-h-screen flex flex-col md:flex-row bg-[#07080c] text-zinc-100">
      {/* Collapsible Left Sidebar */}
      <aside
        className={`${
          sidebarOpen ? "md:w-64" : "md:w-16"
        } w-full border-b md:border-b-0 md:border-r border-white/10 bg-[#0b0d14]/95 p-3 flex flex-col justify-between transition-all duration-200`}
      >
        <div>
          <div className="flex items-center justify-between px-1.5 py-2 mb-4">
            <div className="flex items-center gap-2.5 overflow-hidden">
              <div className="h-8 w-8 rounded-xl bg-gradient-to-br from-violet-500 to-cyan-400 flex items-center justify-center shrink-0">
                <Cpu className="h-4 w-4 text-white" />
              </div>
              {sidebarOpen && (
                <div className="truncate">
                  <div className="font-semibold text-sm tracking-tight text-white">NEURO</div>
                  <div className="text-[10px] text-zinc-400">HS AI Solutions</div>
                </div>
              )}
            </div>
            <button
              onClick={() => setSidebarOpen((v) => !v)}
              className="hidden md:inline-flex p-1.5 rounded-lg text-zinc-400 hover:text-white hover:bg-white/5"
              title="Toggle sidebar"
            >
              {sidebarOpen ? <PanelLeftClose className="h-4 w-4" /> : <PanelLeftOpen className="h-4 w-4" />}
            </button>
          </div>

          <nav className="flex md:flex-col gap-1 overflow-x-auto pb-2 md:pb-0">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setTab(item.id)}
                  title={item.label}
                  className={`flex items-center gap-2.5 px-2.5 py-2 rounded-xl text-xs whitespace-nowrap transition ${
                    active
                      ? "bg-violet-600/20 text-violet-200 border border-violet-500/30"
                      : "text-zinc-400 hover:text-white hover:bg-white/5 border border-transparent"
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  {sidebarOpen && <span>{item.label}</span>}
                </button>
              );
            })}
          </nav>
        </div>

        <div className="hidden md:block pt-3 border-t border-white/10 space-y-2">
          {sidebarOpen && (
            <div className="px-2">
              <div className="text-xs font-medium text-white truncate">{user.name}</div>
              <div className="text-[10px] text-zinc-400 truncate">{user.email}</div>
              <div className="mt-1.5 text-[10px] text-zinc-400">
                {(usage?.tokens_used_today ?? user.tokens_used_today).toLocaleString()} /{" "}
                {(usage?.token_quota_daily ?? user.token_quota_daily).toLocaleString()} tokens
              </div>
            </div>
          )}
          <button
            onClick={handleLogout}
            className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl text-xs text-zinc-400 hover:text-red-300 hover:bg-red-500/10 transition"
          >
            <LogOut className="h-3.5 w-3.5 shrink-0" />
            {sidebarOpen && <span>Sign Out</span>}
          </button>
        </div>
      </aside>

      {/* Main Shell */}
      <main className="flex-1 flex flex-col min-w-0">
        {/* Top Bar */}
        <header className="border-b border-white/10 px-5 py-2.5 flex flex-wrap items-center justify-between gap-3 bg-[#090b11]/90 backdrop-blur">
          <div className="flex items-center gap-2.5">
            <span className="text-[11px] uppercase tracking-widest text-zinc-500">Project</span>
            <select
              value={activeProjectId}
              onChange={(e) => setActiveProjectId(e.target.value)}
              className="rounded-lg bg-white/5 border border-white/10 px-2.5 py-1 text-xs text-white focus:outline-none"
            >
              {projects.length === 0 && <option value="">No projects yet</option>}
              {projects.map((p) => (
                <option key={p.id} value={p.id} className="bg-[#0e1017]">
                  {p.name} ({p.project_type})
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[11px]">
            <span className="px-2.5 py-1 rounded-full bg-white/5 border border-white/10 text-zinc-300">
              NEURO Autonomous Routing
            </span>
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border ${
                nvidiaConfigured
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : "border-amber-500/30 bg-amber-500/10 text-amber-300"
              }`}
            >
              <Activity className="h-3 w-3" />
              {nvidiaConfigured ? "NEURO Engine Online" : "AI Engine Unconfigured"}
            </span>
            {backendHealth.postgres_healthy && backendHealth.redis_healthy && (
              <span className="px-2.5 py-1 rounded-full border border-cyan-500/20 bg-cyan-500/10 text-cyan-300">
                System Healthy
              </span>
            )}
          </div>
        </header>

        {notice && (
          <div
            className={`mx-5 mt-3 rounded-xl border px-4 py-2 text-xs ${
              notice.type === "ok"
                ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                : "border-red-500/30 bg-red-500/10 text-red-200"
            }`}
          >
            {notice.text}
          </div>
        )}

        <div className="p-5 flex-1 overflow-y-auto space-y-5">
          {/* NEW TASK / DASHBOARD */}
          {(tab === "new_task" || tab === "dashboard") && (
            <motion.div
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.2 }}
              className="max-w-5xl mx-auto space-y-6"
            >
              <div>
                <div className="text-[11px] uppercase tracking-widest text-violet-400 mb-1">
                  Imagine it. NEURO builds it.
                </div>
                <h1 className="text-2xl md:text-3xl font-semibold tracking-tight text-white">
                  What do you want to accomplish?
                </h1>
              </div>

              <form
                onSubmit={handleRunTask}
                className="rounded-2xl border border-white/10 bg-[#0e1017] p-4 space-y-3 shadow-xl"
              >
                <textarea
                  rows={4}
                  value={promptInput}
                  onChange={(e) => setPromptInput(e.target.value)}
                  placeholder="Describe your idea. NEURO plans, builds, researches, and executes..."
                  className="w-full bg-transparent text-sm text-white placeholder-zinc-500 focus:outline-none resize-none"
                />
                <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-white/10">
                  <div className="flex flex-wrap items-center gap-2">
                    {(["agent", "build", "fullstack"] as const).map((m) => (
                      <button
                        key={m}
                        type="button"
                        onClick={() => setLaunchMode(m)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                          launchMode === m ? "bg-violet-600 text-white" : "bg-white/5 text-zinc-400 hover:text-white"
                        }`}
                      >
                        {m === "agent" ? "Autonomous Agent" : m === "build" ? "App Builder" : "Full-Stack"}
                      </button>
                    ))}
                    <span className="rounded-lg bg-white/5 border border-white/10 px-2.5 py-1.5 text-[11px] text-cyan-300">
                      Autonomous Mode
                    </span>
                  </div>
                  <button
                    type="submit"
                    disabled={launching || !promptInput.trim()}
                    className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-cyan-500 px-4 py-2 text-xs font-medium text-white disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" /> {launching ? "Dispatching..." : "Execute"}
                  </button>
                </div>
              </form>

              {tab === "dashboard" && usage && (
                <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                  <div className="rounded-xl border border-white/10 bg-[#0e1017] p-4">
                    <div className="text-[11px] text-zinc-400">Projects</div>
                    <div className="text-2xl font-semibold text-white mt-1">{usage.projects_count}</div>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-[#0e1017] p-4">
                    <div className="text-[11px] text-zinc-400">Completed / Failed</div>
                    <div className="text-2xl font-semibold text-white mt-1">
                      {usage.tasks_completed} <span className="text-sm text-zinc-500">/ {usage.tasks_failed}</span>
                    </div>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-[#0e1017] p-4">
                    <div className="text-[11px] text-zinc-400">Tokens Today</div>
                    <div className="text-2xl font-semibold text-white mt-1">{usage.tokens_used_today.toLocaleString()}</div>
                  </div>
                  <div className="rounded-xl border border-white/10 bg-[#0e1017] p-4">
                    <div className="text-[11px] text-zinc-400">Artifacts Storage</div>
                    <div className="text-2xl font-semibold text-white mt-1">
                      {(usage.storage_bytes / 1024).toFixed(1)} KB
                    </div>
                  </div>
                </div>
              )}

              <div className="grid md:grid-cols-2 gap-4">
                <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-4">
                  <h3 className="text-xs uppercase tracking-wider text-zinc-400 mb-3">Recent Tasks</h3>
                  {tasks.length === 0 ? (
                    <p className="text-xs text-zinc-500">No tasks executed yet.</p>
                  ) : (
                    <div className="space-y-2">
                      {tasks.slice(0, 6).map((t) => (
                        <button
                          key={t.id}
                          onClick={() => { setActiveTask(t); setTab("workspace"); }}
                          className="w-full text-left flex items-center justify-between px-3 py-2 rounded-xl bg-white/5 hover:bg-white/10 text-xs"
                        >
                          <span className="truncate pr-3 text-zinc-200">{t.prompt}</span>
                          <span className="text-violet-300 shrink-0">{t.status}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-4">
                  <h3 className="text-xs uppercase tracking-wider text-zinc-400 mb-3">Recent Generated Files</h3>
                  {(usage?.recent_files || []).length === 0 ? (
                    <p className="text-xs text-zinc-500">No artifacts generated yet.</p>
                  ) : (
                    <div className="space-y-2">
                      {(usage?.recent_files || []).map((f) => (
                        <div key={f.id} className="flex items-center justify-between px-3 py-2 rounded-xl bg-white/5 text-xs">
                          <span className="truncate text-zinc-200">{f.rel_path}</span>
                          <span className="text-zinc-400 shrink-0">{f.size_bytes} B</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </motion.div>
          )}

          {/* AI WORKSPACE (3-panel Manus-style) */}
          {tab === "workspace" && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-lg font-semibold text-white">Autonomous AI Workspace</h2>
                {activeTask && (
                  <div className="flex items-center gap-2">
                    <span className="text-xs px-3 py-1 rounded-full bg-violet-500/15 border border-violet-500/30 text-violet-200">
                      {activeTask.status}
                    </span>
                    <button
                      onClick={async () => {
                        await apiFetch(`/api/v1/tasks/${activeTask.id}/pause`, { method: "POST" });
                        loadBootstrap();
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/5 text-xs text-zinc-200"
                    >
                      <Pause className="h-3 w-3" /> Pause
                    </button>
                    <button
                      onClick={async () => {
                        await apiFetch(`/api/v1/tasks/${activeTask.id}/resume`, { method: "POST" });
                        pollTaskUntilDone(activeTask.id, activeTask.project_id);
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/5 text-xs text-zinc-200"
                    >
                      <Play className="h-3 w-3" /> Resume
                    </button>
                    <button
                      onClick={async () => {
                        await apiFetch(`/api/v1/tasks/${activeTask.id}/cancel`, { method: "POST" });
                        loadBootstrap();
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-red-500/15 text-xs text-red-200"
                    >
                      <Square className="h-3 w-3" /> Stop
                    </button>
                  </div>
                )}
              </div>

              {!activeTask ? (
                <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-6 text-xs text-zinc-400">
                  Select a task from Dashboard/History or create a New Task.
                </div>
              ) : (
                <div className="grid lg:grid-cols-12 gap-4">
                  <div className="lg:col-span-4 rounded-2xl border border-white/10 bg-[#0e1017] p-4 space-y-3">
                    <div className="text-xs uppercase tracking-wider text-zinc-400">Task Objective</div>
                    <div className="text-sm text-white">{activeTask.prompt}</div>
                    {activeTask.error_message && (
                      <div className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-xs text-red-200">
                        {activeTask.error_message}
                      </div>
                    )}
                    {activeTask.status === "awaiting_approval" && (
                      <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 space-y-2">
                        <div className="text-xs text-amber-200">Approval required for sensitive action.</div>
                        <div className="flex gap-2">
                          <button
                            onClick={async () => {
                              await apiFetch(`/api/tasks/${activeTask.id}/approve?approved=true`, { method: "POST" });
                              loadBootstrap();
                            }}
                            className="px-3 py-1 rounded-lg bg-emerald-600 text-xs text-white"
                          >
                            Approve
                          </button>
                          <button
                            onClick={async () => {
                              await apiFetch(`/api/tasks/${activeTask.id}/approve?approved=false`, { method: "POST" });
                              loadBootstrap();
                            }}
                            className="px-3 py-1 rounded-lg bg-red-600 text-xs text-white"
                          >
                            Reject
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="lg:col-span-4 rounded-2xl border border-white/10 bg-[#0e1017] p-4 space-y-2 max-h-[560px] overflow-y-auto">
                    <div className="text-xs uppercase tracking-wider text-zinc-400">Execution Steps</div>
                    {(activeTask.steps || []).map((s: TaskStep) => (
                      <div key={s.id} className="rounded-xl bg-black/30 border border-white/5 p-3 text-xs space-y-1">
                        <div className="flex items-center justify-between">
                          <span className="font-medium text-white">#{s.step_index + 1} {s.title}</span>
                          <span className="text-cyan-300">{s.tool_name} • {s.status}</span>
                        </div>
                        <pre className="text-[11px] text-zinc-400 overflow-x-auto max-h-28">{s.tool_output_json}</pre>
                      </div>
                    ))}
                  </div>

                  <div className="lg:col-span-4 rounded-2xl border border-white/10 bg-[#0e1017] p-4 max-h-[560px] overflow-y-auto">
                    <div className="text-xs uppercase tracking-wider text-zinc-400 mb-2">Delivered Result</div>
                    <pre className="whitespace-pre-wrap text-xs text-zinc-200 leading-relaxed">
                      {activeTask.result_summary || "Waiting for final output..."}
                    </pre>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* BROWSER / COMPUTER-USE */}
          {tab === "browser" && (
            <div className="max-w-5xl mx-auto space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <h2 className="text-lg font-semibold text-white">Cloud Computer-Use Browser</h2>
                  <p className="text-xs text-zinc-400">
                    Environment: <span className="text-cyan-300">Controlled Remote Browser</span> (Isolated Instabox Sandbox — local desktop control requires explicit companion app).
                  </p>
                </div>
                {browserState && (
                  <button
                    onClick={async () => {
                      await apiFetch(`/api/v1/browser/sessions/${browserState.session_id}`, { method: "DELETE" });
                      setBrowserState(null);
                    }}
                    className="px-3 py-1.5 rounded-lg bg-red-500/15 text-xs text-red-200"
                  >
                    Close Session
                  </button>
                )}
              </div>

              <form onSubmit={handleStartOrNavigateBrowser} className="flex gap-2">
                <input
                  value={browserUrl}
                  onChange={(e) => setBrowserUrl(e.target.value)}
                  placeholder="https://example.com"
                  className="flex-1 rounded-xl bg-[#0e1017] border border-white/10 px-3.5 py-2 text-xs text-white"
                />
                <button
                  type="submit"
                  disabled={browserBusy}
                  className="px-4 py-2 rounded-xl bg-violet-600 text-xs font-medium text-white disabled:opacity-50"
                >
                  {browserBusy ? "Loading..." : browserState ? "Navigate" : "Launch Browser"}
                </button>
              </form>

              {browserState && (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      onClick={async () => {
                        const s = await apiFetch<BrowserState>("/api/v1/browser/actions", {
                          method: "POST",
                          body: JSON.stringify({ session_id: browserState.session_id, action: "back" }),
                        });
                        setBrowserState(s);
                      }}
                      className="px-3 py-1.5 rounded-lg bg-white/5 text-xs text-zinc-200"
                    >
                      Back
                    </button>
                    <button
                      onClick={async () => {
                        const s = await apiFetch<BrowserState>("/api/v1/browser/actions", {
                          method: "POST",
                          body: JSON.stringify({ session_id: browserState.session_id, action: "scroll", delta_y: 500 }),
                        });
                        setBrowserState(s);
                      }}
                      className="px-3 py-1.5 rounded-lg bg-white/5 text-xs text-zinc-200"
                    >
                      Scroll Down
                    </button>
                    <input
                      value={browserTypeText}
                      onChange={(e) => setBrowserTypeText(e.target.value)}
                      placeholder="Type text & press Enter..."
                      className="flex-1 rounded-lg bg-[#0e1017] border border-white/10 px-3 py-1.5 text-xs text-white"
                    />
                    <button
                      onClick={async () => {
                        if (!browserTypeText) return;
                        const s = await apiFetch<BrowserState>("/api/v1/browser/actions", {
                          method: "POST",
                          body: JSON.stringify({ session_id: browserState.session_id, action: "type", text: browserTypeText }),
                        });
                        setBrowserState(s);
                        setBrowserTypeText("");
                      }}
                      className="px-3 py-1.5 rounded-lg bg-cyan-600 text-xs text-white"
                    >
                      Send Keys
                    </button>
                  </div>

                  <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-2">
                    <div className="text-[11px] text-zinc-400 px-2 pb-1.5 truncate">
                      {browserState.title} — {browserState.url} (Click anywhere on screenshot to interact)
                    </div>
                    <img
                      src={`data:image/png;base64,${browserState.screenshot_b64}`}
                      alt="NEURO Cloud Browser"
                      onClick={handleBrowserClick}
                      className="w-full rounded-xl cursor-crosshair border border-white/10"
                    />
                  </div>
                </div>
              )}
            </div>
          )}

          {/* CODE STUDIO (File Tree | Monaco Editor | Preview | Docker Sandbox Terminal) */}
          {tab === "studio" && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-lg font-semibold text-white">AI Development Studio</h2>
                {activeProjectId && (
                  <div className="flex items-center gap-2">
                    <button
                      onClick={() => setPreviewKey((k) => k + 1)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/5 border border-white/10 text-xs text-zinc-200"
                    >
                      <RefreshCw className="h-3.5 w-3.5" /> Refresh Preview
                    </button>
                    <button
                      onClick={handleSaveFile}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-violet-600 text-xs text-white"
                    >
                      <Check className="h-3.5 w-3.5" /> Save File
                    </button>
                  </div>
                )}
              </div>

              <div className="grid lg:grid-cols-12 gap-3 min-h-[460px]">
                <div className="lg:col-span-2 rounded-2xl border border-white/10 bg-[#0e1017] p-3 overflow-y-auto">
                  <div className="text-[11px] font-medium text-zinc-400 mb-2">Files ({files.length})</div>
                  <div className="space-y-1">
                    {files.map((f) => (
                      <button
                        key={f.rel_path}
                        onClick={() => handleSelectFile(f.rel_path)}
                        className={`w-full text-left flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs truncate ${
                          selectedFile === f.rel_path ? "bg-violet-600/20 text-violet-200" : "text-zinc-300 hover:bg-white/5"
                        }`}
                      >
                        <FileCode className="h-3.5 w-3.5 shrink-0" />
                        <span className="truncate">{f.rel_path}</span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="lg:col-span-6 rounded-2xl border border-white/10 bg-[#0e1017] overflow-hidden flex flex-col">
                  <div className="text-[11px] text-zinc-400 px-3 py-2 border-b border-white/10">
                    {selectedFile || "Select a file"}
                  </div>
                  <div className="flex-1 min-h-[400px]">
                    <MonacoEditor
                      height="400px"
                      theme="vs-dark"
                      path={selectedFile}
                      value={fileContent}
                      onChange={(v) => setFileContent(v ?? "")}
                      options={{ minimap: { enabled: false }, fontSize: 12 }}
                    />
                  </div>
                </div>

                <div className="lg:col-span-4 rounded-2xl border border-white/10 bg-[#0e1017] p-3 flex flex-col">
                  <div className="flex items-center justify-between text-[11px] text-zinc-400 mb-2">
                    <span>Live Preview</span>
                    {activeProjectId && (
                      <a
                        href={apiUrl(`/api/projects/${activeProjectId}/preview/index.html`)}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-cyan-300 hover:underline"
                      >
                        Open <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                  </div>
                  {activeProjectId ? (
                    <iframe
                      key={`${activeProjectId}-${previewKey}`}
                      src={apiUrl(`/api/projects/${activeProjectId}/preview/index.html`)}
                      className="flex-1 w-full rounded-xl bg-white border border-white/10 min-h-[380px]"
                      title="NEURO Preview"
                    />
                  ) : (
                    <div className="flex-1 flex items-center justify-center text-xs text-zinc-500">Select a project</div>
                  )}
                </div>
              </div>

              {/* Isolated Docker Sandbox Terminal */}
              <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-3 space-y-2">
                <div className="flex items-center gap-2 text-xs text-zinc-400">
                  <Terminal className="h-3.5 w-3.5 text-cyan-400" />
                  <span>Isolated Execution Terminal</span>
                </div>
                <form onSubmit={handleRunSandboxCommand} className="flex gap-2">
                  <input
                    value={termCmd}
                    onChange={(e) => setTermCmd(e.target.value)}
                    placeholder="e.g. python3 -m pytest or node -v"
                    className="flex-1 rounded-xl bg-black/50 border border-white/10 px-3 py-1.5 font-mono text-xs text-white"
                  />
                  <button
                    type="submit"
                    disabled={termRunning || !activeProjectId}
                    className="px-3.5 py-1.5 rounded-xl bg-cyan-600 text-xs text-white disabled:opacity-50"
                  >
                    {termRunning ? "Running..." : "Run"}
                  </button>
                </form>
                {termOutput && (
                  <pre className="rounded-xl bg-black/60 p-3 font-mono text-[11px] text-zinc-300 overflow-x-auto max-h-44">
                    {termOutput}
                  </pre>
                )}
              </div>
            </div>
          )}

          {/* PROJECTS */}
          {tab === "projects" && (
            <div className="max-w-4xl mx-auto space-y-5">
              <h2 className="text-lg font-semibold text-white">Projects</h2>
              <form onSubmit={handleCreateProject} className="rounded-2xl border border-white/10 bg-[#0e1017] p-4 grid md:grid-cols-4 gap-3">
                <input
                  required
                  value={newProjName}
                  onChange={(e) => setNewProjName(e.target.value)}
                  placeholder="Project name"
                  className="rounded-xl bg-black/40 border border-white/10 px-3 py-2 text-xs text-white"
                />
                <select
                  value={newProjType}
                  onChange={(e) => setNewProjType(e.target.value as "agent" | "app" | "fullstack")}
                  className="rounded-xl bg-black/40 border border-white/10 px-3 py-2 text-xs text-white"
                >
                  <option value="app">App Builder</option>
                  <option value="fullstack">Full-Stack</option>
                  <option value="agent">Agent Research</option>
                </select>
                <input
                  value={newProjFramework}
                  onChange={(e) => setNewProjFramework(e.target.value)}
                  placeholder="Framework"
                  className="rounded-xl bg-black/40 border border-white/10 px-3 py-2 text-xs text-white"
                />
                <button type="submit" className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-violet-600 px-4 py-2 text-xs font-medium text-white">
                  <Plus className="h-3.5 w-3.5" /> Create
                </button>
              </form>

              <div className="grid md:grid-cols-2 gap-3">
                {projects.map((p) => (
                  <div key={p.id} className="rounded-2xl border border-white/10 bg-[#0e1017] p-4 flex items-center justify-between gap-3">
                    <div>
                      <div className="font-medium text-sm text-white">{p.name}</div>
                      <div className="text-xs text-zinc-400">{p.project_type} • {p.framework}</div>
                    </div>
                    <div className="flex gap-1.5">
                      <button
                        onClick={() => { setActiveProjectId(p.id); setTab("studio"); }}
                        className="px-2.5 py-1 rounded-lg bg-white/5 text-xs text-zinc-200"
                      >
                        Studio
                      </button>
                      <button
                        onClick={async () => {
                          const dup = await apiFetch<ProjectItem>(`/api/v1/projects/${p.id}/duplicate`, { method: "POST" });
                          setProjects((prev) => [dup, ...prev]);
                        }}
                        className="p-1.5 rounded-lg text-zinc-400 hover:text-white hover:bg-white/5"
                        title="Duplicate"
                      >
                        <Copy className="h-3.5 w-3.5" />
                      </button>
                      <button
                        onClick={async () => {
                          await apiFetch(`/api/projects/${p.id}`, { method: "DELETE" });
                          setProjects((prev) => prev.filter((x) => x.id !== p.id));
                        }}
                        className="p-1.5 rounded-lg text-zinc-400 hover:text-red-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* FILES & EXPORTS */}
          {tab === "files" && (
            <div className="max-w-4xl mx-auto space-y-5">
              <h2 className="text-lg font-semibold text-white">Files & Export Center</h2>
              <div className="flex flex-wrap gap-2">
                {EXPORT_FORMATS.map((fmt) => (
                  <button
                    key={fmt}
                    disabled={!activeProjectId}
                    onClick={() => handleGenerateExport(fmt)}
                    className="px-3 py-1.5 rounded-xl bg-white/5 hover:bg-violet-600/30 border border-white/10 text-xs font-medium uppercase text-white disabled:opacity-40"
                  >
                    Export {fmt}
                  </button>
                ))}
              </div>

              <div className="space-y-2">
                {exportsList.map((exp) => (
                  <div key={exp.id} className="rounded-xl border border-white/10 bg-[#0e1017] p-3 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-xs font-medium text-white">{exp.filename}</div>
                      <div className="text-[11px] text-zinc-400">{exp.size_bytes.toLocaleString()} bytes • {exp.sha256.slice(0, 14)}...</div>
                    </div>
                    <button
                      onClick={() => handleDownloadExport(exp)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-violet-600 text-xs text-white"
                    >
                      <Download className="h-3.5 w-3.5" /> Download
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* RESEARCH */}
          {tab === "research" && (
            <div className="max-w-4xl mx-auto space-y-5">
              <h2 className="text-lg font-semibold text-white">Web Research Workspace</h2>
              <form onSubmit={handleRunResearch} className="flex gap-2">
                <input
                  value={researchQuery}
                  onChange={(e) => setResearchQuery(e.target.value)}
                  placeholder="Enter a technical topic or comparison query..."
                  className="flex-1 rounded-xl bg-[#0e1017] border border-white/10 px-4 py-2.5 text-sm text-white"
                />
                <button
                  type="submit"
                  disabled={researchBusy}
                  className="px-4 py-2.5 rounded-xl bg-violet-600 text-xs font-medium text-white disabled:opacity-50"
                >
                  {researchBusy ? "Researching..." : "Research"}
                </button>
              </form>

              {researchResult && (
                <div className="grid md:grid-cols-3 gap-4">
                  <div className="md:col-span-2 rounded-2xl border border-white/10 bg-[#0e1017] p-4">
                    <div className="text-xs uppercase tracking-wider text-zinc-400 mb-2">Synthesized Report</div>
                    <pre className="whitespace-pre-wrap text-xs text-zinc-200 leading-relaxed">{researchResult.summary}</pre>
                  </div>
                  <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-4 space-y-2">
                    <div className="text-xs uppercase tracking-wider text-zinc-400">Sources</div>
                    {researchResult.sources.map((s, i) => (
                      <a
                        key={i}
                        href={s.url}
                        target="_blank"
                        rel="noreferrer"
                        className="block rounded-xl bg-white/5 p-2.5 text-xs hover:bg-white/10"
                      >
                        <div className="font-medium text-cyan-300 truncate">{s.title}</div>
                        <div className="text-[11px] text-zinc-400 line-clamp-2 mt-0.5">{s.snippet}</div>
                      </a>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* AUTOMATIONS */}
          {tab === "automations" && (
            <div className="max-w-4xl mx-auto space-y-5">
              <h2 className="text-lg font-semibold text-white">Automation Center</h2>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  const a = await apiFetch<AutomationItem>("/api/v1/automations", {
                    method: "POST",
                    body: JSON.stringify({
                      name: autoName,
                      prompt: autoPrompt,
                      schedule_cron: autoCron,
                      project_id: activeProjectId || undefined,
                    }),
                  });
                  setAutomations((prev) => [a, ...prev]);
                  setAutoName("");
                  setAutoPrompt("");
                }}
                className="rounded-2xl border border-white/10 bg-[#0e1017] p-4 grid md:grid-cols-4 gap-3"
              >
                <input
                  required
                  value={autoName}
                  onChange={(e) => setAutoName(e.target.value)}
                  placeholder="Workflow name"
                  className="rounded-xl bg-black/40 border border-white/10 px-3 py-2 text-xs text-white"
                />
                <input
                  required
                  value={autoPrompt}
                  onChange={(e) => setAutoPrompt(e.target.value)}
                  placeholder="Task prompt"
                  className="rounded-xl bg-black/40 border border-white/10 px-3 py-2 text-xs text-white md:col-span-2"
                />
                <button type="submit" className="rounded-xl bg-violet-600 px-4 py-2 text-xs font-medium text-white">
                  Create Workflow
                </button>
              </form>

              <div className="space-y-2">
                {automations.map((a) => (
                  <div key={a.id} className="rounded-xl border border-white/10 bg-[#0e1017] p-4 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-sm font-medium text-white">{a.name}</div>
                      <div className="text-xs text-zinc-400">{a.prompt} • Schedule: {a.schedule_cron}</div>
                    </div>
                    <div className="flex gap-2">
                      <button
                        onClick={async () => {
                          const res = await apiFetch<{ task_id: string }>(`/api/v1/automations/${a.id}/run`, { method: "POST" });
                          showMsg("ok", `Triggered task ${res.task_id}`);
                          loadBootstrap();
                        }}
                        className="px-3 py-1.5 rounded-lg bg-violet-600 text-xs text-white"
                      >
                        Run Now
                      </button>
                      <button
                        onClick={async () => {
                          await apiFetch(`/api/v1/automations/${a.id}`, { method: "DELETE" });
                          setAutomations((prev) => prev.filter((x) => x.id !== a.id));
                        }}
                        className="p-1.5 rounded-lg text-zinc-400 hover:text-red-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* HISTORY */}
          {tab === "history" && (
            <div className="max-w-4xl mx-auto space-y-3">
              <h2 className="text-lg font-semibold text-white">Task History</h2>
              {tasks.map((t) => (
                <div key={t.id} className="rounded-xl border border-white/10 bg-[#0e1017] p-4 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <div className="text-sm font-medium text-white truncate">{t.prompt}</div>
                    <div className="text-xs text-zinc-400">
                      {t.mode} • {t.model} • {t.tokens_used} tokens • ${t.estimated_cost_usd}
                    </div>
                  </div>
                  <span className="text-xs px-2.5 py-1 rounded-full bg-white/5 text-violet-300 shrink-0">{t.status}</span>
                </div>
              ))}
            </div>
          )}

          {/* INTEGRATIONS */}
          {tab === "integrations" && (
            <div className="max-w-4xl mx-auto space-y-4">
              <h2 className="text-lg font-semibold text-white">Integrations</h2>
              <div className="grid md:grid-cols-2 gap-4">
                {integrations.map((intg) => (
                  <div key={intg.id} className="rounded-2xl border border-white/10 bg-[#0e1017] p-4 flex items-center justify-between">
                    <div>
                      <div className="text-sm font-medium text-white">{intg.name}</div>
                      <div className="text-xs text-zinc-400">{intg.scope}</div>
                    </div>
                    <span
                      className={`text-xs px-2.5 py-1 rounded-full ${
                        intg.connected ? "bg-emerald-500/15 text-emerald-300" : "bg-zinc-800 text-zinc-400"
                      }`}
                    >
                      {intg.connected ? "Connected" : "Not Connected"}
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* SETTINGS */}
          {tab === "settings" && (
            <div className="max-w-4xl mx-auto space-y-5">
              <h2 className="text-lg font-semibold text-white">Settings, Security & Memory</h2>
              <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-5 space-y-3">
                <div className="flex items-center gap-2 text-sm font-medium text-white">
                  <Shield className="h-4 w-4 text-violet-400" /> Two-Factor Authentication (TOTP)
                </div>
                <p className="text-xs text-zinc-400">Status: {user.totp_enabled ? "Enabled" : "Disabled"}</p>
                {!user.totp_enabled && (
                  <div className="space-y-2">
                    <button
                      onClick={async () => {
                        const res = await apiFetch<{ secret: string; otpauth_uri: string }>("/api/auth/2fa/setup", { method: "POST" });
                        setTotpSetup(res);
                      }}
                      className="px-3 py-1.5 rounded-lg bg-violet-600 text-xs text-white"
                    >
                      Generate 2FA Secret
                    </button>
                    {totpSetup && (
                      <div className="space-y-2 text-xs">
                        <div className="font-mono bg-black/40 p-2 rounded-lg text-cyan-300">{totpSetup.secret}</div>
                        <div className="flex gap-2">
                          <input
                            value={totpVerifyCode}
                            onChange={(e) => setTotpVerifyCode(e.target.value)}
                            placeholder="6-digit code"
                            className="rounded-lg bg-black/40 border border-white/10 px-3 py-1.5 text-xs text-white"
                          />
                          <button
                            onClick={async () => {
                              await apiFetch("/api/auth/2fa/enable", {
                                method: "POST",
                                body: JSON.stringify({ code: totpVerifyCode }),
                              });
                              setTotpSetup(null);
                              loadBootstrap();
                            }}
                            className="px-3 py-1.5 rounded-lg bg-emerald-600 text-xs text-white"
                          >
                            Enable
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="rounded-2xl border border-white/10 bg-[#0e1017] p-5 space-y-3">
                <div className="flex items-center gap-2 text-sm font-medium text-white">
                  <Database className="h-4 w-4 text-cyan-400" /> Personal AI Memory ({memories.length})
                </div>
                <div className="grid md:grid-cols-3 gap-2">
                  <input
                    value={memKey}
                    onChange={(e) => setMemKey(e.target.value)}
                    placeholder="Key"
                    className="rounded-lg bg-black/40 border border-white/10 px-3 py-1.5 text-xs text-white"
                  />
                  <input
                    value={memContent}
                    onChange={(e) => setMemContent(e.target.value)}
                    placeholder="Content"
                    className="rounded-lg bg-black/40 border border-white/10 px-3 py-1.5 text-xs text-white"
                  />
                  <button
                    onClick={async () => {
                      if (!memKey || !memContent) return;
                      const m = await apiFetch<MemoryEntry>("/api/memories", {
                        method: "POST",
                        body: JSON.stringify({ key: memKey, content: memContent, memory_type: "preference" }),
                      });
                      setMemories((prev) => [m, ...prev]);
                      setMemKey("");
                      setMemContent("");
                    }}
                    className="rounded-lg bg-violet-600 px-3 py-1.5 text-xs text-white"
                  >
                    Save Memory
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
