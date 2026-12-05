import { createHash, timingSafeEqual } from "node:crypto";
import { NextResponse } from "next/server";

const digest = (value) => createHash("sha256").update(value).digest();

export function proxy(request) {
  const password = process.env.DASHBOARD_PASSWORD;
  if (!password) return new Response("Dashboard not configured", { status: 503 });
  const expected = "Basic " + Buffer.from(`agent:${password}`).toString("base64");
  if (!timingSafeEqual(digest(request.headers.get("authorization") ?? ""), digest(expected))) {
    return new Response("Sign in to view the dashboard", {
      status: 401,
      headers: { "WWW-Authenticate": 'Basic realm="Agent dashboard"', "Cache-Control": "no-store" },
    });
  }
  return NextResponse.next();
}
