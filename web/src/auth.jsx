import React, { useEffect, useState } from 'react';
import { Camera, LockKeyhole } from 'lucide-react';

export default function Auth({ children }) {
  const [session, setSession] = useState(null);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function checkSession() {
    setError('');
    try {
      const response = await fetch('/api/auth/session', { cache: 'no-store' });
      if (!response.ok) throw new Error();
      setSession(await response.json());
    } catch {
      setError('اتصال به برنامه برقرار نشد.');
    }
  }

  useEffect(() => { void checkSession(); }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const response = await fetch('/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      if (response.status === 401) {
        setError('گذرواژه نادرست است.');
        return;
      }
      if (!response.ok) throw new Error();
      setPassword('');
      setSession({ authenticated: true, configured: true });
    } catch {
      setError('ورود انجام نشد. دوباره تلاش کن.');
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setError('');
    try {
      const response = await fetch('/api/auth/logout', { method: 'POST' });
      if (!response.ok) throw new Error();
      setSession({ authenticated: false, configured: true });
    } catch {
      setError('خروج انجام نشد. دوباره تلاش کن.');
    }
  }

  if (session?.authenticated) return <>
    {error && <p className="auth-notice error" role="alert">{error}</p>}
    {children(logout)}
  </>;

  return <main className="auth-page">
    <section className="panel auth-panel" aria-labelledby="auth-title">
      <div className="brand">
        <span className="brand-icon" aria-hidden="true"><Camera size={23} /></span>
        <span><strong>استودیو آگهی</strong><small dir="ltr">AI Listing Studio</small></span>
      </div>
      <h1 id="auth-title">ورود به استودیو</h1>
      {session?.configured ? <form onSubmit={submit}>
        <label htmlFor="studio-password">گذرواژه</label>
        <input id="studio-password" type="password" autoComplete="current-password"
          maxLength={256} required value={password} onChange={event => setPassword(event.target.value)} />
        <button className="button primary full" disabled={busy}>
          <LockKeyhole size={17} aria-hidden="true" />
          {busy ? 'در حال ورود…' : 'ورود'}
        </button>
      </form> : session ? <p>ابتدا گذرواژه را با <code dir="ltr">STUDIO_PASSWORD</code> در تنظیمات اجرا مشخص کن.</p>
        : !error && <p role="status">در حال بررسی نشست…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!session && error && <button type="button" className="button outline full" onClick={checkSession}>تلاش دوباره</button>}
    </section>
  </main>;
}
