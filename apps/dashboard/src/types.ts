export type Point = [number, number];

export interface User {
  id: string;
  username: string;
  role: "operator" | "administrator";
  permissions: string[];
}

export interface Issue {
  field: string;
  code: string;
  message: string;
}

export interface AlertSummary {
  id: string;
  identifier: string;
  status: "draft" | "valid" | "rejected" | "expired";
  event: string;
  severity: string;
  headline: string;
  expires: string | null;
  issues: Issue[];
}

export interface Scenario {
  id: string;
  name: string;
  cells: { id: string; polygon: Point[]; available: boolean }[];
  receivers: { id: string; kind: string; cell_id: string; position: Point | null }[];
}

export interface Preview {
  selected_cells: string[];
  operational_cells: string[];
  channels: Record<string, { eligible: string[]; missed_by_outage: string[] }>;
  metrics: Record<string, any>;
  sms: null | {
    mode: string;
    real_available: boolean;
    real_unavailable_reason: string | null;
    body: string;
    length: number;
    shortened: boolean;
    recipients: { label: string; recipient: string; receiver_id: string; eligible: boolean }[];
  };
  billboard: null | { text: string; shortened: boolean; replaced_characters: boolean };
  warnings: { channel: string | null; code: string }[];
}

export interface RunStatus {
  run: {
    run_id: string;
    alert_identifier: string;
    state: string;
    summary: string | null;
    sms_mode: string;
    channels: string[];
    disabled_cells: string[];
    selected_cells: string[] | null;
    operational_cells: string[] | null;
    metrics: Record<string, any> | null;
    expires_at: string;
    started_at: string | null;
    ended_at: string | null;
  };
  deliveries: { channel: string; target_id: string; state: string; evidence: string | null; error_code: string | null }[];
  sms_jobs: { recipient: string; label: string; mode: string; state: string; provider_message_id: string | null; error_code: string | null; needs_review: boolean }[];
  events: { sequence: number; at: string; source: string; channel: string | null; receiver_id: string | null; event_type: string; status: string; error_code: string | null; duration_ms: number | null }[];
}

export const CHANNELS: { id: string; label: string }[] = [
  { id: "virtual_mobile", label: "Virtual mobile receivers" },
  { id: "mobile_app", label: "Phone app (Wi-Fi)" },
  { id: "billboard", label: "Billboard" },
  { id: "tv", label: "TV overlay" },
  { id: "radio", label: "Radio interruption" },
  { id: "sms", label: "SMS to test phone" },
];
