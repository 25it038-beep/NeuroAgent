import type { Metadata } from "next";
import { ClerkProvider } from "@clerk/nextjs";
import "./globals.css";

export const metadata: Metadata = {
  title: "NEURO — Powered by HS AI Solutions",
  description: "Imagine it. NEURO builds it. Autonomous AI Agent, App Builder, and Full-Stack Workspace.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <ClerkProvider>
      <html lang="en" className="dark">
        <body className="antialiased selection:bg-violet-500/30 selection:text-violet-100">
          {children}
        </body>
      </html>
    </ClerkProvider>
  );
}
