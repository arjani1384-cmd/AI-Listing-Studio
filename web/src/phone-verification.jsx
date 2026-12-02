import React, { useEffect, useRef, useState } from 'react';

function latinDigits(value) {
  return value.replace(/[۰-۹٠-٩]/g, digit => String(digit.charCodeAt(0) & 15));
}

export default function PhoneVerification({ onDismiss, onVerified }) {
  const dialog = useRef(null);
  const [phone, setPhone] = useState('');
  const [code, setCode] = useState('');
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => { dialog.current.showModal(); }, []);

  async function submit(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const response = await fetch('/api/phone/' + (sent ? 'verify' : 'send'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(sent ? { code: latinDigits(code.trim()) } : { phone }),
      });
      if (!response.ok) {
        const { detail } = await response.json().catch(() => ({}));
        throw new Error(typeof detail === 'string' ? detail : 'درخواست انجام نشد.');
      }
      if (sent) {
        await onVerified();
        dialog.current?.close();
      } else {
        setSent(true);
        setCode('');
      }
    } catch (failure) {
      setError(failure instanceof TypeError ? 'ارتباط با سرور برقرار نشد.' : failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <dialog ref={dialog} className="panel quota-dialog" onClose={onDismiss}
    aria-labelledby="phone-verification-title" onCancel={event => { if (busy) event.preventDefault(); }}>
    <h2 id="phone-verification-title">تأیید شمارهٔ موبایل</h2>
    <p>{sent ? 'کد شش‌رقمی ارسال‌شده را وارد کن.' : 'سهمیهٔ رایگان بین حساب‌های دارای یک شماره مشترک است.'}</p>
    <form onSubmit={submit}>
      {sent ? <label>کد تأیید<input autoComplete="one-time-code" inputMode="numeric"
        dir="ltr" required minLength={6} maxLength={6} value={code}
        onChange={event => setCode(event.target.value)} /></label> :
        <label>شمارهٔ موبایل ایران<input type="tel" autoComplete="tel" dir="ltr"
          placeholder="09xxxxxxxxx" required maxLength={32} value={phone}
          onChange={event => setPhone(event.target.value)} /></label>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="quota-dialog-actions">
        <button className="button primary" disabled={busy}>{busy ? 'در حال انجام…' : sent ? 'تأیید کد' : 'ارسال کد'}</button>
        {sent && <button type="button" className="button outline" disabled={busy}
          onClick={() => { setSent(false); setError(''); }}>ارسال دوباره یا تغییر شماره</button>}
        <button type="button" className="button plain" disabled={busy}
          onClick={() => dialog.current.close()}>انصراف</button>
      </div>
    </form>
  </dialog>;
}
