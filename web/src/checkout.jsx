import React, {useEffect, useState} from 'react';

import { ArrowRight, Check, CreditCard, ReceiptText, CircleX } from 'lucide-react';

export default function Checkout({plan, refresh, order}) {
  const [item, setItem] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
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
  const paid = item?.status === 'paid';
  const cancelled = item?.status === 'cancelled';
  const finished = paid || cancelled;
  const loading = order && !item && plan.authenticated;
  const Icon = paid ? Check : cancelled ? CircleX : CreditCard;
  const title = paid ? 'پرداخت موفق بود' : cancelled ? 'سفارش لغو شد' :
    order ? 'تأیید پرداخت' : plan.paid ? 'تمدید اشتراک استودیو' : 'خرید اشتراک استودیو';
  return <main className="billing-page">
    <nav aria-label="مسیر خرید"><a href="#"><ArrowRight size={17}/> استودیو آگهی</a></nav>
    <section className="billing-card" aria-labelledby="billing-title">
      <header className={'billing-head' + (cancelled ? ' cancelled' : '')}>
        <span className="billing-symbol"><Icon size={28} aria-hidden="true"/></span>
        <h1 id="billing-title">{title}</h1>
        {paid && <p>اشتراک شما فعال شد.</p>}
      </header>
      <div className="billing-body">
        {loading ? <p role="status">{error || 'در حال دریافت سفارش…'}</p> : <>
          <h2><ReceiptText size={18}/> {finished ? 'جزئیات رسید' : 'خلاصهٔ سفارش'}</h2>
          <dl>
            <div><dt>طرح</dt><dd>اشتراک ۳۰ روزه</dd></div>
            {!finished && <div><dt>امکانات</dt><dd>ساخت نامحدود آگهی و عکس استودیویی</dd></div>}
            {order && <div><dt>شناسهٔ سفارش</dt><dd className="order-id" dir="ltr">{order}</dd></div>}
            {paid && <div><dt>معتبر تا</dt><dd>{new Date(item.until * 1000).toLocaleDateString('fa-IR', {dateStyle:'long'})}</dd></div>}
            <div className="billing-total"><dt>{paid ? 'مبلغ سفارش' : 'مبلغ کل'}</dt><dd>{price} تومان</dd></div>
          </dl>
        </>}
        <small>حالت آزمایشی · از حساب بانکی شما مبلغی کسر نمی‌شود.</small>
        {error && !loading && <p role="alert">{error}</p>}
        <div className="billing-actions">
          {!plan.authenticated ? <a className="button primary" href="#/login?next=checkout">ورود به حساب</a> :
            !order ? <button className="button primary" disabled={busy} onClick={() => submit()}>ادامهٔ خرید</button> :
            item?.status === 'pending' ? <>
              <button className="button primary" disabled={busy} onClick={() => submit('pay')}>تأیید پرداخت آزمایشی</button>
              <button className="button outline" disabled={busy} onClick={() => submit('cancel')}>انصراف از خرید</button>
            </> : <a className="button primary" href="#">بازگشت به استودیو</a>}
        </div>
      </div>
    </section>
  </main>;
}
