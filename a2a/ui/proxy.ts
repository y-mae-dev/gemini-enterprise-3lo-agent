import { NextResponse, type NextRequest } from "next/server";

const HOST = "localhost:8600";

export function proxy(request: NextRequest) {
  // 別の名前でこの画面を開かせる攻撃（DNS リバインディング）を断る
  if (request.headers.get("host") !== HOST) {
    return new NextResponse("Bad Request", { status: 400 });
  }
  const nonce = btoa(crypto.randomUUID());
  const csp = [
    "default-src 'none'",
    `script-src 'nonce-${nonce}' 'strict-dynamic'`,
    "style-src 'self'",
    "img-src 'self'",
    "font-src 'self'",
    "connect-src 'self'",
    "form-action 'self'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
  ].join("; ");
  const headers = new Headers(request.headers);
  headers.set("Content-Security-Policy", csp);
  const response = NextResponse.next({ request: { headers } });
  response.headers.set("Content-Security-Policy", csp);
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Referrer-Policy", "no-referrer");
  response.headers.set("Cross-Origin-Opener-Policy", "same-origin");
  response.headers.set("Cache-Control", "no-store");
  return response;
}
