import React, { useEffect, useRef, useState } from 'react';
import Admin from './admin';
import Checkout, { Subscription } from './checkout';
import { Camera, Eye, EyeOff, LockKeyhole } from 'lucide-react';

const receiptRoute = /^#\/receipt\/([a-f0-9]{32})$/;

function purchaseDestination(route) {
  return route === '#/checkout' || receiptRoute.test(route) ? route : '';
}

export default function Auth({ children }) {
  const [session, setSession] = useState(null);
  const [route, setRoute] = useState(window.location.hash);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const sessionRequest = useRef(0);

  const [path, query] = route.split('?', 2);
  const setup = path === '#/register';
  const authRoute = setup || path === '#/login';
  const next = new URLSearchParams(query).get('next');
  const checkout = purchaseDestination(route);
  const adminRoute = route === '#/admin';
  const destination = adminRoute || next === '#/admin' ? '#/admin' :
    checkout || purchaseDestination(next === 'checkout' ? '#/checkout' : next);
  const returnQuery = destination ? '?next=' + encodeURIComponent(destination) : '';

  function replaceRoute(hash) {
    window.history.replaceState(window.history.state, '', hash || window.location.pathname + window.location.search);
    setRoute(hash);
  }

  useEffect(() => {
    if (!session) return;
    if (!session.authenticated && !authRoute) replaceRoute('#/login' + returnQuery);
    if (session.authenticated && authRoute) replaceRoute(destination);
  }, [session, authRoute, returnQuery, destination]);

  async function checkSession() {
    const request = ++sessionRequest.current;
    setError('');
    try {
      const response = await fetch('/api/auth/session', { cache: 'no-store' });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (request === sessionRequest.current) setSession(data);
    } catch {
      if (request === sessionRequest.current) setError('اتصال به برنامه برقرار نشد.');
    }
  }

  useEffect(() => {
    const navigate = () => {
      const hash = window.location.hash;
      setRoute(hash);
      setPassword('');
      setShowPassword(false);
      setError('');
      if (!['#/login', '#/register'].includes(hash.split('?')[0])) void checkSession();
    };
    void checkSession();
    window.addEventListener('hashchange', navigate);
    window.addEventListener('focus', checkSession);
    return () => {
      window.removeEventListener('hashchange', navigate);
      window.removeEventListener('focus', checkSession);
    };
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
      sessionRequest.current += 1;
      setSession({ authenticated: false });
      replaceRoute('#/login');
    } catch {
      setError('خروج انجام نشد. دوباره تلاش کن.');
    }
  }

  if (session?.authenticated) {
    if (authRoute) return null;
    if (adminRoute) return <Admin allowed={session.isAdmin} />;
    if (checkout) {
      if (session.demoCheckout === true) {
        return <Checkout key={route} plan={session} refresh={checkSession}
          order={receiptRoute.exec(route)?.[1] || ''} />;
      }
      return <Subscription plan={session} />;
    }
    return <>
      {error && <p className="auth-notice error" role="alert">{error}</p>}
      {children(logout, session, checkSession)}
    </>;
  }

  return <main className="auth-page">
    <section className="panel auth-panel" aria-labelledby="auth-title">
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
        <a href={(setup ? '#/login' : '#/register') + returnQuery}>{setup ? 'ورود' : 'ثبت‌نام'}</a>
      </p>}
      {!session && error && <button type="button" className="button outline full" onClick={checkSession}>تلاش دوباره</button>}
    </section>
  </main>;
}
