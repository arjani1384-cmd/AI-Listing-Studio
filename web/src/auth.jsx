import React, { useEffect, useState } from 'react';
import Checkout from './checkout';
import { Camera, Eye, EyeOff, LockKeyhole } from 'lucide-react';

export default function Auth({ children }) {
  const [session, setSession] = useState(null);
  const [username, setUsername] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [setup, setSetup] = useState(window.location.hash.split('?')[0] === '#/register');
  useEffect(() => {
    const navigate = () => {
      setSetup(window.location.hash.split('?')[0] === '#/register');
      setPassword('');
      setShowPassword(false);
      setError('');
    };
    window.addEventListener('hashchange', navigate);
    return () => window.removeEventListener('hashchange', navigate);
  }, []);
  const [route, setRoute] = useState(window.location.hash);
  useEffect(() => {
    const change = () => setRoute(window.location.hash);
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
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

  useEffect(() => {
    void checkSession();
    window.addEventListener('focus', checkSession);
    return () => window.removeEventListener('focus', checkSession);
  }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const response = await fetch(setup ? '/api/auth/register' : '/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ username, password }),
      });
      if (!response.ok) {
        const result = await response.json();
        if (typeof result.detail === 'string') {
          setError(result.detail);
          return;
        }
        throw new Error();
      }
      setPassword('');
      setShowPassword(false);
      window.location.hash = route.endsWith('?next=checkout') ? '/checkout' : '';
      await checkSession();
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
      window.location.hash = '';
      await checkSession();
    } catch {
      setError('خروج انجام نشد. دوباره تلاش کن.');
    }
  }

  if (session?.demoCheckout && (route === '#/checkout' || route.startsWith('#/receipt/'))) {
    return <Checkout key={route} plan={session} refresh={checkSession}
      order={route.startsWith('#/receipt/') ? route.slice(10) : ''} />;
  }

  if (session && (session.authenticated || !['#/login', '#/register'].includes(route.split('?')[0]))) return <>
    {error && <p className="auth-notice error" role="alert">{error}</p>}
    {children(logout, session, checkSession)}
  </>;

  return <main className="auth-page">
    <section className="panel auth-panel" aria-labelledby="auth-title">
      <a href="#">بازگشت به استودیو</a>
      <div className="brand">
        <span className="brand-icon" aria-hidden="true"><Camera size={23} /></span>
        <span><strong>استودیو آگهی</strong><small dir="ltr">AI Listing Studio</small></span>
      </div>
      <h1 id="auth-title">{setup ? 'ثبت‌نام در استودیو' : 'ورود به استودیو'}</h1>

      {session ? <form onSubmit={submit}>
        <div>
          <label htmlFor="studio-username">نام کاربری</label>
          <input id="studio-username" autoComplete="username" dir="ltr" required
            pattern={String.raw`[a-zA-Z0-9_.\-]{3,32}`} maxLength={32} value={username}
            onChange={event => setUsername(event.target.value)} />
          {setup && <small>۳ تا ۳۲ کاراکتر انگلیسی شامل حروف، عدد، نقطه، خط تیره و زیرخط.</small>}
        </div>
        <div>
          <label htmlFor="studio-password">گذرواژه</label>
          <div className="auth-password">
            <input id="studio-password" type={showPassword ? 'text' : 'password'}
              autoComplete={setup ? 'new-password' : 'current-password'} dir="ltr"
              minLength={setup ? 8 : 1} maxLength={256} required value={password}
              onChange={event => setPassword(event.target.value)} />
            <button type="button" className="button outline"
              aria-label={showPassword ? 'پنهان کردن گذرواژه' : 'نمایش گذرواژه'}
              onClick={() => setShowPassword(value => !value)}>
              {showPassword ? <EyeOff size={18} /> : <Eye size={18} />}
            </button>
          </div>
          {setup && <small>حداقل ۸ کاراکتر.</small>}
        </div>
        <button className="button primary full" disabled={busy}>
          <LockKeyhole size={17} aria-hidden="true" />
          {busy ? 'در حال بررسی…' : setup ? 'ساخت حساب و ورود' : 'ورود'}
        </button>
      </form> : !error && <p role="status">در حال بررسی نشست…</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {session && <p>{setup ? 'قبلاً حساب ساختی؟ ' : 'حساب نداری؟ '}
        <a href={(setup ? '#/login' : '#/register') + (route.endsWith('?next=checkout') ? '?next=checkout' : '')}>{setup ? 'ورود' : 'ثبت‌نام'}</a>
      </p>}
      {!session && error && <button type="button" className="button outline full" onClick={checkSession}>تلاش دوباره</button>}
    </section>
  </main>;
}
