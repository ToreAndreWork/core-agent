export async function GET(request, { params }) {
  const { resource } = await params;
  const path = resource.join("/");
  if (!/^(events|tasks|tasks\/[1-9]\d{0,18})$/.test(path)) {
    return Response.json({ error: "Not found" }, { status: 404 });
  }
  return forward(path, new URL(request.url).search);
}

export async function POST(request, { params }) {
  const { resource } = await params;
  const path = resource.join("/");
  if (path !== "tasks" && path !== "worker/wake") {
    return Response.json({ error: "Not found" }, { status: 404 });
  }
  // Basic auth is ambient. Require a non-simple header (no CORS is enabled)
  // so another site cannot use a signed-in operator's browser to submit a form.
  if (request.headers.get("x-dashboard-action") !== "1" ||
      request.headers.get("sec-fetch-site") === "cross-site") {
    return Response.json({ error: "Dashboard action required" }, { status: 403 });
  }
  if (request.headers.get("content-type")?.split(";")[0].trim() !== "application/json") {
    return Response.json({ error: "Expected application/json" }, { status: 415 });
  }
  if (path === "worker/wake") return forward(path, "", "{}");

  const chunks = [];
  let length = 0;
  for await (const chunk of request.body ?? []) {
    length += chunk.length;
    if (length > 65536) return Response.json({ error: "Request too large" }, { status: 413 });
    chunks.push(chunk);
  }
  return forward(path, "", Buffer.concat(chunks));
}

async function forward(path, search, body) {
  const origin = process.env.AGENT_API_URL;
  const token = process.env.AGENT_API_TOKEN;
  if (!origin || !token) {
    return Response.json({ error: "Agent connection not configured" }, { status: 503 });
  }
  try {
    const url = new URL("/" + path, origin);
    url.search = search;
    const upstream = await fetch(url, {
      method: body === undefined ? "GET" : "POST",
      headers: { Authorization: "Bearer " + token,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(8000),
    });
    if (!upstream.ok) {
      const status = [400, 404, 413, 415, 503].includes(upstream.status) ? upstream.status : 502;
      const detail = status === 400 ? await upstream.json().catch(() => null) : null;
      return Response.json({ error: detail?.error || "Agent request failed" }, { status });
    }
    return Response.json(await upstream.json(), { status: upstream.status, headers: { "Cache-Control": "no-store" } });
  } catch {
    return Response.json({ error: "Agent unavailable" }, { status: 502 });
  }
}
