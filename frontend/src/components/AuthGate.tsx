"use client";

import React, { useState } from "react";
import { Cpu, Lock, Mail, ShieldCheck, UserPlus, LogIn, CheckCircle2 } from "lucide-react";
import { apiFetch, setStoredTokens } from "@/lib/api";

interface AuthGateProps {
  onAuthenticated: () => void;
}

export function AuthGate({ onAuthenticated }: AuthGateProps) {
  const [mode, setMode] = useState<"login" | "register" | "verify">("login");
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [verifyToken, setVerifyToken] = useState("");
  const [issuedTokenHint, setIssuedTokenHint] = useState("");
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setInfo("");
    setBusy(true);
    try {
      if (mode === "register") {
        const res = await apiFetch<{ verification_token: string; email: string }>("/api/auth/register", {
          method: "POST",
          body: JSON.stringify({ email, name, password }),
        });
        setVerifyToken(res.verification_token);
        setIssuedTokenHint(res.verification_token);
        setInfo(`Account created for ${res.email}. Verify your email token below to activate.`);
        setMode("verify");
      } else if (mode === "verify") {
        await apiFetch("/api/auth/verify", {
          method: "POST",
          body: JSON.stringify({ token: verifyToken }),
        });
        setInfo("Email verified! You can now sign in.");
        setMode("login");
      } else {
        const res = await apiFetch<{ access_token: string; refresh_token: string }>("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({ email, password, totp_code: totpCode || undefined }),
        });
        setStoredTokens(res.access_token, res.refresh_token);
        onAuthenticated();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-4">
      <div className="w-full max-w-md rounded-2xl border border-white/10 bg-[#0e1017]/90 backdrop-blur-xl p-7 shadow-2xl">
        <div className="flex items-center gap-3 mb-6">
          <div className="h-10 w-10 rounded-xl bg-gradient-to-br from-violet-500 to-cyan-400 flex items-center justify-center shadow-lg shadow-violet-500/20">
            <Cpu className="h-5 w-5 text-white" />
          </div>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-white">NEURO</h1>
            <p className="text-xs text-zinc-400">Powered by HS AI Solutions</p>
          </div>
        </div>

        <p className="text-xs uppercase tracking-widest text-violet-400 mb-5">
          Intelligence That Builds Possibility.
        </p>

        <div className="flex gap-2 mb-5 p-1 rounded-xl bg-white/5 border border-white/5 text-xs">
          <button
            type="button"
            onClick={() => { setMode("login"); setError(""); }}
            className={`flex-1 py-2 rounded-lg font-medium transition ${mode === "login" ? "bg-violet-600 text-white" : "text-zinc-400 hover:text-white"}`}
          >
            Sign In
          </button>
          <button
            type="button"
            onClick={() => { setMode("register"); setError(""); }}
            className={`flex-1 py-2 rounded-lg font-medium transition ${mode === "register" ? "bg-violet-600 text-white" : "text-zinc-400 hover:text-white"}`}
          >
            Create Account
          </button>
          <button
            type="button"
            onClick={() => { setMode("verify"); setError(""); }}
            className={`flex-1 py-2 rounded-lg font-medium transition ${mode === "verify" ? "bg-violet-600 text-white" : "text-zinc-400 hover:text-white"}`}
          >
            Verify
          </button>
        </div>

        {error && (
          <div className="mb-4 rounded-xl border border-red-500/30 bg-red-500/10 px-3.5 py-2.5 text-xs text-red-300">
            {error}
          </div>
        )}
        {info && (
          <div className="mb-4 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-3.5 py-2.5 text-xs text-emerald-300">
            {info}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {mode === "register" && (
            <div>
              <label className="block text-xs text-zinc-400 mb-1.5">Full Name</label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Your name"
                className="w-full rounded-xl bg-black/40 border border-white/10 px-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-violet-500"
              />
            </div>
          )}

          {mode !== "verify" && (
            <>
              <div>
                <label className="block text-xs text-zinc-400 mb-1.5">Email</label>
                <div className="relative">
                  <Mail className="h-4 w-4 text-zinc-500 absolute left-3 top-3" />
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@domain.com"
                    className="w-full rounded-xl bg-black/40 border border-white/10 pl-9 pr-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-violet-500"
                  />
                </div>
              </div>
              <div>
                <label className="block text-xs text-zinc-400 mb-1.5">Password</label>
                <div className="relative">
                  <Lock className="h-4 w-4 text-zinc-500 absolute left-3 top-3" />
                  <input
                    type="password"
                    required
                    minLength={8}
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Minimum 8 characters"
                    className="w-full rounded-xl bg-black/40 border border-white/10 pl-9 pr-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-violet-500"
                  />
                </div>
              </div>
            </>
          )}

          {mode === "login" && (
            <div>
              <label className="block text-xs text-zinc-400 mb-1.5">2FA Code (if enabled)</label>
              <div className="relative">
                <ShieldCheck className="h-4 w-4 text-zinc-500 absolute left-3 top-3" />
                <input
                  type="text"
                  value={totpCode}
                  onChange={(e) => setTotpCode(e.target.value)}
                  placeholder="Optional 6-digit TOTP"
                  className="w-full rounded-xl bg-black/40 border border-white/10 pl-9 pr-3.5 py-2.5 text-sm text-white focus:outline-none focus:border-violet-500"
                />
              </div>
            </div>
          )}

          {mode === "verify" && (
            <div>
              <label className="block text-xs text-zinc-400 mb-1.5">Verification Token</label>
              <input
                type="text"
                required
                value={verifyToken}
                onChange={(e) => setVerifyToken(e.target.value)}
                placeholder="Paste verification token"
                className="w-full rounded-xl bg-black/40 border border-white/10 px-3.5 py-2.5 text-sm text-white font-mono focus:outline-none focus:border-violet-500"
              />
              {issuedTokenHint && (
                <p className="mt-1.5 text-[11px] text-zinc-400">
                  Local verification token auto-filled for this session.
                </p>
              )}
            </div>
          )}

          <button
            type="submit"
            disabled={busy}
            className="w-full flex items-center justify-center gap-2 rounded-xl bg-gradient-to-r from-violet-600 to-cyan-500 hover:opacity-95 disabled:opacity-50 py-2.5 text-sm font-medium text-white transition"
          >
            {mode === "register" && <UserPlus className="h-4 w-4" />}
            {mode === "login" && <LogIn className="h-4 w-4" />}
            {mode === "verify" && <CheckCircle2 className="h-4 w-4" />}
            {busy ? "Processing..." : mode === "register" ? "Create Isolated Workspace" : mode === "verify" ? "Verify Email" : "Sign In to NEURO"}
          </button>
        </form>
      </div>
    </div>
  );
}
