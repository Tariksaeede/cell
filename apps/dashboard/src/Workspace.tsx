import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";
import { MapView } from "./MapView";
import { RunPanel } from "./RunPanel";
import type { AlertSummary, Issue, Point, Preview, RunStatus, Scenario } from "./types";

const EMPTY_FORM = {
  event: "Flood exercise", urgency: "Immediate", severity: "Severe", certainty: "Observed",
  headline: "TEST Flood warning", description: "Classroom simulation only.",
  instruction: "Move to the designated safe area.", area_description: "Synthetic sector A", valid_minutes: 10,
};

export function Workspace({ onApiError }: { onApiError: (e: unknown) => void }) {
  const [scenario, setScenario] = useState<Scenario | null>(null);
  const [scenarioError, setScenarioError] = useState("");
  const [alerts, setAlerts] = useState<AlertSummary[]>([]);
  const [selectedAlert, setSelectedAlert] = useState<string | null>(null);
  const [alertPolygon, setAlertPolygon] = useState<Point[] | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [draft, setDraft] = useState<Point[] | null>(null);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [formError, setFormError] = useState("");
  const [highlight, setHighlight] = useState<{ selected: string[]; operational: string[]; disabled: string[]; eligible: string[] }>(
    { selected: [], operational: [], disabled: [], eligible: [] });

  const loadAlerts = useCallback(() => {
    api("GET", "/api/alerts").then((r) => setAlerts(r.alerts)).catch(onApiError);
  }, [onApiError]);

  useEffect(() => {
    loadAlerts();
    api("GET", "/api/scenario").then(setScenario).catch((e: ApiError) => { setScenarioError(e.message); onApiError(e); });
  }, [loadAlerts, onApiError]);

  useEffect(() => {
    setAlertPolygon(null);
    if (selectedAlert) {
      api("GET", `/api/alerts/${selectedAlert}`).then((a) => setAlertPolygon(a.input.polygon)).catch(onApiError);
    }
  }, [selectedAlert, onApiError]);

  async function createAlert(event: FormEvent) {
    event.preventDefault();
    setIssues([]);
    setFormError("");
    if (!draft) {
      setFormError("Draw the target area on the map first.");
      return;
    }
    try {
      const created = await api("POST", "/api/alerts", { ...form, polygon: draft });
      setDraft(null);
      setSelectedAlert(created.id);
    } catch (err) {
      const e = err as ApiError;
      if (e.status === 422 && e.body?.issues) setIssues(e.body.issues);
      else setFormError(e.message);
      onApiError(e);
    }
    loadAlerts();
  }

  const showPreview = useCallback((p: Preview | null, disabled: string[]) => {
    setHighlight(p ? {
      selected: p.selected_cells, operational: p.operational_cells, disabled,
      eligible: Object.values(p.channels).flatMap((c) => c.eligible),
    } : { selected: [], operational: [], disabled, eligible: [] });
  }, []);

  const showRun = useCallback((s: RunStatus | null) => {
    if (!s) return;
    setHighlight({
      selected: s.run.selected_cells ?? [], operational: s.run.operational_cells ?? [], disabled: s.run.disabled_cells,
      eligible: s.deliveries.filter((d) => d.state !== "skipped").map((d) => d.target_id),
    });
  }, []);

  const field = (name: keyof typeof EMPTY_FORM) => ({
    value: form[name] as any,
    onChange: (e: any) => setForm({ ...form, [name]: name === "valid_minutes" ? Number(e.target.value) : e.target.value }),
  });
  const issueFor = (name: string) => issues.filter((i) => i.field === name).map((i) => <span key={i.code} className="error small">{i.message}</span>);

  return (
    <main className="workspace">
      <section className="panel">
        <h2>New test warning</h2>
        <form onSubmit={createAlert} className="grid-form">
          <label>Event<input {...field("event")} />{issueFor("event")}</label>
          <div className="row3">
            <label>Urgency<select {...field("urgency")}>{["Immediate", "Expected", "Future", "Past", "Unknown"].map((v) => <option key={v}>{v}</option>)}</select></label>
            <label>Severity<select {...field("severity")}>{["Extreme", "Severe", "Moderate", "Minor", "Unknown"].map((v) => <option key={v}>{v}</option>)}</select></label>
            <label>Certainty<select {...field("certainty")}>{["Observed", "Likely", "Possible", "Unlikely", "Unknown"].map((v) => <option key={v}>{v}</option>)}</select></label>
          </div>
          <label>Headline<input {...field("headline")} />{issueFor("headline")}</label>
          <label>Instruction<textarea rows={2} {...field("instruction")} />{issueFor("instruction")}</label>
          <label>Description (optional)<textarea rows={2} {...field("description")} />{issueFor("description")}</label>
          <div className="row3">
            <label className="span2">Area name<input {...field("area_description")} />{issueFor("area_description")}</label>
            <label>Valid for (min)<input type="number" min={1} max={1440} {...field("valid_minutes")} />{issueFor("expires")}</label>
          </div>
          <p className="muted small">
            Target area: {draft ? `${draft[0][0]},${draft[0][1]} to ${draft[2][0]},${draft[2][1]} m` : "drag a rectangle on the map"}
            {issueFor("polygon")}{issueFor("xml")}
          </p>
          {formError && <p className="error">{formError}</p>}
          <button className="primary">Validate and save</button>
        </form>

        <h2>Alert history</h2>
        <ul className="list">
          {alerts.length === 0 && <li className="muted">No alerts yet.</li>}
          {alerts.map((a) => (
            <li key={a.id}>
              <button className={a.id === selectedAlert ? "item on" : "item"} onClick={() => { setSelectedAlert(a.id); setDraft(null); }}>
                <span className={`badge ${a.status}`}>{a.status}</span>
                <span className="grow"><strong>{a.identifier}</strong><br /><span className="muted small">{a.event} · {a.severity}</span></span>
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section className="panel map-panel">
        <h2>Simulated coverage {scenario && <span className="muted small">· {scenario.name}</span>}</h2>
        {scenarioError && <p className="error">Topology unavailable: {scenarioError}</p>}
        {scenario && (
          <MapView scenario={scenario} target={draft ?? alertPolygon} drawing={true} onDraw={(p) => { setDraft(p); setSelectedAlert(null); }}
            selected={highlight.selected} operational={highlight.operational} disabled={highlight.disabled} eligible={highlight.eligible} />
        )}
        <p className="legend">
          <span className="swatch operational" /> selected and operational
          <span className="swatch outage" /> outage
          <span className="swatch target" /> target area
          <span className="swatch hit" /> eligible receiver
        </p>
        <p className="muted small">Cells and receivers are synthetic. This is a simulation rule, not knowledge of real carrier cells.</p>
      </section>

      <RunPanel alert={alerts.find((a) => a.id === selectedAlert) ?? null} scenario={scenario} onApiError={onApiError}
        onPreview={showPreview} onStatus={showRun} />
    </main>
  );
}
