import React, {useEffect, useState} from 'react';

import { ArrowRight, Check, CreditCard, ReceiptText, CircleX } from 'lucide-react';

export default function Checkout({plan, refresh, order}) {
  const [item, setItem] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!order) return;
    let active = true;
    fetch('/api/demo-orders/' + encodeURIComponent(order)).then(async r => {
      if (!r.ok) throw Error();
      const data = await r.json();
      if (active) setItem(data);
    }).catch(() => { if (active) setError('رسید سفارش در دسترس نیست.'); });
    return () => { active = false; };
  }, [order]);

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
  const failed = item?.status === 'failed';
  const finished = paid || cancelled || failed;
  const loading = order && !item;
  const Icon = paid ? Check : (cancelled || failed) ? CircleX : CreditCard;
  const title = paid ? 'پرداخت موفق بود' : cancelled ? 'سفارش لغو شد' : failed ? 'پرداخت ناموفق بود' :
    order ? 'تأیید پرداخت' : plan.paid ? 'تمدید اشتراک استودیو' : 'خرید اشتراک استودیو';
  return <main className="billing-page">
    <nav aria-label="مسیر خرید"><a href="#"><ArrowRight size={17}/> استودیو آگهی</a></nav>
    <section className="billing-card" aria-labelledby="billing-title">
      <header className={'billing-head' + ((cancelled || failed) ? ' cancelled' : '')}>
        <span className="billing-symbol"><Icon size={28} aria-hidden="true"/></span>
        <h1 id="billing-title">{title}</h1>
        <p>درگاه پرداخت آزمایشی</p>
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
          {!order ? <button className="button primary" disabled={busy} onClick={() => submit()}>{plan.paid ? 'تمدید اشتراک حرفه‌ای' : 'خرید اشتراک حرفه‌ای'}</button> :
            item?.status === 'pending' ? <>
              <button className="button primary" disabled={busy} onClick={() => submit('pay')}>تأیید پرداخت آزمایشی</button>
              <button className="button outline" disabled={busy} onClick={() => submit('fail')}>شبیه‌سازی پرداخت ناموفق</button>
              <button className="button outline" disabled={busy} onClick={() => submit('cancel')}>انصراف از خرید</button>
            </> : <a className="button primary" href="#">بازگشت به استودیو</a>}
        </div>
      </div>
    </section>
  </main>;
}


// Public plan information is available even when the demonstration payment
// service is disabled. Never create a demo order from this component.
export function Subscription({ plan }) {
  const price = plan.amount.toLocaleString('fa-IR');
  const purchaseUrl = typeof plan.purchaseUrl === 'string' && /^https:\/\//i.test(plan.purchaseUrl)
    ? plan.purchaseUrl : '';
  return <main className="billing-page">
    <nav aria-label="مسیر اشتراک"><a href="#"><ArrowRight size={17}/> استودیو آگهی</a></nav>
    <section className="billing-card" aria-labelledby="subscription-title">
      <header className="billing-head">
        <span className="billing-symbol"><CreditCard size={28} aria-hidden="true"/></span>
        <h1 id="subscription-title">اشتراک استودیو</h1>
        <p>{plan.paid ? 'اشتراک فعال' : 'حساب رایگان'}</p>
      </header>
      <div className="billing-body">
        {plan.paid && <p role="status">معتبر تا {new Date(plan.until * 1000).toLocaleDateString('fa-IR', {dateStyle:'long'})}</p>}
        <h2>حساب رایگان</h2>
        <dl>
          <div><dt>تولید آگهی</dt><dd>{plan.quotas.listing.limit.toLocaleString('fa-IR')} بار</dd></div>
          <div><dt>تصویر استودیویی</dt><dd>{plan.quotas.studio.limit.toLocaleString('fa-IR')} بار</dd></div>
        </dl>
        <h2>اشتراک حرفه‌ای</h2>
        <dl>
          <div><dt>مدت اعتبار</dt><dd>۳۰ روز</dd></div>
          <div><dt>امکانات</dt><dd>ساخت نامحدود آگهی و عکس استودیویی</dd></div>
          <div className="billing-total"><dt>قیمت</dt><dd>{price} تومان</dd></div>
        </dl>
        {!purchaseUrl && <p role="status">پرداخت آنلاین هنوز فعال نیست. برای تهیه یا تمدید اشتراک با مدیر استودیو تماس بگیر.</p>}
        <div className="billing-actions">
          {purchaseUrl && <a className="button primary" href={purchaseUrl}>{plan.paid ? 'تمدید اشتراک' : 'خرید اشتراک'}</a>}
          <a className={'button ' + (purchaseUrl ? 'outline' : 'primary')} href="#">بازگشت به استودیو</a>
        </div>
      </div>
    </section>
  </main>;
}
