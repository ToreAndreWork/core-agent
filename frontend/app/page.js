"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Intro, Notice, Time, postJson, readJson } from "./ui";

const HISTORY = 100;

async function pollEvents(previous, signal) {
  const after = previous?.at(-1)?.id ?? 0;
  const { events } = await readJson(previous ? `/api/events?after=${after}` : "/api/events", signal);
  if (!Array.isArray(events)) throw new Error("Missing events");
  return [...(previous ?? []), ...events.filter(event => event.id > after)].slice(-HISTORY);
}

async function pollRunning(_, signal) {
  const { tasks } = await readJson("/api/tasks?status=running&limit=20", signal);
  if (!Array.isArray(tasks)) throw new Error("Missing tasks");
  return tasks;
}

function usePoll(load) {
  const [state, setState] = useState({ data: null, error: false });
  useEffect(() => {
    const controller = new AbortController();
    let data = null, timer;
    async function tick() {
      try {
        data = await load(data, controller.signal);
        if (!controller.signal.aborted) setState({ data, error: false });
      } catch {
        if (!controller.signal.aborted) setState({ data, error: true });
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(tick, 5000);
      }
    }
    tick();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [load]);
  return state;
}

function FeedState({ state, name, empty }) {
  if (state.error) return <Notice error>Couldn’t refresh {name}. Retrying automatically.</Notice>;
  if (!state.data) return <Notice>Loading {name}…</Notice>;
  return !state.data.length ? <Notice>{empty}</Notice> : null;
}

function QueueCheck() {
  const [pending, setPending] = useState(false);
  const [feedback, setFeedback] = useState(null);
  async function wake() {
    if (pending) return;
    setPending(true);
    setFeedback(null);
    try {
      await postJson("/api/worker/wake", {});
      setFeedback({ message: "Queue check requested. If the worker is busy, it will check after the current batch." });
    } catch (error) {
      setFeedback({ error: true, message: error.message });
    } finally { setPending(false); }
  }
  return <div className="queue-check">
    <button onClick={wake} disabled={pending}>{pending ? "Requesting…" : "Check queue now"}</button>
    {feedback && <Notice error={feedback.error}>{feedback.message}</Notice>}
  </div>;
}

export default function Dashboard() {
  const events = usePoll(pollEvents), running = usePoll(pollRunning);
  return <>
    <Intro kicker="Workspace / Monitor" title="Operations overview">Follow worker activity and see what’s running right now.</Intro>
    <div className="dashboard">
      <section className="panel"><div className="panel-head"><div><p className="eyebrow">Telemetry</p><h2>Activity stream</h2></div><span className="meta">Newest first</span></div>
        <FeedState state={events} name="activity" empty="No events yet. New activity will appear here." />
        {!!events.data?.length && <ol className="feed">{events.data.slice().reverse().map(e =>
          <li key={e.id}><i className={`dot ${e.status}`} aria-hidden="true" /><div>
            <div className="line"><strong>{e.job_type}</strong><span className="meta">Task #{e.task_id}</span></div>
            <div className="line"><span className="badge">{e.status}</span>{e.step && <span>{e.step}</span>}</div>
          </div><Time value={e.created_at} /></li>
        )}</ol>}
      </section>
      <aside><section className="panel"><div className="panel-head"><div><p className="eyebrow">Workers</p><h2>Running jobs</h2></div>
        {running.data && <span className="count">{running.data.length}</span>}</div>
        <QueueCheck />
        <FeedState state={running} name="running jobs" empty="No jobs running. Workers are standing by." />
        {!!running.data?.length && <ul className="running">{running.data.map(t => <li key={t.id}>
          <div className="line"><strong>{t.job_type}</strong><span className="meta">#{t.id}</span></div>
          <p>{t.prompt}</p><Time value={t.started_at || t.created_at} />
        </li>)}</ul>}
      </section><section className="studio"><p className="eyebrow">Job workspace</p><h2>Content creator</h2>
        <p>Queue a task or review drafts from completed runs.</p><Link href="/jobs/content-creator">Open content creator <span aria-hidden="true">→</span></Link>
      </section></aside>
    </div>
  </>;
}
