import { useEffect, useState } from "react";
import { Admin } from "./Admin";
import { api, ApiError, setCsrfToken } from "./api";
import { AuthScreen } from "./Auth";
import type { User } from "./types";
import { Workspace } from "./Workspace";

type AuthState = "loading" | "login" | "mfa_enroll" | "mfa_verify" | "otp_verify" | "authenticated";

export function App() {
  const [state, setState] = useState<AuthState>("loading");
  const [user, setUser] = useState<User | null>(null);
  const [otpInfo, setOtpInfo] = useState<{ channel: string; destination: string } | null>(null);
  const [tab, setTab] = useState<"operate" | "admin">("operate");

  useEffect(() => {
    api("GET", "/api/auth/me")
      .then((me) => {
        if (me.state === "authenticated") {
          setCsrfToken(me.csrf_token);
          setUser(me.user);
        }
        if (me.state === "otp_verify") setOtpInfo({ channel: me.channel, destination: me.destination });
        setState(me.state);
      })
      .catch(() => setState("login"));
  }, []);

  // Any 401 from a protected call means the session ended (idle timeout, revocation).
  function onApiError(err: unknown) {
    if (err instanceof ApiError && err.status === 401) {
      setUser(null);
      setState("login");
    }
  }

  if (state === "loading") return <p className="muted center">Loading…</p>;
  if (state !== "authenticated" || !user) {
    return <AuthScreen initial={state === "authenticated" ? "login" : state} initialOtp={otpInfo}
      onAuthenticated={(u) => { setUser(u); setState("authenticated"); }} />;
  }
  const isAdmin = user.role === "administrator";
  return (
    <div className="shell">
      <header>
        <strong>Emergency Alert Simulation</strong>
        <span className="badge test">TEST / EXERCISE ONLY</span>
        <nav>
          <button className={tab === "operate" ? "tab on" : "tab"} onClick={() => setTab("operate")}>Operate</button>
          {isAdmin && <button className={tab === "admin" ? "tab on" : "tab"} onClick={() => setTab("admin")}>Administration</button>}
        </nav>
        <span className="who">{user.username} · {user.role}</span>
        <button onClick={() => api("POST", "/api/auth/logout").finally(() => { setUser(null); setState("login"); })}>Sign out</button>
      </header>
      {tab === "operate" ? <Workspace onApiError={onApiError} /> : <Admin onApiError={onApiError} />}
    </div>
  );
}
