import { NextResponse } from "next/server";
import { clearSessionCookie } from "@/lib/server/session";

export async function POST() {
  const res = NextResponse.json({ logged_out: true });
  clearSessionCookie(res);
  return res;
}
