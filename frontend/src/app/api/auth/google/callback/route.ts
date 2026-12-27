import { NextRequest, NextResponse } from "next/server";
import { attachSessionCookie } from "@/lib/server/session";

export async function GET(req: NextRequest) {
  const code = req.nextUrl.searchParams.get("code");
  const state = req.nextUrl.searchParams.get("state");
  const savedState = req.cookies.get("neuro_oauth_state")?.value;
  if (!code || !state || state !== savedState) {
    return NextResponse.redirect(`${req.nextUrl.origin}/?auth_error=invalid_state`);
  }

  const tokRes = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      code,
      client_id: process.env.GOOGLE_CLIENT_ID || "",
      client_secret: process.env.GOOGLE_CLIENT_SECRET || "",
      redirect_uri: `${req.nextUrl.origin}/api/auth/google/callback`,
      grant_type: "authorization_code",
    }),
  });
  if (!tokRes.ok) {
    return NextResponse.redirect(`${req.nextUrl.origin}/?auth_error=google_token_failed`);
  }
  const tok = await tokRes.json();
  const userRes = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
    headers: { Authorization: `Bearer ${tok.access_token}` },
  });
  if (!userRes.ok) {
    return NextResponse.redirect(`${req.nextUrl.origin}/?auth_error=google_userinfo_failed`);
  }
  const u = await userRes.json();
  const res = NextResponse.redirect(`${req.nextUrl.origin}/`);
  res.cookies.delete("neuro_oauth_state");
  attachSessionCookie(res, {
    id: `google:${u.sub}`,
    email: u.email || "",
    name: u.name || u.email || "Google User",
    provider: "google",
  });
  return res;
}
