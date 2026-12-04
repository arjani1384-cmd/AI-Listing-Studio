import React, { useEffect, useRef, useState } from 'react';

import { ArrowLeft, ChevronLeft, CircleAlert, Clock, FileText, Image, Search, ShieldCheck, Users } from 'lucide-react';

const number = new Intl.NumberFormat('fa-IR');
const date = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium' });
const time = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeStyle: 'short' });
const orderStates = { pending: 'در انتظار', paid: 'موفق', cancelled: 'لغوشده' };

const overviewCards = [
  ['all', 'کل کاربران', Users],
  ['active', 'اشتراک‌های فعال', ShieldCheck],
  ['expiring', 'پایان اشتراک تا ۷ روز آینده', Clock],
  ['exhausted', 'حساب‌های با سهمیهٔ تمام‌شده', CircleAlert],
];
const filters = [
  ['all', 'همه'], ['free', 'رایگان'], ['active', 'اشتراک فعال'],
  ['expiring', 'رو به پایان'], ['exhausted', 'اتمام سهمیه'],
];
const accountStatus = { free: 'رایگان', active: 'فعال', expiring: 'رو به پایان' };

function useReport(url) {
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    fetch(url, { signal: controller.signal, cache: 'no-store' })
      .then(reply => {
        if (!reply.ok) throw new Error(reply.status === 403 ? 'به این بخش دسترسی نداری.' : 'دریافت اطلاعات انجام نشد.');
        return reply.json();
      })
      .then(data => { if (!controller.signal.aborted) setResult({ url, data }); })
      .catch(error => { if (!controller.signal.aborted) setResult({ url, error: error.message }); });
    return () => controller.abort();
  }, [url]);
  return result?.url === url ? result : null;
}

function Pagination({ offset, next, onChange }) {
  if (!offset && next == null) return null;
  return <div className="admin-pagination">
    <button className="button outline" disabled={!offset} onClick={() => onChange(Math.max(0, offset - 25))}>قبلی</button>
    <button className="button outline" disabled={next == null} onClick={() => onChange(next)}>بعدی</button>
  </div>;
}

function AdminAvatar({ id, username, hasAvatar }) {
  const [unavailable, setUnavailable] = useState(false);
  return <span className="admin-avatar" aria-hidden="true">
    <span>{username[0].toUpperCase()}</span>
    {hasAvatar && !unavailable && <img src={`/api/admin/accounts/${id}/avatar`} alt=""
      onError={() => setUnavailable(true)} />}
  </span>;
}

function AccountReport({ id }) {
  const [offset, setOffset] = useState(0);
  const report = useReport('/api/admin/accounts/' + id + '?offset=' + offset);
  if (!report) return <p role="status">در حال دریافت اطلاعات حساب…</p>;
  if (report.error) return <p className="error" role="alert">{report.error}</p>;
  const { username, hasAvatar, paid, until, quotas, orders, nextOffset } = report.data;
  return <>
    <header className="admin-identity">
      <AdminAvatar id={id} username={username} hasAvatar={hasAvatar} />
      <h2><bdi>{username}</bdi><small>حساب شمارهٔ {number.format(id)}</small></h2>
      <div className="admin-plan">
        <span className="admin-badge" data-status={paid ? 'paid' : until ? 'cancelled' : 'free'}>
          {paid ? 'اشتراک فعال' : until ? 'اشتراک منقضی' : 'حساب رایگان'}
        </span>
        {Boolean(until) && <small>{paid ? 'معتبر تا ' : 'پایان اعتبار '} {date.format(until * 1000)}</small>}
      </div>
    </header>
    <h3>مصرف ثبت‌شده در ۳۰ روز اخیر</h3>
    <div className="admin-quotas">
      {Object.entries({ listing: 'متن آگهی', studio: 'تصویر استودیویی' }).map(([kind, label]) => {
        const { usage } = quotas[kind];
        const Icon = kind === 'listing' ? FileText : Image;
        return <details key={kind}>
          <summary>
            <span className="admin-icon"><Icon size={18} aria-hidden="true" /></span>
            <span>{label}<small>ریز مصرف</small></span>
            <strong>{number.format(usage.length)}</strong>
            <ChevronLeft size={16} aria-hidden="true" />
          </summary>
          {usage.length ? <ul>{usage.map((entry, index) => <li key={index}>
            {entry.title && <><bdi>{entry.title}</bdi> · </>}{time.format(entry.time * 1000)}
          </li>)}</ul> : <p>مصرفی ثبت نشده.</p>}
        </details>;
      })}
    </div>
    <h3>سفارش‌های اشتراک</h3>
    {orders.length ? <div className="admin-table"><table>
      <thead><tr><th>شناسه</th><th>نوع</th><th>مبلغ</th><th>وضعیت</th><th>اعتبار تا</th></tr></thead>
      <tbody>{orders.map(order => <tr key={order.id}>
        <td><code dir="ltr" title={order.id}>{order.id}</code></td><td>آزمایشی</td>
        <td>{number.format(order.amount)} تومان</td><td><span className="admin-badge" data-status={order.status}>{orderStates[order.status] || order.status}</span></td>
        <td>{order.until ? date.format(order.until * 1000) : '—'}</td>
      </tr>)}</tbody>
    </table></div> : <p>سفارشی ثبت نشده.</p>}
    <Pagination offset={offset} next={nextOffset} onChange={setOffset} />
  </>;
}

