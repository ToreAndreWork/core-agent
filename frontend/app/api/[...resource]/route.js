// Only forward the read endpoints the dashboard needs, never a caller-provided URL.
export async function GET(request, { params }) {
  const { resource } = await params;
  const path = resource.join("/");
  if (!/^(events|tasks|tasks\/[1-9]\d{0,18})$/.test(path)) {
    return Response.json({ error: "Not found" }, { status: 404 });
  }
  const origin = process.env.AGENT_API_URL;
  const token = process.env.AGENT_API_TOKEN;
  if (!origin || !token) {
    return Response.json({ error: "Agent connection not configured" }, { status: 503 });
  }
  try {
    const url = new URL("/" + path, origin);
    url.search = new URL(request.url).search;
    const upstream = await fetch(url, {
      headers: { Authorization: "Bearer " + token },
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(8000),
    });
    if (!upstream.ok) {
      const status = [400, 404].includes(upstream.status) ? upstream.status : 502;
      return Response.json({ error: "Agent request failed" }, { status });
    }
    return Response.json(await upstream.json(), { headers: { "Cache-Control": "no-store" } });
  } catch {
    return Response.json({ error: "Agent unavailable" }, { status: 502 });
  }
}
