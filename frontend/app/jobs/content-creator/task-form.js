import { useState } from "react";
import { Notice, postJson } from "../../ui";

function taskFrom(form) {
  const fields = new FormData(form);
  const prompt = fields.get("prompt").trim();
  if (!prompt) throw new Error("Enter a prompt before queuing a task.");

  const task = { job_type: "content-creator", prompt };
  const parameters = {};
  const platforms = fields.getAll("platforms");
  if (platforms.length) parameters.platforms = platforms;
  const contentType = fields.get("content_type").trim();
  if (contentType) parameters.content_type = contentType;
  if (Object.keys(parameters).length) task.parameters = parameters;
  const data = fields.get("data").trim();
  if (data) {
    try { task.data = JSON.parse(data); }
    catch { throw new Error("Enter valid JSON in Data, or leave it blank."); }
  }
  return task;
}

export default function TaskForm() {
  const [pending, setPending] = useState(false);
  const [feedback, setFeedback] = useState(null);
  async function submit(event) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    try {
      const task = taskFrom(form);
      setPending(true);
      setFeedback(null);
      const result = await postJson("/api/tasks", task);
      if (result?.id == null) throw new Error("The server did not return a task ID. Check the queue before retrying.");
      form.reset();
      setFeedback({ message: `Task #${result.id} queued for the next worker check.` });
    } catch (error) {
      setFeedback({ error: true, message: error.message });
    } finally { setPending(false); }
  }

  return <section className="panel task-panel">
    <div className="panel-head"><div><p className="eyebrow">Task queue</p><h2>Create a task</h2></div></div>
    <form onSubmit={submit} onChange={() => setFeedback(null)}>
      <fieldset className="task-fields" disabled={pending}>
        <label>Prompt<textarea name="prompt" required rows={3} /></label>
        <fieldset className="platforms"><legend>Platforms (defaults to both)</legend>
          <label><input type="checkbox" name="platforms" value="instagram" /> Instagram</label>
          <label><input type="checkbox" name="platforms" value="facebook" /> Facebook</label>
        </fieldset>
        <label>Content type (optional)<input name="content_type" placeholder="informative" /></label>
        <label>Data (optional JSON)<textarea name="data" rows={2} placeholder={'{"audience":"families"}'} /></label>
        <button type="submit">{pending ? "Queuing…" : "Queue task"}</button>
      </fieldset>
    </form>
    {feedback && <Notice error={feedback.error}>{feedback.message}</Notice>}
  </section>;
}
