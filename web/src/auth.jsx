import React, { useEffect, useState } from 'react';
import { Camera, Eye, EyeOff, LockKeyhole } from 'lucide-react';

export default function Auth({ children }) {
  const [session, setSession] = useState(null);
  const [username, setUsername] = useState('');
  const [previousPassword, setPreviousPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const setup = session?.setupRequired;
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
    if (setup && password !== confirmation) {
      setError('تکرار گذرواژه با گذرواژه یکسان نیست.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const response = await fetch(setup ? '/api/auth/setup' : '/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password, previous_password: previousPassword }),
      });
      if (response.status === 409) {
        await checkSession();
        return;
      }
      if (!response.ok) {
        const result = await response.json();
        if (typeof result.detail === 'string') {
          setError(result.detail);
          return;
        }
        throw new Error();
      }
      setPassword('');
      setConfirmation('');
      setPreviousPassword('');
      setShowPassword(false);
      setSession({ authenticated: true, setupRequired: false });
    } catch {
      setError('اتصال به برنامه برقرار نشد. دوباره تلاش کن.');
    } finally {
      setBusy(false);
    }
  }

  async function logout() {
    setError('');
    try {
      const response = await fetch('/api/auth/logout', { method: 'POST' });
      if (!response.ok) throw new Error();
      setSession({ authenticated: false, setupRequired: false });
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
      <h1 id="auth-title">{setup ? 'ساخت حساب استودیو' : 'ورود به استودیو'}</h1>
      {setup && <p>حساب اصلی استودیو را برای دسترسی به آگهی‌ها بساز.</p>}
      {session ? <form onSubmit={submit}>
        <div>
          <label htmlFor="studio-username">نام کاربری</label>
          <input id="studio-username" autoComplete="username" dir="ltr" required
            pattern={String.raw`[a-zA-Z0-9_.\-]{3,32}`} maxLength={32} value={username}
            onChange={event => setUsername(event.target.value)} />
          {setup && <small>۳ تا ۳۲ کاراکتر انگلیسی شامل حروف، عدد، نقطه، خط تیره و زیرخط.</small>}
        </div>
        {session.legacyPasswordRequired && <div>
          <label htmlFor="studio-previous-password">گذرواژهٔ نسخهٔ قبلی</label>
          <input id="studio-previous-password" type="password" autoComplete="current-password"
            dir="ltr" required maxLength={256} value={previousPassword}
            onChange={event => setPreviousPassword(event.target.value)} />
        </div>}
        <div>
          <label htmlFor="studio-password">{setup ? 'گذرواژهٔ جدید' : 'گذرواژه'}</label>
          <div className="auth-password">
            <input id="studio-password" type={showPassword ? 'text' : 'password'}
              autoComplete={setup ? 'new-password' : 'current-password'} dir="ltr"
              minLength={8} maxLength={256} required value={password}
              onChange={event => setPassword(event.target.value)} />
            <button type="button" className="button outline"
              aria-label={showPassword ? 'پنهان کردن گذرواژه' : 'نمایش گذرواژه'}
              onClick={() => setShowPassword(value => !value)}>
              {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>
          {setup && <small>حداقل ۸ کاراکتر.</small>}
        </div>
        {setup && <div>
          <label htmlFor="studio-confirmation">تکرار گذرواژه</label>
          <input id="studio-confirmation" type={showPassword ? 'text' : 'password'}
            autoComplete="new-password" dir="ltr" minLength={8} maxLength={256} required
            value={confirmation} onChange={event => setConfirmation(event.target.value)} />
        </div>}
        <button className="button primary full" disabled={busy}>
          <LockKeyhole size={17} aria-hidden="true" />
          {busy ? 'در حال بررسی…' : setup ? 'ساخت حساب و ورود' : 'ورود'}
        </button>
      </form> : !error && <p role="status">در حال بررسی نشست…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!session && error && <button type="button" className="button outline full" onClick={checkSession}>تلاش دوباره</button>}
    </section>
  </main>;
}
