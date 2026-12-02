"use client";

import { useCallback, useEffect, useState } from "react";

const clock = value => value ? new Date(value).toLocaleTimeString() : "—";

function Device({ name, connection, status }) {
  return <article className="device">
    <div><h2>{name}</h2><p>{connection}</p></div>
    <span className={status.online ? "online" : "offline"}>{status.online ? "Online" : "Offline"}</span>
    <small>Last seen {clock(status.lastSeen)}</small>
  </article>;
}

export default function Dashboard() {
  const [username, setUsername] = useState("");
  const [checking, setChecking] = useState(true);
  const [showCamera, setShowCamera] = useState(false);
  const [password, setPassword] = useState("");
  const [signedIn, setSignedIn] = useState(false);
  const [status, setStatus] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const request = useCallback(async (path, method = "GET", data) => {
    const response = await fetch(`/api/${path}`, {
      method, cache: "no-store",
      headers: { "X-ORBI-Client": "dashboard", "Content-Type": "application/json" },
      body: data && JSON.stringify(data),
    });
    const body = await response.json();
    if (!response.ok) {
      const failure = new Error(body.error ?? "Request failed");
      failure.status = response.status;
      throw failure;
    }
    return body;
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function refresh() {
      try {
        const updated = await request("status");
        if (!cancelled) { setStatus(updated); setSignedIn(true); setError(""); }
      } catch (failure) {
        if (cancelled) return;
        if (failure.status === 401) {
          setSignedIn(false); setStatus(null); setShowCamera(false);
        } else {
          setError(failure.message);
        }
      } finally {
        if (!cancelled) setChecking(false);
      }
    }
    refresh();
    const timer = signedIn ? setInterval(refresh, 3000) : undefined;
    return () => { cancelled = true; clearInterval(timer); };
  }, [signedIn, request]);

  async function signIn(event) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await request("session", "POST", { username, password });
      setSignedIn(true);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setPassword("");
      setBusy(false);
    }
  }

  async function signOut() {
    setBusy(true);
    try {
      await request("session/logout", "POST");
      setSignedIn(false); setStatus(null); setShowCamera(false); setError("");
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function sendPing() {
    setBusy(true);
    setError("");
    try {
      await request("commands", "POST");
      setStatus(await request("status"));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <main>
    <header><div className="brand">ORBI</div>{signedIn &&
      <button className="quiet" disabled={busy} onClick={signOut}>Sign out</button>}</header>
    <h1>{signedIn ? "Device dashboard" : "Team sign-in"}</h1>
    {checking ? <p>Checking your session…</p> : !signedIn ? <form onSubmit={signIn}>
      <label htmlFor="username">Username</label>
      <input id="username" autoComplete="username" required value={username}
        onChange={event => setUsername(event.target.value)} />
      <label htmlFor="password">Password</label>
      <input id="password" type="password" autoComplete="current-password" required value={password}
        onChange={event => setPassword(event.target.value)} />
      <button disabled={busy}>Sign in</button>
    </form> : <>
      {status && <section className="devices" aria-label="Device status">
        <Device name="Raspberry Pi" connection="Cloud connection" status={status.pi} />
        <Device name="ESP32" connection="USB serial via Raspberry Pi" status={status.esp32} />
      </section>}
      <section className="commands" aria-labelledby="vision-heading">
        <div className="section-title"><h2 id="vision-heading">Live camera</h2>
          <button onClick={() => setShowCamera(value => !value)}>
            {showCamera ? "Close preview" : "Show preview"}
          </button></div>
        {showCamera && <iframe className="camera-preview" title="Private ORBI camera"
          src="http://localhost:8081" sandbox="" />}
        <p>Start the Pi viewer and SSH tunnel on this computer to see the camera and gesture overlays.</p>
        <a href="http://localhost:8081" target="_blank" rel="noopener noreferrer">Open viewer in a new tab</a>
      </section>
      {status && <section className="commands">
        <div className="section-title"><h2>Connection test</h2>
          <button disabled={busy || !status.esp32.online} onClick={sendPing}>Ping ESP32</button></div>
        {status.commands.length ? <ul>{status.commands.map(command => <li key={command.id}>
          <span>ESP32 ping <small>{clock(command.createdAt)}</small></span><span>{command.status}</span>
        </li>)}</ul> : <p>Test results will appear here.</p>}
      </section>}
    </>}
    {error && <p className="error" role="alert">{error}</p>}
  </main>;
}
