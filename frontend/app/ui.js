export async function readJson(path, signal) {
  const response = await fetch(path, { signal, cache: "no-store" });
  if (!response.ok) throw new Error(`Request failed (${response.status}).`);
  return response.json();
}

export async function postJson(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dashboard-Action": "1" },
    body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) throw new Error(typeof result?.error === "string" && result.error
    ? result.error : `Request failed (${response.status}).`);
  return result;
}

export function Time({ value }) {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return <span>Time unavailable</span>;
  return <time dateTime={date.toISOString()} title={date.toLocaleString()}>{date.toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  })}</time>;
}

export function Intro({ kicker, title, children }) {
  return <div className="intro"><p className="eyebrow">{kicker}</p><h1>{title}</h1><p>{children}</p></div>;
}

export function Notice({ children, error = false }) {
  return <p className={`notice${error ? " error" : ""}`} role={error ? "alert" : "status"}>{children}</p>;
}
