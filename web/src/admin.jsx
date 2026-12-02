import React, { useEffect, useState } from 'react';

const number = new Intl.NumberFormat('fa-IR');
const date = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium' });
const time = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeStyle: 'short' });
const orderStates = { pending: 'در انتظار', paid: 'موفق', cancelled: 'لغوشده' };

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

function AccountReport({ id }) {
  const [offset, setOffset] = useState(0);
  const report = useReport('/api/admin/accounts/' + id + '?offset=' + offset);
  if (!report) return <p role="status">در حال دریافت اطلاعات حساب…</p>;
  if (report.error) return <p className="error" role="alert">{report.error}</p>;
  const { username, paid, until, quotas, orders, nextOffset } = report.data;
  return <>
    <h2><bdi>{username}</bdi></h2>
    <p>{paid ? 'اشتراک فعال تا ' + date.format(until * 1000) :
      until ? 'اشتراک منقضی شده در ' + date.format(until * 1000) : 'حساب رایگان'}</p>
    <h3>مصرف ثبت‌شده در ۳۰ روز اخیر</h3>
    <div className="admin-quotas">
      {Object.entries({ listing: 'متن آگهی', studio: 'تصویر استودیویی' }).map(([kind, label]) => {
        const { usage } = quotas[kind];
        return <details key={kind}>
          <summary>{label} · {number.format(usage.length)} تولید</summary>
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
        <td><bdi>{order.id}</bdi></td><td>آزمایشی</td>
        <td>{number.format(order.amount)} تومان</td><td>{orderStates[order.status] || order.status}</td>
        <td>{order.until ? date.format(order.until * 1000) : '—'}</td>
      </tr>)}</tbody>
    </table></div> : <p>سفارشی ثبت نشده.</p>}
    <Pagination offset={offset} next={nextOffset} onChange={setOffset} />
  </>;
}

export default function Admin({ allowed }) {
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState(null);
  const report = useReport(allowed ? '/api/admin/accounts?' + new URLSearchParams({ q: query.trim(), offset }) : null);
  return <main className="admin-page">
    <a className="button outline" href="#/">بازگشت به استودیو</a>
    <h1>مدیریت استودیو</h1>
    {!allowed ? <p role="alert">به این بخش دسترسی نداری.</p> : <div className="admin-grid">
      <section className="panel" aria-labelledby="admin-accounts">
        <h2 id="admin-accounts">کاربران</h2>
        <label>جست‌وجوی نام کاربری
          <input type="search" dir="auto" value={query} maxLength={32} onChange={event => {
            setQuery(event.target.value);
            setOffset(0);
            setSelected(null);
          }} />
        </label>
        {!report && <p role="status">در حال دریافت کاربران…</p>}
        {report?.error && <p className="error" role="alert">{report.error}</p>}
        {report?.data && (report.data.accounts.length ? <ul className="admin-accounts">
          {report.data.accounts.map(account => <li key={account.id}>
            <button type="button" className={'button full ' + (selected === account.id ? 'primary' : 'outline')}
              aria-pressed={selected === account.id} onClick={() => setSelected(account.id)}>
              <bdi>{account.username}</bdi>
            </button>
          </li>)}
        </ul> : <p>کاربری پیدا نشد.</p>)}
        <Pagination offset={offset} next={report?.data?.nextOffset} onChange={setOffset} />
      </section>
      <section className="panel" aria-label="جزئیات حساب">
        {selected ? <AccountReport key={selected} id={selected} /> : <p>برای دیدن اشتراک و مصرف، یک حساب انتخاب کن.</p>}
      </section>
    </div>}
  </main>;
}
