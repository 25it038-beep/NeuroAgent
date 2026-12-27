import { NextRequest, NextResponse } from "next/server";
import { attachSessionCookie } from "@/lib/server/session";

export async function GET(req: NextRequest) {
  const code = req.nextUrl.searchParams.get("code");
  const state = req.nextUrl.searchParams.get("state");
  const savedState = req.cookies.get("neuro_oauth_state")?.value;
  if (!code || !state || state !== savedState) {
    return NextResponse.redirect(`${req.nextUrl.origin}/?auth_error=invalid_state`);
  }

  const tokRes = await fetch("https://github.com/login/oauth/access_token", {
    method: "POST",
    headers: { Accept: "application/json", "Content-Type": "application/json" },
    body: JSON.stringify({
      client_id: process.env.GITHUB_CLIENT_ID || "",
      client_secret: process.env.GITHUB_CLIENT_SECRET || "",
      code,
      redirect_uri: `${req.nextUrl.origin}/api/auth/github/callback`,
    }),
  });
  const tok = await tokRes.json();
  if (!tok.access_token) {
    return NextResponse.redirect(`${req.nextUrl.origin}/?auth_error=github_token_failed`);
  }

  const uRes = await fetch("https://api.github.com/user", {
    headers: { Authorization: `Bearer ${tok.access_token}`, Accept: "application/vnd.github+json" },
  });
  const u = await uRes.json();
  let email = u.email || "";
  if (!email) {
    const eRes = await fetch("https://api.github.com/user/emails", {
      headers: { Authorization: `Bearer ${tok.access_token}`, Accept: "application/vnd.github+json" },
    });
    if (eRes.ok) {
      const emails = (await eRes.json()) as { email: string; primary: boolean }[];
      email = emails.find((x) => x.primary)?.email || emails[0]?.email || "";
    }
  }

  const res = NextResponse.redirect(`${req.nextUrl.origin}/`);
  res.cookies.delete("neuro_oauth_state");
  attachSessionCookie(res, {
    id: `github:${u.id}`,
    email,
    name: u.name || u.login || "GitHub User",
    provider: "github",
  });
  return res;
}
