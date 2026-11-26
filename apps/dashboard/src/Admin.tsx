// [EN] Administrator page: accounts (with the contact used for login codes), SMS test
//      recipients mapped to simulated cells, and a connectivity check of the SMS gateway.
// [TR] Yönetici sayfası: hesaplar (giriş kodları için iletişim bilgisiyle), simüle
//      hücrelere bağlı SMS test alıcıları ve SMS ağ geçidi bağlantı kontrolü.
import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";

const EMPTY_USER = { username: "", password: "", role: "operator", email: "", phone_e164: "" };
const EMPTY_RECIPIENT = { label: "", phone_e164: "", cell_id: "", consent_confirmed: false };

export function Admin({ onApiError }: { onApiError: (e: unknown) => void }) {
  const [users, setUsers] = useState<any[]>([]);
  const [mfaMethod, setMfaMethod] = useState("totp");
  const [recipients, setRecipients] = useState<any[]>([]);
  const [smsInfo, setSmsInfo] = useState<{ real_sms_block: string | null; dispatcher: string; real_enabled: boolean } | null>(null);
  const [cells, setCells] = useState<string[]>([]);
  const [message, setMessage] = useState("");
  const [check, setCheck] = useState<any>(null);
  const [newUser, setNewUser] = useState(EMPTY_USER);
  const [newRecipient, setNewRecipient] = useState(EMPTY_RECIPIENT);

  const load = useCallback(() => {
    api("GET", "/api/admin/users").then((r) => { setUsers(r.users); setMfaMethod(r.mfa_method); }).catch(onApiError);
    api("GET", "/api/admin/test-recipients")
      .then((r) => { setRecipients(r.recipients); setSmsInfo(r); })
      .catch((e: ApiError) => { setMessage(e.message); onApiError(e); });
  }, [onApiError]);
  useEffect(load, [load]);
  useEffect(() => {
    api("GET", "/api/scenario").then((s) => setCells(s.cells.map((c: any) => c.id))).catch(onApiError);
  }, [onApiError]);

  async function act(action: () => Promise<unknown>): Promise<boolean> {
    setMessage("");
    try {
      await action();
      return true;
    } catch (err) {
      setMessage((err as ApiError).message);
      onApiError(err);
      return false;
    } finally {
      load();
    }
  }

  async function runCheck() {
    setCheck({ running: true });
    try {
      setCheck(await api("GET", "/api/admin/sms-gateway"));
    } catch (err) {
      setCheck({ error: (err as ApiError).message });
      onApiError(err);
    }
  }

  const contactLabel = mfaMethod === "email" ? "email" : mfaMethod === "sms" ? "phone" : null;
  return (
    <main className="workspace admin">
      <section className="panel">
        <h2>Accounts</h2>
        <p className="muted small">
          There is no public sign-up. Second factor: <strong>{mfaMethod}</strong>
          {mfaMethod === "totp" ? " (each account enrolls an authenticator app at first login)."
            : ` (a one-time code is sent to the account's ${contactLabel}).`}
        </p>
        <table>
          <thead><tr><th>User</th><th>Role</th><th>Email</th><th>Phone</th><th></th></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.username}{u.disabled && <span className="muted small"> (disabled)</span>}</td>
                <td>{u.role}</td><td className="small">{u.email ?? "—"}</td><td className="small">{u.phone_e164 ?? "—"}</td>
                <td><button onClick={() => act(() => api("PATCH", `/api/admin/users/${u.id}`, { disabled: !u.disabled }))}>{u.disabled ? "Enable" : "Disable"}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        <form className="grid-form" onSubmit={async (e: FormEvent) => {
          e.preventDefault();
          const body = { ...newUser, email: newUser.email || null, phone_e164: newUser.phone_e164 || null };
          if (await act(() => api("POST", "/api/admin/users", body))) setNewUser(EMPTY_USER);
        }}>
          <h3>Add account</h3>
          <label>Username<input value={newUser.username} onChange={(e) => setNewUser({ ...newUser, username: e.target.value })} required /></label>
          <label>Initial password (12+ characters)<input type="password" value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} autoComplete="new-password" required /></label>
          <label>Role<select value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}><option>operator</option><option>administrator</option></select></label>
          <label>Email{mfaMethod === "email" && " (required for login codes)"}<input type="email" value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} required={mfaMethod === "email"} /></label>
          <label>Phone, international format{mfaMethod === "sms" && " (required for login codes; not the gateway phone)"}<input value={newUser.phone_e164} onChange={(e) => setNewUser({ ...newUser, phone_e164: e.target.value })} placeholder="+90 5xx xxx xx xx" required={mfaMethod === "sms"} /></label>
          <button className="primary">Create</button>
        </form>
      </section>

      <section className="panel">
        <h2>SMS</h2>
        {smsInfo && (
          <p className="small">
            Real-SMS dispatcher: <strong>{smsInfo.dispatcher.replace(/_/g, " ")}</strong> ·
            real SMS {smsInfo.real_sms_block ? <span className="error">unavailable ({smsInfo.real_sms_block.replace(/_/g, " ")})</span> : "available for explicitly confirmed runs"}
          </p>
        )}
        <p><button onClick={runCheck}>Check SMS gateway (sends nothing)</button></p>
        {check && (
          <pre className="small">{check.running ? "Checking…" : JSON.stringify(check, null, 2)}</pre>
        )}

        <h3>Test recipients</h3>
        <p className="muted small">Only consenting test phones. A recipient receives the run's SMS when its simulated cell is selected and operational. Numbers are stored on Computer 2 and shown masked here.</p>
        <table>
          <thead><tr><th>Label</th><th>Number</th><th>Cell</th><th></th></tr></thead>
          <tbody>
            {recipients.filter((r) => r.enabled).map((r) => (
              <tr key={r.id}><td>{r.label}</td><td>{r.recipient}</td><td>{r.cell_id}</td>
                <td><button onClick={() => act(() => api("DELETE", `/api/admin/test-recipients/${r.id}`))}>Remove</button></td></tr>
            ))}
          </tbody>
        </table>
        <form className="grid-form" onSubmit={async (e: FormEvent) => {
          e.preventDefault();
          if (await act(() => api("POST", "/api/admin/test-recipients", newRecipient))) setNewRecipient(EMPTY_RECIPIENT);
        }}>
          <h3>Add recipient</h3>
          <label>Label<input value={newRecipient.label} onChange={(e) => setNewRecipient({ ...newRecipient, label: e.target.value })} required /></label>
          <label>Phone number (international format, +90…)<input value={newRecipient.phone_e164} onChange={(e) => setNewRecipient({ ...newRecipient, phone_e164: e.target.value })} required /></label>
          <label>Simulated cell
            <select value={newRecipient.cell_id} onChange={(e) => setNewRecipient({ ...newRecipient, cell_id: e.target.value })} required>
              <option value="" disabled>Choose a cell</option>
              {cells.map((c) => <option key={c}>{c}</option>)}
            </select>
          </label>
          <label className="check"><input type="checkbox" checked={newRecipient.consent_confirmed} onChange={(e) => setNewRecipient({ ...newRecipient, consent_confirmed: e.target.checked })} />The owner of this phone agreed to receive test messages</label>
          <button className="primary">Add</button>
        </form>
        {message && <p className="error" role="alert">{message}</p>}
      </section>
    </main>
  );
}
