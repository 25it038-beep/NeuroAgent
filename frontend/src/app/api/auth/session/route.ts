import { NextResponse } from "next/server";
import { auth, currentUser } from "@clerk/nextjs/server";

export async function GET() {
  const { userId } = await auth();
  if (!userId) {
    return NextResponse.json({ authenticated: false, provider: "clerk" });
  }
  const user = await currentUser();
  const email = user?.emailAddresses?.[0]?.emailAddress || "";
  const name = user?.fullName || user?.username || email || "NEURO User";
  return NextResponse.json({
    authenticated: true,
    provider: "clerk",
    user: { id: userId, email, name },
  });
}
