import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";

export function Admin({ onApiError }: { onApiError: (e: unknown) => void }) {
  const [users, setUsers] = useState<any[]>([]);
  const [recipients, setRecipients] = useState<any[]>([]);
  const [realBlock, setRealBlock] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [newUser, setNewUser] = useState({ username: "", password: "", role: "operator" });
  const [newRecipient, setNewRecipient] = useState({ label: "", phone_e164: "", receiver_id: "PHONE-1", consent_confirmed: false });

  const load = useCallback(() => {
    api("GET", "/api/admin/users").then((r) => setUsers(r.users)).catch(onApiError);
    api("GET", "/api/admin/test-recipients")
      .then((r) => { setRecipients(r.recipients); setRealBlock(r.real_sms_block); })
      .catch((e: ApiError) => { setMessage(e.message); onApiError(e); });
  }, [onApiError]);
  useEffect(load, [load]);

  async function act(action: () => Promise<unknown>) {
    setMessage("");
    try {
      await action();
    } catch (err) {
      setMessage((err as ApiError).message);
      onApiError(err);
    }
    load();
  }

  return (
    <main className="workspace admin">
      <section className="panel">
        <h2>Accounts</h2>
        <p className="muted small">There is no public sign-up. Every account enrolls its own authenticator at first login.</p>
        <table>
          <thead><tr><th>User</th><th>Role</th><th>2FA</th><th></th></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.username}</td><td>{u.role}</td><td>{u.mfa ? "enrolled" : "pending"}</td>
                <td><button onClick={() => act(() => api("PATCH", `/api/admin/users/${u.id}`, { disabled: !u.disabled }))}>{u.disabled ? "Enable" : "Disable"}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
        <form className="grid-form" onSubmit={(e: FormEvent) => { e.preventDefault(); act(() => api("POST", "/api/admin/users", newUser)).then(() => setNewUser({ username: "", password: "", role: "operator" })); }}>
          <h3>Add account</h3>
          <label>Username<input value={newUser.username} onChange={(e) => setNewUser({ ...newUser, username: e.target.value })} required /></label>
          <label>Initial password (12+ characters)<input type="password" value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} autoComplete="new-password" required /></label>
          <label>Role<select value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}><option>operator</option><option>administrator</option></select></label>
          <button className="primary">Create</button>
        </form>
      </section>

      <section className="panel">
        <h2>SMS test recipients</h2>
        <p className="muted small">Only consenting test phones. Numbers are stored on Computer 2 and shown masked here.</p>
        <p className="small">Real SMS: {realBlock ? <span className="error">unavailable ({realBlock.replace(/_/g, " ")})</span> : "available for explicitly confirmed runs"}</p>
        <table>
          <thead><tr><th>Label</th><th>Number</th><th>Simulated phone</th><th></th></tr></thead>
          <tbody>
            {recipients.filter((r) => r.enabled).map((r) => (
              <tr key={r.id}><td>{r.label}</td><td>{r.recipient}</td><td>{r.receiver_id}</td>
                <td><button onClick={() => act(() => api("DELETE", `/api/admin/test-recipients/${r.id}`))}>Remove</button></td></tr>
            ))}
          </tbody>
        </table>
        <form className="grid-form" onSubmit={(e: FormEvent) => { e.preventDefault(); act(() => api("POST", "/api/admin/test-recipients", newRecipient)).then(() => setNewRecipient({ label: "", phone_e164: "", receiver_id: "PHONE-1", consent_confirmed: false })); }}>
          <h3>Add recipient</h3>
          <label>Label<input value={newRecipient.label} onChange={(e) => setNewRecipient({ ...newRecipient, label: e.target.value })} required /></label>
          <label>Phone number (international format, +90…)<input value={newRecipient.phone_e164} onChange={(e) => setNewRecipient({ ...newRecipient, phone_e164: e.target.value })} required /></label>
          <label className="check"><input type="checkbox" checked={newRecipient.consent_confirmed} onChange={(e) => setNewRecipient({ ...newRecipient, consent_confirmed: e.target.checked })} />The owner of this phone agreed to receive test messages</label>
          <button className="primary">Add</button>
        </form>
        {message && <p className="error" role="alert">{message}</p>}
      </section>
    </main>
  );
}
