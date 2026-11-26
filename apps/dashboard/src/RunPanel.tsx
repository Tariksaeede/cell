import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import type { AlertSummary, Preview, RunStatus, Scenario } from "./types";
import { CHANNELS } from "./types";

interface Props {
  alert: AlertSummary | null;
  scenario: Scenario | null;
  onApiError: (e: unknown) => void;
  onPreview: (p: Preview | null, disabled: string[]) => void;
  onStatus: (s: RunStatus | null) => void;
}

const ACTIVE = ["accepted", "running"];

export function RunPanel({ alert, scenario, onApiError, onPreview, onStatus }: Props) {
  const [channels, setChannels] = useState<string[]>(CHANNELS.map((c) => c.id));
  const [disabled, setDisabled] = useState<string[]>([]);
  const [smsMode, setSmsMode] = useState<"mock" | "real">("mock");
  const [confirmReal, setConfirmReal] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const [status, setStatus] = useState<{ status: RunStatus | null; stale: boolean; dispatch_state: string } | null>(null);
  // One key per intended run: a retry after a network failure reuses it and therefore the run ID.
  const idempotencyKey = useRef<string>(crypto.randomUUID());

  const request = { alert_id: alert?.id, channels, sms_mode: smsMode, disabled_cells: disabled };

  // Any change to the planned run invalidates the preview and the real-SMS confirmation.
  useEffect(() => {
    setPreview(null);
    setConfirmReal(false);
    idempotencyKey.current = crypto.randomUUID();
    onPreview(null, disabled);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [alert?.id, channels.join(), smsMode, disabled.join()]);

  // After a page refresh, pick up the most recent accepted run again. Reading it has no side effects.
  useEffect(() => {
    api("GET", "/api/runs")
      .then((r) => {
        const latest = r.runs.find((x: any) => x.dispatch_state === "accepted");
        if (latest) setRunId((current) => current ?? latest.run_id);
      })
      .catch(onApiError);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Status polling reads only; it never causes outputs or SMS.
  useEffect(() => {
    if (!runId) return;
    let stop = false;
    async function poll() {
      try {
        const result = await api("GET", `/api/runs/${runId}`);
        if (stop) return;
        setStatus(result);
        onStatus(result.status);
      } catch (err) {
        onApiError(err);
      }
    }
    poll();
    const timer = setInterval(poll, 1000);
    return () => { stop = true; clearInterval(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  async function doPreview() {
    setError("");
    try {
      const p = await api<Preview>("POST", "/api/runs/preview", request);
      setPreview(p);
      onPreview(p, disabled);
    } catch (err) {
      setError((err as ApiError).message);
      onApiError(err);
    }
  }

  async function launch() {
    setError("");
    try {
      const result = await api("POST", "/api/runs", { ...request, confirm_real_sms: confirmReal },
        { "Idempotency-Key": idempotencyKey.current });
      setRunId(result.run_id);
      idempotencyKey.current = crypto.randomUUID();
      setPreview(null);
    } catch (err) {
      const e = err as ApiError;
      setError(e.code === "run_active" ? "Another run is active. Stop it or wait for it to expire." : e.message);
      onApiError(e);
    }
  }

  const toggle = (list: string[], set: (v: string[]) => void, id: string) =>
    set(list.includes(id) ? list.filter((x) => x !== id) : [...list, id]);
  const run = status?.status?.run;
  const running = !!run && ACTIVE.includes(run.state);
  const smsSelected = channels.includes("sms");
  const realBlocked = smsMode === "real" && smsSelected && (!preview?.sms?.real_available || !confirmReal);

  return (
    <section className="panel">
      <h2>Run</h2>
      {!alert && <p className="muted">Select a validated alert from the history to plan a run.</p>}
      {alert && alert.status !== "valid" && <p className="error">This alert is {alert.status} and cannot start a run.</p>}
      {alert && alert.status === "valid" && (
        <>
          <p><strong>{alert.identifier}</strong> <span className="muted small">· {alert.headline}</span></p>
          <fieldset>
            <legend>Output channels</legend>
            {CHANNELS.map((c) => (
              <label key={c.id} className="check"><input type="checkbox" checked={channels.includes(c.id)} onChange={() => toggle(channels, setChannels, c.id)} />{c.label}</label>
            ))}
          </fieldset>
          <fieldset>
            <legend>Simulated cell outages for this run</legend>
            <div className="chips">
              {scenario?.cells.map((c) => (
                <label key={c.id} className="check"><input type="checkbox" checked={disabled.includes(c.id)} onChange={() => toggle(disabled, setDisabled, c.id)} />{c.id}</label>
              ))}
            </div>
          </fieldset>
          {smsSelected && (
            <fieldset>
              <legend>SMS mode</legend>
              <label className="check"><input type="radio" checked={smsMode === "mock"} onChange={() => setSmsMode("mock")} />Mock (no message leaves this lab)</label>
              <label className="check"><input type="radio" checked={smsMode === "real"} onChange={() => setSmsMode("real")} />Real SMS to the allowlisted test phone</label>
            </fieldset>
          )}
          <button onClick={doPreview}>Preview</button>

          {preview && (
            <div className="preview">
              <p>Selected cells: <strong>{preview.selected_cells.join(", ") || "none"}</strong>
                {preview.selected_cells.length !== preview.operational_cells.length && <> · operational: <strong>{preview.operational_cells.join(", ") || "none"}</strong></>}</p>
              <ul className="plain">
                {Object.entries(preview.channels).map(([channel, c]) => (
                  <li key={channel}>{channel}: {c.eligible.length} eligible{c.missed_by_outage.length > 0 && `, ${c.missed_by_outage.length} missed by outage`}</li>
                ))}
              </ul>
              {preview.sms && (
                <div className={preview.sms.mode === "real" ? "sms real" : "sms"}>
                  <p><span className={`badge ${preview.sms.mode === "real" ? "rejected" : "valid"}`}>{preview.sms.mode === "real" ? "REAL SMS" : "MOCK SMS"}</span>
                    {" "}to {preview.sms.recipients.filter((r) => r.eligible).map((r) => `${r.recipient} (cell ${r.cell_id})`).join(", ") || "no eligible recipient"}
                    {preview.sms.mode === "real" && preview.sms.dispatcher && <span className="muted small"> via {preview.sms.dispatcher.replace(/_/g, " ")}</span>}</p>
                  <pre>{preview.sms.body}</pre>
                  <p className="muted small">
                    {preview.sms.length} characters · {preview.sms.encoding.encoding} · {preview.sms.encoding.segments} SMS part{preview.sms.encoding.segments === 1 ? "" : "s"} (estimate)
                    {preview.sms.transliterated && " · Turkish letters transliterated"}
                    {preview.sms.shortened && " · instruction was shortened"}
                  </p>
                  {preview.sms.recipients.filter((r) => !r.eligible).length > 0 && (
                    <p className="muted small">Not messaged: {preview.sms.recipients.filter((r) => !r.eligible)
                      .map((r) => `${r.recipient} (cell ${r.cell_id}: ${r.reason.replace(/_/g, " ")})`).join(", ")}</p>
                  )}
                  {preview.sms.mode === "real" && !preview.sms.real_available && <p className="error">Real SMS is unavailable: {preview.sms.real_unavailable_reason}</p>}
                  {preview.sms.mode === "real" && preview.sms.real_available && (
                    <label className="check"><input type="checkbox" checked={confirmReal} onChange={(e) => setConfirmReal(e.target.checked)} />
                      I confirm sending this real SMS for this run. A submitted SMS cannot be recalled.</label>
                  )}
                </div>
              )}
              {preview.warnings.length > 0 && (
                <ul className="warnings">{preview.warnings.map((w, i) => <li key={i}>{w.channel ?? "run"}: {w.code.replace(/_/g, " ")}</li>)}</ul>
              )}
              <button className="primary" disabled={realBlocked} onClick={launch}>Start run</button>
            </div>
          )}
        </>
      )}
      {error && <p className="error" role="alert">{error}</p>}

      {runId && status && (
        <div className="run-status">
          <h2>Run status</h2>
          {status.dispatch_state !== "accepted" && <p className="error">Dispatch: {status.dispatch_state}</p>}
          {status.stale && <p className="error">Computer 2 is not reachable. Showing the last known status.</p>}
          {run && (
            <>
              <p><span className={`badge ${running ? "valid" : "expired"}`}>{run.summary ?? run.state}</span> {run.alert_identifier}
                <span className="muted small"> · expires {run.expires_at.slice(11, 19)} UTC · SMS {run.sms_mode}</span></p>
              {running && <button onClick={() => api("POST", `/api/runs/${runId}/stop`).catch((e) => { setError(e.message); onApiError(e); })}>Stop run (local)</button>}
              {run.metrics && (
                <p className="small">Target coverage {fmt(run.metrics.target_area_coverage)} · receiver reach {fmt(run.metrics.receiver_reach)} · outside-target fraction {fmt(run.metrics.outside_target_fraction)}</p>
              )}
              <table>
                <thead><tr><th>Channel</th><th>Target</th><th>State</th><th>Evidence</th></tr></thead>
                <tbody>
                  {status.status!.deliveries.map((d) => (
                    <tr key={d.channel + d.target_id}>
                      <td>{d.channel}</td><td>{d.channel === "sms" ? "recipient" : d.target_id}</td>
                      <td><span className={`state ${d.state}`}>{d.state}</span>{d.error_code && <span className="muted small"> {d.error_code.replace(/_/g, " ")}</span>}</td>
                      <td className="small">{d.evidence?.replace(/_/g, " ") ?? (["attempted", "pending"].includes(d.state) ? "none yet" : "—")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {status.status!.sms_jobs.map((j) => (
                <SmsJobLine key={j.job_id} runId={runId} job={j} onApiError={onApiError} />
              ))}
              <details>
                <summary>Event log ({status.status!.events.length})</summary>
                <ol className="events">
                  {status.status!.events.map((e) => (
                    <li key={e.sequence}><code>{e.at.slice(11, 23)}</code> {e.event_type} {e.receiver_id ?? ""} <span className="muted">{e.status}{e.error_code ? ` · ${e.error_code}` : ""}{e.duration_ms != null ? ` · ${e.duration_ms} ms` : ""}</span></li>
                  ))}
                </ol>
              </details>
            </>
          )}
        </div>
      )}
    </section>
  );
}

// [EN] One SMS job, with manual observation for real messages (strongest SMS evidence).
// [TR] Tek SMS işi; gerçek mesajlar için elle gözlem kaydı (en güçlü SMS kanıtı).
function SmsJobLine({ runId, job, onApiError }: { runId: string; job: RunStatus["sms_jobs"][number]; onApiError: (e: unknown) => void }) {
  const [time, setTime] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const submitted = !["pending", "submitting", "failed", "canceled-before-submit", "mock"].includes(job.state);
  async function record() {
    setError("");
    // The operator types local time HH:MM:SS; convert to UTC on today's date.
    const [h, m, s] = time.split(":").map(Number);
    const local = new Date();
    local.setHours(h, m, s || 0, 0);
    try {
      await api("POST", `/api/runs/${runId}/sms-jobs/${job.job_id}/observation`,
        { observed_at: local.toISOString().replace(/\.\d{3}Z$/, "Z"), note });
    } catch (err) {
      setError((err as ApiError).message);
      onApiError(err);
    }
  }
  return (
    <div className="small sms-job">
      <p>SMS to {job.recipient} (cell {job.cell_id}): <strong>{job.state}</strong> ({job.mode}{job.dispatcher && job.mode === "real" ? `, ${job.dispatcher.replace(/_/g, " ")}` : ""})
        {job.raw_status && job.mode === "real" && <span className="muted"> · gateway says “{job.raw_status}”</span>}
        {job.needs_review && " · needs operator review; not resent automatically"}</p>
      {job.mode === "real" && job.observed_at && <p>Seen on the phone at {new Date(job.observed_at).toLocaleTimeString()} {job.observation_note && `· ${job.observation_note}`}</p>}
      {job.mode === "real" && !job.observed_at && submitted && (
        <div className="observe">
          <span className="muted">Gateway status is not proof of receipt. When the SMS appears on the phone, record it:</span>
          <input type="time" step={1} value={time} onChange={(e) => setTime(e.target.value)} aria-label="Time seen on the phone" />
          <input placeholder="Note (which phone, what it showed)" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} />
          <button disabled={!time} onClick={record}>Record observation</button>
          {error && <span className="error">{error}</span>}
        </div>
      )}
    </div>
  );
}

function fmt(value: number | null | undefined): string {
  return value == null ? "n/a" : `${Math.round(value * 100)}%`;
}
