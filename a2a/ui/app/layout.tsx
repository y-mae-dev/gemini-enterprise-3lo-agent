import type { Metadata } from "next";
import { connection } from "next/server";
import "./globals.css";

export const metadata: Metadata = { title: "A2A エージェントに質問する" };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // CSP の nonce はリクエストごとに変わるので、事前に作った HTML を使わない
  await connection();
  return (
    <html lang="ja" className="h-full antialiased">
      <body className="min-h-full bg-muted/40 font-sans">{children}</body>
    </html>
  );
}
