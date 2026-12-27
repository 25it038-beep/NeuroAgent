import { NextRequest, NextResponse } from "next/server";
import { getSessionUser } from "@/lib/server/session";

export async function GET(req: NextRequest) {
  const user = getSessionUser(req);
  if (!user) {
    return NextResponse.json({
      authenticated: false,
      providers: {
        google: Boolean(process.env.GOOGLE_CLIENT_ID && process.env.GOOGLE_CLIENT_SECRET),
        github: Boolean(process.env.GITHUB_CLIENT_ID && process.env.GITHUB_CLIENT_SECRET),
      },
    });
  }
  return NextResponse.json({ authenticated: true, user });
}
