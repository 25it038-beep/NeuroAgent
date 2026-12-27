import { NextResponse } from "next/server";
import { isAIConfigured } from "@/lib/server/ai";
import { getWorkerUrl } from "@/lib/server/worker";

export async function GET() {
  return NextResponse.json({
    status: "ok",
    runtime: "vercel-nextjs-backend",
    ai_configured: isAIConfigured(),
    database_configured: Boolean(process.env.DATABASE_URL),
    virtual_computer_configured: Boolean(getWorkerUrl()),
  });
}
