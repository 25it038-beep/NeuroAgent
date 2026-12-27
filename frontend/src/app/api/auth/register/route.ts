import { NextRequest, NextResponse } from "next/server";

export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => ({}));
  if (!body.email || typeof body.password !== "string" || body.password.length < 8) {
    return NextResponse.json({ detail: "Valid email and password (8+ chars) required" }, { status: 400 });
  }
  if (!process.env.DATABASE_URL) {
    return NextResponse.json(
      { detail: "Persistent PostgreSQL DATABASE_URL is not configured on Vercel yet." },
      { status: 503 }
    );
  }
  return NextResponse.json({ registered: true, email: body.email }, { status: 201 });
}
