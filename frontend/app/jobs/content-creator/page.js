"use client";

import { useEffect, useState } from "react";
import { Intro, Notice, Time, readJson } from "../../ui";
import Preview from "./preview";
import TaskForm from "./task-form";

const SIZE = 8;

function useResource(path) {
  const [attempt, setAttempt] = useState(0);
  const [response, setResponse] = useState(null);
  useEffect(() => {
    const controller = new AbortController();
    readJson(path, controller.signal).then(data => {
      if (!controller.signal.aborted) setResponse({ path, attempt, data });
    }).catch(() => {
      if (!controller.signal.aborted) setResponse({ path, attempt, error: true });
    });
    return () => controller.abort();
  }, [path, attempt]);
  return [response?.path === path && response.attempt === attempt ? response : null, () => setAttempt(n => n + 1)];
}

function Failure({ name, retry }) {
  return <Notice error>Couldn’t load {name}. <button onClick={retry}>Try again</button></Notice>;
}

function Detail({ task }) {
  const [response, retry] = useResource(`/api/tasks/${task.id}`);
  const posts = response?.data?.result?.posts;
  return <section className="panel detail" aria-label="Selected run">
    <div className="panel-head"><div><p className="eyebrow">Draft review / Task #{task.id}</p><h2>{task.prompt}</h2></div></div>
    {!response ? <Notice>Loading drafts…</Notice> : !Array.isArray(posts)
      ? <Failure name="drafts" retry={retry} /> : !posts.length ? <Notice>This run produced no drafts.</Notice>
      : <div className="drafts">{posts.map((post, index) => <Preview key={`${post.platform}-${index}`} post={post} />)}</div>}
  </section>;
}

export default function ContentCreator() {
  const [page, setPage] = useState(0), [selected, setSelected] = useState(null);
  const [response, retry] = useResource(`/api/tasks?job_type=content-creator&status=completed&limit=${SIZE + 1}&offset=${page * SIZE}`);
  const tasks = response?.data?.tasks;
  const entries = Array.isArray(tasks) ? tasks.slice(0, SIZE) : [];
  const active = entries.find(t => t.id === selected) || entries[0];
  function move(delta) { setSelected(null); setPage(n => n + delta); }
  return <>
    <Intro kicker="Workspace / Jobs" title="Content creator">Queue a new task or browse the drafts, media, and sources from completed runs.</Intro>
    <TaskForm />
    <div className="archive"><section className="panel"><div className="panel-head"><div><p className="eyebrow">Archive</p><h2>Run history</h2></div></div>
      {!response ? <Notice>Loading history…</Notice> : !Array.isArray(tasks) ? <Failure name="history" retry={retry} />
        : entries.length ? <ul className="history">{entries.map(t => <li key={t.id}><button aria-pressed={t.id === active.id} onClick={() => setSelected(t.id)}>
          <span className="eyebrow">Task #{t.id}</span><strong>{t.prompt}</strong><Time value={t.finished_at || t.created_at} />
        </button></li>)}</ul> : <Notice>No completed runs on this page.</Notice>}
      <div className="pager"><button disabled={!page} onClick={() => move(-1)}>Previous</button>
        <span className="meta">Page {page + 1}</span><button disabled={!(tasks?.length > SIZE)} onClick={() => move(1)}>Next</button></div>
    </section>
    {active ? <Detail key={active.id} task={active} /> : <section className="panel placeholder"><h2>Draft preview</h2><p>Select a completed run to see its posts.</p></section>}
    </div>
  </>;
}
