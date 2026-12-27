import crypto from "crypto";
import { NextRequest, NextResponse } from "next/server";

export interface SessionUser {
  id: string;
  email: string;
  name: string;
  provider: "google" | "github";
  exp: number;
}

const COOKIE_NAME = "neuro_session";

function getSecret(): string {
  const s = process.env.SESSION_SECRET || process.env.NEURO_JWT_SECRET || "";
  if (!s) throw new Error("SESSION_SECRET is not configured");
  return s;
}

export function signSessionCookie(user: Omit<SessionUser, "exp">, ttlSeconds = 60 * 60 * 24 * 7): string {
  const payload: SessionUser = { ...user, exp: Math.floor(Date.now() / 1000) + ttlSeconds };
  const data = Buffer.from(JSON.stringify(payload), "utf8").toString("base64url");
  const sig = crypto.createHmac("sha256", getSecret()).update(data).digest("base64url");
  return `${data}.${sig}`;
}

export function verifySessionCookie(raw: string | undefined): SessionUser | null {
  if (!raw || !raw.includes(".")) return null;
  try {
    const [data, sig] = raw.split(".", 2);
    const expected = crypto.createHmac("sha256", getSecret()).update(data).digest("base64url");
    if (!crypto.timingSafeEqual(Buffer.from(sig), Buffer.from(expected))) return null;
    const parsed = JSON.parse(Buffer.from(data, "base64url").toString("utf8")) as SessionUser;
    if (!parsed.exp || parsed.exp < Math.floor(Date.now() / 1000)) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function getSessionUser(req: NextRequest): SessionUser | null {
  return verifySessionCookie(req.cookies.get(COOKIE_NAME)?.value);
}

export function attachSessionCookie(res: NextResponse, user: Omit<SessionUser, "exp">): void {
  const value = signSessionCookie(user);
  res.cookies.set(COOKIE_NAME, value, {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 24 * 7,
  });
}

export function clearSessionCookie(res: NextResponse): void {
  res.cookies.delete(COOKIE_NAME);
}
