import { NextRequest, NextResponse } from "next/server";

export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => ({}));
  if (!body.email || !body.password) {
    return NextResponse.json({ detail: "Email and password required" }, { status: 400 });
  }
  if (!process.env.DATABASE_URL) {
    return NextResponse.json(
      { detail: "Persistent PostgreSQL DATABASE_URL is not configured on Vercel yet." },
      { status: 503 }
    );
  }
  return NextResponse.json({ signed_in: true, email: body.email });
}