function RecentOrders({ onAccount }) {
  const [status, setStatus] = useState('all');
  const [offset, setOffset] = useState(0);
  const report = useReport('/api/admin/orders?' + new URLSearchParams({ status, offset }));
  const orders = report?.data?.orders;

  return <section className="panel admin-recent-orders" aria-labelledby="admin-orders-title">
    <div className="admin-orders-heading">
      <h2 id="admin-orders-title">آخرین سفارش‌ها</h2>
      <label>وضعیت سفارش
        <select value={status} onChange={event => {
          setStatus(event.target.value);
          setOffset(0);
        }}>
          <option value="all">همهٔ وضعیت‌ها</option>
          {Object.entries(orderStates).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
    </div>
    {!report && <p role="status">در حال دریافت سفارش‌ها…</p>}
    {report?.error && <p className="error" role="alert">{report.error}</p>}
    {orders?.length ? <div className="admin-table"><table aria-labelledby="admin-orders-title">
      <thead><tr><th>کاربر</th><th>مبلغ</th><th>وضعیت</th><th>نوع</th></tr></thead>
      <tbody>{orders.map(order => <tr key={order.id}>
        <td><button type="button" className="admin-order-account" onClick={() => onAccount(order.accountId)}>
          <bdi>{order.username}</bdi><ChevronLeft size={14} aria-hidden="true" />
        </button></td>
        <td>{number.format(order.amount)} تومان</td>
        <td><span className="admin-badge" data-status={order.status}>{orderStates[order.status] || order.status}</span></td>
        <td>آزمایشی</td>
      </tr>)}</tbody>
    </table></div> : orders && <p>سفارشی با این وضعیت پیدا نشد.</p>}
    <Pagination offset={offset} next={report?.data?.nextOffset} onChange={setOffset} />
  </section>;
}

export default function Admin({ allowed }) {
  const [query, setQuery] = useState('');
  const [status, setStatus] = useState('all');
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(null);
  const accountPanel = useRef(null);

  function openOrderAccount(id) {
    setSelected(id);
    accountPanel.current?.focus({ preventScroll: true });
    accountPanel.current?.scrollIntoView({ block: 'start' });
  }
  const report = useReport(allowed ? '/api/admin/accounts?' + new URLSearchParams({ q: query.trim(), offset, status }) : null);
  const overview = useReport(allowed ? '/api/admin/accounts' : null);

  function filterBy(value) {
    setStatus(value);
    setOffset(0);
    setSelected(null);
  }

  return <main className="admin-page">
    <header className="admin-header">
      <span className="admin-icon"><ShieldCheck size={26} aria-hidden="true" /></span>
      <h1>مدیریت استودیو</h1>
      <a className="button outline" href="#/">بازگشت به استودیو <ArrowLeft size={17} aria-hidden="true" /></a>
    </header>
    {allowed && <section className="admin-overview" aria-label="نمای کلی استودیو">
      {overview?.error && <p className="error" role="alert">{overview.error}</p>}
      {overviewCards.map(([value, label, Icon]) =>
        <button key={value} type="button" className="admin-overview-card"
          aria-pressed={status === value} onClick={() => filterBy(value)}>
          <span className="admin-icon"><Icon size={20} aria-hidden="true" /></span>
          <span>{label}</span>
          <strong>{overview?.data ? number.format(overview.data.overview[value]) : '—'}</strong>
        </button>
      )}
    </section>}
    {!allowed ? <p role="alert">به این بخش دسترسی نداری.</p> : <div className="admin-grid">
      <section className="panel" aria-labelledby="admin-accounts">
        <h2 id="admin-accounts"><Users size={20} aria-hidden="true" /> کاربران</h2>
        <label className="admin-search">
          <Search size={18} aria-hidden="true" />
          <input type="search" aria-label="جست‌وجوی نام کاربری" placeholder="جست‌وجوی نام کاربری" value={query} maxLength={32} onChange={event => {
            setQuery(event.target.value);
            setOffset(0);
            setSelected(null);
          }} />
        </label>
        <div className="admin-filters" role="group" aria-label="فیلتر وضعیت حساب">
          {filters.map(([value, label]) => <button key={value} type="button" className="button outline"
            aria-pressed={status === value} onClick={() => filterBy(value)}>{label}</button>)}
        </div>
        {!report && <p role="status">در حال دریافت کاربران…</p>}
        {report?.error && <p className="error" role="alert">{report.error}</p>}
        {report?.data && (report.data.accounts.length ? <ul className="admin-accounts">
          {report.data.accounts.map(account => <li key={account.id}>
            <button type="button" className="admin-user"
              aria-pressed={selected === account.id} onClick={() => setSelected(account.id)}>
              <AdminAvatar {...account} />
              <bdi>{account.username}</bdi>
              <span className="admin-badge" data-status={account.status === 'active' ? 'paid' :
                account.status === 'expiring' ? 'pending' : 'free'}>{accountStatus[account.status]}</span>
              <ChevronLeft size={16} aria-hidden="true" />
            </button>
          </li>)}
        </ul> : <p>کاربری پیدا نشد.</p>)}
        <Pagination offset={offset} next={report?.data?.nextOffset} onChange={value => { setOffset(value); setSelected(null); }} />
      </section>
      <section className="panel" aria-label="جزئیات حساب" tabIndex={-1} ref={accountPanel}>
        {selected ? <AccountReport key={selected} id={selected} /> : <div className="admin-empty">
          <span className="admin-icon"><Users size={22} aria-hidden="true" /></span>
          <p>برای دیدن اشتراک و مصرف، یک حساب انتخاب کن.</p>
        </div>}
      </section>
      <RecentOrders onAccount={openOrderAccount} />
    </div>}
  </main>;
}
