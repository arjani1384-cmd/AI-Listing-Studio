import React, {useEffect, useState} from 'react';

export default function Checkout({plan, refresh}) {
  const prefix = '#/receipt/';
  const current = () => window.location.hash.startsWith(prefix) ? window.location.hash.slice(prefix.length) : '';
  const [order, setOrder] = useState(current);
  const [item, setItem] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const change = () => { setOrder(current()); setItem(null); setError(''); };
    window.addEventListener('hashchange', change);
    return () => window.removeEventListener('hashchange', change);
  }, []);
  useEffect(() => {
    if (!order || !plan.authenticated) return;
    let active = true;
    fetch('/api/demo-orders/' + encodeURIComponent(order)).then(async r => {
      if (!r.ok) throw Error();
      const data = await r.json();
      if (active) setItem(data);
    }).catch(() => { if (active) setError('رسید سفارش در دسترس نیست.'); });
    return () => { active = false; };
  }, [order, plan.authenticated]);

  async function submit(decision) {
    setBusy(true);
    setError('');
    try {
      const path = decision ? '/' + encodeURIComponent(order) + '/' + decision : '';
      const response = await fetch('/api/demo-orders' + path, {method:'POST'});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (decision) { setItem(data); await refresh(); }
      else window.location.hash = '/receipt/' + data.id;
    } catch { setError('درخواست انجام نشد. دوباره تلاش کن.'); }
    finally { setBusy(false); }
  }
  const price = (item?.amount ?? plan.amount).toLocaleString('fa-IR');
  return <section className="panel">
    <h2>{order ? 'رسید سفارش آزمایشی' : 'اشتراک ۳۰ روزه'}</h2>
    <p>تولید نامحدود آگهی و عکس استودیویی · {price} تومان</p>
    <p>پرداخت شبیه‌سازی می‌شود و پولی برداشت نمی‌شود.</p>
    {error && <p role="alert">{error}</p>}
    {!plan.authenticated ? <a className="button primary" href="#/login">ورود برای خرید اشتراک</a> :
      !order ? <button className="button primary" disabled={busy} onClick={() => submit()}>{plan.paid ? 'تمدید آزمایشی' : 'خرید آزمایشی'}</button> :
      item?.status === 'pending' ? <div className="quota-actions">
        <button className="button primary" disabled={busy} onClick={() => submit('pay')}>پرداخت موفق آزمایشی</button>
        <button className="button outline" disabled={busy} onClick={() => submit('cancel')}>انصراف</button>
      </div> : item && <p role="status">{item.status === 'paid' ?
        'پرداخت آزمایشی موفق بود. اعتبار اشتراک تا ' + new Date(item.until * 1000).toLocaleDateString('fa-IR') : 'سفارش لغو شد.'}</p>}
    {order && <a href="#">بازگشت به استودیو</a>}
  </section>;
}
