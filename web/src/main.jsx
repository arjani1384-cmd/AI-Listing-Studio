import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ArrowDownToLine, ArrowLeft, Camera, CircleAlert, ExternalLink, FileText, History, ImagePlus, ImageUp,
  LoaderCircle, Plus, Sparkles, Trash2,
} from 'lucide-react';
import { readDraft, saveDraft } from './draft';
import './style.css';

const initialDetails = { category: '', brand: '', model: '', condition: '', city: '', notes: '' };
const priceMessages = {
  unavailable: 'برای این کالا بازهٔ قیمت پیشنهاد نشد.',
  missing_details: 'برای برآورد قیمت، جزئیات زیر را تکمیل کن.',
  invalid: 'بازهٔ قیمت دریافتی معتبر نبود.',
};
const currency = new Intl.NumberFormat('fa-IR');
const SAMPLE = '/sample-headphones.jpg';
const HISTORY_KEY = 'ai-listing-studio.listing-history.v1';
const HISTORY_PAGE_SIZE = 20;
const HISTORY_OPEN_KEY = 'ai-listing-studio.history-open';

const referencePercentages = {
  new: [90, 100],
  like_new: [75, 90],
  used: [50, 75],
  for_parts: [10, 35],
};

function referenceEstimate(listing) {
  const reference = listing.reference_price_toman;
  const percentages = referencePercentages[listing.details?.condition];
  if (!reference || !percentages) return null;
  const [low, high] = percentages;
  return {
    min_toman: Math.max(1, Math.floor(reference * low / 100)),
    max_toman: Math.ceil(reference * high / 100),
    basis: `${low} تا ${high}٪ از قیمت نسخهٔ نو که وارد کردی (${currency.format(reference)} تومان)`,
    assumptions: [],
  };
}

const referenceDisclaimer = 'پیشنهاد بر اساس درصدهای ثابت و قیمت واردشدهٔ شماست. قیمت روز بازار استعلام نشده.';

function ReferencePricing({ listing, onChange }) {
  const [error, setError] = useState('');
  const estimate = referenceEstimate(listing);

  return <>
    {estimate && <>
      <strong className="amount">{currency.format(estimate.min_toman)} تا {currency.format(estimate.max_toman)} تومان</strong>
      <p>{estimate.basis}</p>
      <p className="mode">{referenceDisclaimer}</p>
    </>}
    <form className="reference-form" noValidate onSubmit={event => {
      event.preventDefault();
      const text = new FormData(event.currentTarget).get('reference');
      const digits = text.trim().replace(/[۰-۹]/g, char => '۰۱۲۳۴۵۶۷۸۹'.indexOf(char))
        .replace(/[٠-٩]/g, char => '٠١٢٣٤٥٦٧٨٩'.indexOf(char)).replace(/[,٬،\s]/g, '');
      const amount = Number(digits);
      if (!/^\d+$/.test(digits) || amount < 1 || amount > 1_000_000_000_000) {
        setError('قیمت مرجع رو به‌صورت عدد صحیح بین ۱ تا یک تریلیون تومان وارد کن.');
        return;
      }
      setError('');
      onChange(amount);
    }}>
      <label>قیمت مرجع نسخهٔ نو (تومان)
        <input name="reference" inputMode="numeric" dir="ltr" maxLength={24}
          defaultValue={listing.reference_price_toman ?? ''} placeholder="مثلاً ۲٬۵۰۰٬۰۰۰"
          aria-invalid={!!error} aria-describedby={error ? 'reference-error' : undefined}
          onChange={() => setError('')} />
      </label>
      {error && <p id="reference-error" className="error" role="alert">{error}</p>}
      <div className="photo-actions">
        <button type="submit" className="button soft">محاسبهٔ بازه</button>
        {estimate && <Button className="plain" onClick={event => {
          event.currentTarget.form.reset();
          event.currentTarget.form.elements.reference.value = '';
          setError('');
          onChange(null);
        }}>پاک کردن قیمت مرجع</Button>}
      </div>
    </form>
  </>;
}

function readHistoryPreference() {
  try {
    return localStorage.getItem(HISTORY_OPEN_KEY) === 'true';
  } catch {
    return false;
  }
}

async function historyApi(method, suffix = '', body) {
  const multipart = body instanceof FormData;
  const response = await fetch('/api/history' + suffix, {
    method,
    headers: body === undefined || multipart ? undefined : { 'Content-Type': 'application/json' },
    body: multipart ? body : JSON.stringify(body),
    cache: 'no-store',
  });
  if (!response.ok) throw new Error('History request failed');
  return response.status === 204 ? undefined : response.json();
}

async function fetchHistoryPhoto(id, kind, signal) {
  const response = await fetch(`/api/history/${id}/photos/${kind}`, { signal });
  if (!response.ok) throw new Error('History photo unavailable');
  return response.blob();
}

const historyDate = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeStyle: 'short' });

function readHistory() {
  try {
    const items = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? '[]');
    return Array.isArray(items) ? items.filter(item =>
      typeof item?.id === 'string' &&
      typeof item.createdAt === 'number' && Math.abs(item.createdAt) <= 8.64e15 &&
      typeof item.title === 'string' &&
      typeof item.description === 'string' &&
      typeof item.featureText === 'string' &&
      Array.isArray(item.questions)
    ) : [];
  } catch {
    return [];
  }
}


const searchConditions = {
  new: 'نو',
  like_new: 'در حد نو',
  used: 'دست دوم',
  for_parts: 'برای قطعات',
};

function similarPriceSearch(details) {
  const category = details.category.trim();
  const brandAndModel = [details.brand, details.model]
    .map(value => value.replaceAll('"', ' ').trim().replace(/\s+/g, ' '))
    .filter(Boolean);
  if (!category && !brandAndModel.length) return null;

  const exactTerms = [...new Set(brandAndModel)].map(value => `"${value}"`);
  const terms = [category, ...exactTerms, searchConditions[details.condition], details.city.trim(), 'قیمت']
    .filter(Boolean);
  const url = new URL('https://www.google.com/search');
  url.searchParams.set('q', terms.join(' '));
  return url.href;
}

function usePreview(blob) {
  const [url, setUrl] = useState('');
  useEffect(() => {
    if (!blob) {
      setUrl('');
      return;
    }
    const next = URL.createObjectURL(blob);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [blob]);
  return url;
}

function download(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

async function callApi(path, image, details, signal) {
  const form = new FormData();
  form.append('image', image);
  if (details) form.append('details', JSON.stringify(details));
  const response = await fetch(path, { method: 'POST', body: form, signal });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'درخواست انجام نشد. دوباره تلاش کن.');
  }
  return response;
}

const requiredMark = <span className="required-mark" aria-hidden="true"> *</span>;

function PanelTitle({ icon: Icon, title, note }) {
  return <div className="panel-heading">
    <span className="icon-chip"><Icon size={20} strokeWidth={1.8} /></span>
    <div><h2>{title}</h2><p>{note}</p></div>
  </div>;
}

function Button({ icon: Icon, children, waiting, className = '', ...props }) {
  return <button className={`button ${className}`} type="button" {...props}>
    {waiting ? <LoaderCircle className="spin" size={18} /> : Icon && <Icon size={18} />}
    {children}
  </button>;
}

function App() {
  const [details, setDetails] = useState(initialDetails);
  const [photoReplaced, setPhotoReplaced] = useState(false);
  const [image, setImage] = useState(null);
  const [studio, setStudio] = useState(null);
  const [history, setHistory] = useState([]);
  const [historyLimit, setHistoryLimit] = useState(HISTORY_PAGE_SIZE);
  const [historyLoading, setHistoryLoading] = useState(true);
  const historyQueue = useRef([]);
  const historySaving = useRef(false);
  const [savingHistory, setSavingHistory] = useState(false);
  const latestHistory = useRef(history);
  const [historyOpen, setHistoryOpen] = useState(readHistoryPreference);
  useEffect(() => {
    try {
      localStorage.setItem(HISTORY_OPEN_KEY, String(historyOpen));
    } catch {
      // The panel still works when browser storage is unavailable.
    }
  }, [historyOpen]);
  const [historyError, setHistoryError] = useState(false);
  const [activeId, setActiveId] = useState(null);
  const [draftReady, setDraftReady] = useState(false);
  const [draftError, setDraftError] = useState(false);
  const listing = history.find(item => item.id === activeId);
  const reference = listing?.historical_price_reference;
  const [busy, setBusy] = useState('');
  const [error, setError] = useState({ image: '', listing: '' });
  const [validateListing, setValidateListing] = useState(false);
  const validCategory = /\p{L}/u.test(details.category);
  const missingCategory = validateListing && !validCategory;
  const [photoWarning, setPhotoWarning] = useState(null);
  const pendingListing = photoWarning && photoWarning.image === image && photoWarning.details === details ? photoWarning : null;
  const missingCondition = validateListing && !details.condition;
  const missingImage = validateListing && !image;
  const [dragging, setDragging] = useState(false);
  const [status, setStatus] = useState({ mode: '', ready: false });
  const originalUrl = usePreview(image);
  const studioUrl = usePreview(studio);
  const fileInput = useRef(null);
  const output = useRef(null);
  const request = useRef(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/status', { signal: controller.signal })
      .then(response => response.ok ? response.json() : Promise.reject())
      .then(setStatus)
      .catch(() => {
        if (!controller.signal.aborted) setStatus({ mode: 'offline', ready: false });
      });
    return () => {
      controller.abort();
      request.current?.abort();
    };
  }, []);

  useEffect(() => {
    let mounted = true;
    readDraft().then(draft => {
      if (!mounted || !draft) return;
      setDetails({ ...initialDetails, ...draft.details });
      setImage(draft.image);
      setPhotoReplaced(draft.photoReplaced ?? false);
      setStudio(draft.studio);
      setActiveId(draft.activeId);
    }).catch(() => {
      if (mounted) setDraftError(true);
    }).finally(() => {
      if (mounted) setDraftReady(true);
    });
    return () => { mounted = false; };
  }, []);

  const restoringPhotos = busy === 'restore';
  useEffect(() => {
    if (!draftReady || restoringPhotos) return;
    const hasDraft = image || activeId || Object.keys(initialDetails)
      .some(key => details[key] !== initialDetails[key]);
    saveDraft(hasDraft ? { details, image, studio, activeId, photoReplaced } : null)
      .then(() => setDraftError(false), () => setDraftError(true));
  }, [draftReady, restoringPhotos, details, image, studio, activeId, photoReplaced]);

  async function flushHistory() {
    if (historySaving.current) return;
    historySaving.current = true;
    setSavingHistory(true);
    try {
      while (historyQueue.current.length) {
        await historyQueue.current[0]();
        historyQueue.current.shift();
      }
      setHistoryError(false);
    } catch {
      setHistoryError(true);
    } finally {
      historySaving.current = false;
      setSavingHistory(false);
    }
  }

  function enqueueHistory(operation) {
    historyQueue.current.push(operation);
    void flushHistory();
  }

  function updateHistory(change) {
    const items = change(latestHistory.current);
    latestHistory.current = items;
    setHistory(items);
  }

  async function loadSavedHistory() {
    setHistoryLoading(true);
    try {
      const legacy = readHistory();
      if (legacy.length) {
        await historyApi('POST', '', legacy);
        try {
          localStorage.removeItem(HISTORY_KEY);
        } catch {
          // The server deduplicates legacy IDs if storage cannot be cleared.
        }
      }
      const saved = await historyApi('GET');
      updateHistory(() => saved);
      setHistoryError(false);
    } catch {
      setHistoryError(true);
    } finally {
      setHistoryLoading(false);
    }
  }

  useEffect(() => {
    void loadSavedHistory();
  }, []);

  function editListing(field, value) {
    const id = activeId;
    updateHistory(items => items.map(item => item.id === id ? { ...item, [field]: value } : item));
    enqueueHistory(() => historyApi('PATCH', '/' + id, { field, value }));
  }

  function removeListing(id) {
    if (!window.confirm('این آگهی از تاریخچه حذف شود؟')) return;
    enqueueHistory(async () => {
      await historyApi('DELETE', '/' + id);
      updateHistory(items => items.filter(item => item.id !== id));
      setActiveId(current => current === id ? null : current);
    });
  }

  async function openListing(item) {
    clearOutputs();
    setImage(null);
    setDetails({ ...initialDetails, ...item.details });
    setActiveId(item.id);
    if (!item.hasImage) return;

    const controller = new AbortController();
    request.current = controller;
    setBusy('restore');
    const [original, styled] = await Promise.allSettled([
      fetchHistoryPhoto(item.id, 'original', controller.signal),
      item.hasStudio ? fetchHistoryPhoto(item.id, 'studio', controller.signal) : null,
    ]);
    if (request.current !== controller) return;
    request.current = null;
    setBusy('');
    if (original.status === 'fulfilled') {
      const photo = original.value;
      const extension = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' }[photo.type];
      setImage(new File([photo], `product.${extension}`, { type: photo.type }));
    }
    if (styled.status === 'fulfilled') setStudio(styled.value);
    if (original.status === 'rejected' || styled.status === 'rejected') {
      setError(current => ({ ...current, image: 'بازیابی عکس آگهی انجام نشد. دوباره از تاریخچه بازش کن.' }));
    }
  }

  function clearOutputs({ keepListing = false } = {}) {
    request.current?.abort();
    request.current = null;
    setStudio(null);
    if (!keepListing) setActiveId(null);
    setPhotoReplaced(false);
    setBusy('');
    setError({ image: '', listing: '' });
    setValidateListing(false);
    setPhotoWarning(null);
  }

  async function selectImage(file) {
    if (!file) return;
    if (!/\.(jpe?g|png|webp)$/i.test(file.name) || file.size === 0 || file.size > 10 * 1024 * 1024) {
      setError(current => ({ ...current, image: 'یک تصویر JPEG، PNG یا WebP سالم تا ۱۰ مگابایت انتخاب کن.' }));
      return;
    }
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy('validate-image');
    try {
      await callApi('/api/images/validate', file, null, controller.signal);
      if (request.current !== controller) return;
      clearOutputs({ keepListing: true });
      setPhotoReplaced(true);
      setImage(file);
    } catch (failure) {
      if (!controller.signal.aborted) setError(current => ({ ...current, image: failure.message }));
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy('');
      }
    }
  }

  function reset() {
    clearOutputs();
    setImage(null);
    setDetails(initialDetails);
    if (fileInput.current) fileInput.current.value = '';
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function loadSample() {
    const controller = new AbortController();
    request.current?.abort();
    request.current = controller;
    setBusy('sample');
    try {
      const response = await fetch(SAMPLE, { signal: controller.signal });
      if (!response.ok || !response.headers.get('content-type')?.startsWith('image/')) {
        throw new Error('تصویر نمونه در دسترس نیست.');
      }
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      clearOutputs();
      setImage(new File([blob], 'headphones.jpg', { type: 'image/jpeg' }));
      setDetails({ ...initialDetails, category: 'هدفون بی‌سیم', condition: 'used' });
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(current => ({ ...current, image: failure.message }));
      }
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy('');
      }
    }
  }

  async function generate(kind) {
    if (!image || busy) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(kind);
    const panel = kind === 'studio' ? 'image' : 'listing';
    setError(current => ({ ...current, [panel]: '' }));
    try {
      const response = await callApi(
        kind === 'studio' ? '/api/studio' : '/api/listings',
        image, kind === 'listing' ? details : null, controller.signal,
      );
      const data = kind === 'studio' ? await response.blob() : await response.json();
      if (controller.signal.aborted) return;
      if (kind === 'studio') {
        setStudio(data);
        if (listing?.hasImage && !photoReplaced) {
          const form = new FormData();
          form.append('photo', data, 'studio.png');
          enqueueHistory(async () => {
            await historyApi('PUT', '/' + listing.id + '/studio', form);
            updateHistory(items => items.map(item => item.id === listing.id
              ? { ...item, hasStudio: true } : item));
          });
        }
      } else {
        const { photo_mismatch: mismatch, ...result } = data;
        if (mismatch === true) setPhotoWarning({ image, details, result });
        else storeListing(result);
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        const message = failure instanceof TypeError ? 'ارتباط با برنامه برقرار نشد.' : failure.message;
        setError(current => ({ ...current, [panel]: message }));
      }
    } finally {
      if (request.current === controller) {
        setBusy('');
        request.current = null;
      }
    }
  }

  function storeListing(data) {
    setPhotoWarning(null);
    const saved = {
      ...data,
      id: listing?.id ?? crypto.randomUUID(),
      createdAt: listing?.createdAt ?? Date.now(),
      featureText: data.features.join('\n'),
      priceSearchUrl: similarPriceSearch(details),
      details,
      hasImage: true,
      hasStudio: !!studio,
    };
    updateHistory(items => listing
      ? items.map(item => item.id === saved.id ? saved : item)
      : [saved, ...items]);
    const form = new FormData();
    form.append('record', JSON.stringify(saved));
    form.append('original', image);
    if (studio) form.append('studio', studio, 'studio.png');
    enqueueHistory(() => listing
      ? historyApi('PUT', '/' + saved.id + '/with-photos', form)
      : historyApi('POST', '/with-photos', form));
    setActiveId(saved.id);
    setPhotoReplaced(false);
    requestAnimationFrame(() => output.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  function saveListing() {
    const { title, description, featureText } = listing;
    const price = listing.price ?? referenceEstimate(listing);
    const disclaimer = listing.price ? listing.price_disclaimer : referenceDisclaimer;
    const parts = [title.trim(), description.trim(), featureText.trim()];
    if (price) {
      parts.push(
        `بازهٔ تقریبی: ${currency.format(price.min_toman)} تا ${currency.format(price.max_toman)} تومان`,
        `مبنا: ${price.basis}`,
        ...price.assumptions,
        disclaimer,
      );
    }
    download(new Blob([parts.filter(Boolean).join('\n\n')], { type: 'text/plain;charset=utf-8' }), 'listing.txt');
  }

  function field(name, label, placeholder, maxLength) {
    const required = name === 'category';
    return <label>{required ? <span className="required-label">{label}{requiredMark}</span> : label}<input
      required={required} aria-invalid={required && missingCategory}
      aria-describedby={required && missingCategory ? 'category-required' : undefined}
      value={details[name]} onChange={event => setDetails({ ...details, [name]: event.target.value })}
      placeholder={placeholder} maxLength={maxLength} dir="auto"
    />{required && missingCategory && <span id="category-required" className="error" role="alert">
      {details.category.trim() ? 'یه دسته‌بندی معتبر وارد کن، مثلاً «کوله‌پشتی».' : 'دسته‌بندی کالا رو وارد کن.'}
    </span>}</label>;
  }

  const modeMessage = {
    demo: 'حالت آزمایشی فعال است. تصویر به Groq ارسال نمی‌شود.',
    offline: 'ارتباط با بک‌اند برقرار نشد.',
    ollama: 'تحلیل عکس با مدل محلی روی همین سیستم انجام می‌شه.',
    groq: status.ready ? '' : 'برای تولید آگهی، کلید Groq را در فایل .env تنظیم کن.',
  }[status.mode] || '';

  return <>
    <header className="topbar">
      <div className="top-inner">
        <div className="brand">
          <span className="brand-icon" aria-hidden="true"><Camera size={23} strokeWidth={1.8} /></span>
          <span><strong>استودیو آگهی</strong><small dir="ltr">AI Listing Studio</small></span>
        </div>
        <div className="top-actions">
          <Button icon={History} className="outline" aria-expanded={historyOpen} aria-controls="listing-history"
            onClick={() => setHistoryOpen(open => !open)}>تاریخچه</Button>
          <Button icon={Plus} className="outline" disabled={!draftReady} onClick={reset}>آگهی جدید</Button>
        </div>
      </div>
    </header>
    <main>
      {draftError && <p className="error" role="alert">ذخیره یا بازیابی پیش‌نویس در این مرورگر انجام نشد.</p>}
      {historyError && <div className="error" role="alert">
        دسترسی به تاریخچه یا ذخیرهٔ تغییرات ناموفق بود.
        <Button className="outline" onClick={() => historyQueue.current.length ? flushHistory() : loadSavedHistory()}>
          تلاش دوباره
        </Button>
      </div>}
      <section id="listing-history" className="panel history-panel" aria-labelledby="history-title" hidden={!historyOpen}>
        <h2 id="history-title">تاریخچهٔ آگهی‌ها</h2>
        <p className="mode">متن، جزئیات و عکس آگهی‌ها در پایگاه دادهٔ محلی ذخیره می‌شن.</p>
        {historyLoading ? <p className="mode">در حال خواندن تاریخچه…</p> : history.length ? <>
          <ul className="history-list" tabIndex={0} aria-label="فهرست آگهی‌های ذخیره‌شده">
            {history.slice(0, historyLimit).map(item => <li key={item.id} aria-current={item.id === activeId ? 'true' : undefined}>
              <button type="button" className="history-label" disabled={!draftReady || !!busy || savingHistory} onClick={() => openListing(item)}>
                <strong dir="auto">{item.title.trim() || 'آگهی بدون عنوان'}</strong>
                {item.id === activeId && <span className="history-current">آگهی باز</span>}
                <time dateTime={new Date(item.createdAt).toISOString()}>{historyDate.format(item.createdAt)}</time>
              </button>
              <Button icon={Trash2} className="outline history-delete" disabled={!!busy} onClick={() => removeListing(item.id)}>حذف</Button>
            </li>)}
          </ul>
          {history.length > historyLimit && <Button className="outline history-more"
            onClick={() => setHistoryLimit(limit => limit + HISTORY_PAGE_SIZE)}>
            نمایش آگهی‌های قدیمی‌تر
          </Button>}
        </> : <p className="mode">هنوز آگهی‌ای ذخیره نشده است.</p>}
      </section>
      <div className="intro">
        <h1>آگهی فروش بساز</h1>
        <p>عکس کالا رو آماده کن، جزئیات رو بنویس و آگهی رو دانلود کن.</p>
      </div>
      <div className="workspace" inert={!draftReady}>
        <section className="panel photo-panel" aria-label="عکس محصول">
          <PanelTitle icon={Camera} title={<>عکس محصول{requiredMark}</>} note="عکس اصلی و نسخهٔ استودیویی" />
          <input ref={fileInput} type="file" accept=".jpg,.jpeg,.png,.webp" hidden
            onChange={event => {
              selectImage(event.target.files[0]);
              event.target.value = '';
            }}
          />
          {image ? <>
            <div className={`preview-grid ${studioUrl ? 'comparison' : ''}`}>
              <figure><img src={originalUrl || undefined} alt="عکس اصلی محصول" /><figcaption>عکس اصلی</figcaption></figure>
              {studioUrl && <figure><img src={studioUrl} alt="تصویر استودیویی محصول" /><figcaption>تصویر استودیویی</figcaption></figure>}
            </div>
            <div className="photo-actions">
              <Button icon={Sparkles} className="soft" disabled={!!busy} waiting={busy === 'studio'}
                onClick={() => generate('studio')}>{studio ? 'ساخت دوباره' : 'ساخت تصویر استودیویی'}</Button>
              {studio && <Button icon={ArrowDownToLine} className="outline"
                onClick={() => download(studio, 'studio.png')}>دانلود PNG</Button>}
              <Button className="plain" icon={ImagePlus} onClick={() => fileInput.current.click()}>تعویض عکس</Button>
            </div>
          </> : <>
            <button type="button" className={`dropzone ${dragging ? 'dragging' : ''}`}
              onClick={() => fileInput.current.click()} onDragOver={event => {
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)} onDrop={event => {
                event.preventDefault();
                setDragging(false);
                selectImage(event.dataTransfer.files[0]);
              }}>
              <span className="upload-icon"><ImageUp size={29} strokeWidth={1.5} /></span>
              <strong>عکس رو اینجا رها کن</strong>
              <span>یا از دستگاه انتخاب کن</span>
              <small>JPEG، PNG و WebP تا ۱۰ مگابایت</small>
            </button>
            <button type="button" className="sample" disabled={!!busy} onClick={loadSample}>
              <img src={SAMPLE} alt="" />
              <span><strong>با عکس نمونه امتحان کن</strong><small>هدفون بی‌سیم</small></span>
              {busy === 'sample' ? <LoaderCircle className="spin" size={18} /> : <ArrowLeft size={18} />}
            </button>
          </>}
          {missingImage && <p className="error" role="alert">برای تولید آگهی یه عکس انتخاب کن.</p>}
          {error.image && <p className="error" role="alert"><CircleAlert size={17} />{error.image}</p>}
        </section>

        <section className="panel details-panel" aria-label="جزئیات کالا">
          <PanelTitle icon={FileText} title="جزئیات کالا" note="اطلاعات دقیق‌تر به متن و برآورد قیمت کمک می‌کنه." />
          <form noValidate onSubmit={event => {
            event.preventDefault();
            setValidateListing(true);
            if (image && validCategory && details.condition && !pendingListing) generate('listing');
          }}>
            <div className="form-grid">
              {field('category', 'دسته‌بندی', 'مثلاً هدفون بی‌سیم', 100)}
              <label><span className="required-label">وضعیت کالا{requiredMark}</span><select required value={details.condition}
                aria-invalid={missingCondition} aria-describedby={missingCondition ? 'condition-required' : undefined}
                onChange={event => setDetails({ ...details, condition: event.target.value })}>
                <option value="" disabled>انتخاب وضعیت</option>
                <option value="unknown">نامشخص</option><option value="new">نو</option>
                <option value="like_new">در حد نو</option><option value="used">دست‌دوم</option>
                <option value="for_parts">برای قطعات</option>
              </select>{missingCondition && <span id="condition-required" className="error" role="alert">وضعیت کالا رو انتخاب کن.</span>}</label>
              {field('brand', 'برند', 'مثلاً Sony', 80)}
              {field('model', 'مدل', 'مثلاً WH-1000XM5', 80)}
            </div>
            <details className="extra">
              <summary>اطلاعات تکمیلی</summary>
              {field('city', 'شهر', 'مثلاً تهران', 80)}
              <label>یادداشت فروشنده<textarea rows={2} maxLength={1500} value={details.notes}
                placeholder="مثلاً جعبه و کابل همراه کالا هستند"
                onChange={event => setDetails({ ...details, notes: event.target.value })} /></label>
            </details>
            {modeMessage && <p className="mode" role="status">{modeMessage}</p>}
            {error.listing && <p className="error" role="alert"><CircleAlert size={17} />{error.listing}</p>}
            {pendingListing && <div className="error">
              <div>
                <p role="alert">این عکس احتمالاً با دسته‌بندی «{details.category}» هم‌خوانی نداره.</p>
                <div className="photo-actions">
                  <Button className="outline" onClick={() => fileInput.current.click()}>تغییر عکس</Button>
                  <Button className="soft" disabled={!!busy} onClick={() => storeListing(pendingListing.result)}>ادامه با همین عکس</Button>
                </div>
              </div>
            </div>}
            <button type="submit" className="button primary full" disabled={!!busy || historyLoading || !status.ready || !!pendingListing}>
              {busy === 'listing' ? <LoaderCircle className="spin" size={18} /> : <Sparkles size={18} />}
              {busy === 'listing' ? 'در حال ساخت آگهی' : listing ? 'تولید دوباره و جایگزینی متن' : 'تولید آگهی'}
            </button>
          </form>
        </section>
      </div>

      <section ref={output} className="panel result-panel" aria-label="آگهی آماده">
        <PanelTitle icon={FileText} title="متن آگهی" note={listing ? 'قبل از دانلود بررسی و ویرایش کن.' : 'بعد از تولید، متن قابل ویرایش اینجا نمایش داده می‌شود.'} />
        {listing && <div className="result-grid">
          <div className="editor">
            {listing.demo && <p className="mode">این آگهی خروجی نمونه است.</p>}
            <label>عنوان<input value={listing.title} maxLength={270}
              onChange={event => editListing('title', event.target.value)} /></label>
            <label>توضیحات<textarea rows={6} value={listing.description} maxLength={3000}
              onChange={event => editListing('description', event.target.value)} /></label>
            <label>ویژگی‌ها<textarea rows={3} placeholder="هر ویژگی را در یک خط بنویس."
              value={listing.featureText} maxLength={2000}
              onChange={event => editListing('featureText', event.target.value)} /></label>
            <Button icon={ArrowDownToLine} className="primary" onClick={saveListing}>دانلود TXT</Button>
          </div>
          <aside className="price">
            <h3>بازهٔ تخمینی قیمت</h3>
            {listing.price ? <>
              <strong className="amount">{currency.format(listing.price.min_toman)} تا {currency.format(listing.price.max_toman)} تومان</strong>
              <p>{listing.price.basis}</p>
              <p>اطمینان {listing.price.confidence === 'medium' ? 'متوسط' : 'پایین'}</p>
              {listing.price.assumptions.length > 0 && <ul>{listing.price.assumptions.map((item, index) => <li key={index}>{item}</li>)}</ul>}
              <p className="mode">{listing.price_disclaimer}</p>
            </> : !reference && !referenceEstimate(listing) && <p>{priceMessages[listing.price_status]}</p>}
            {!listing.price && referencePercentages[listing.details?.condition] &&
              <ReferencePricing key={listing.id} listing={listing}
                onChange={value => editListing('reference_price_toman', value)} />}
            {!listing.price && !referencePercentages[listing.details?.condition] &&
              <p className="mode">برای محاسبه با قیمت مرجع، وضعیت کالا رو مشخص کن و آگهی رو دوباره بساز.</p>}
            {listing.questions.length > 0 && <ul>{listing.questions.map(question => <li key={question}>{question}</li>)}</ul>}
            {reference && <section aria-label="نمونه‌های تاریخی">
                <h4>دموی قیمت با نمونه‌های تاریخی</h4>
                <strong className="amount">میانه: {currency.format(reference.median)} تومان</strong>
                <p>بازه: {currency.format(reference.min)} تا {currency.format(reference.max)} تومان</p>
                <p>{reference.notice}</p>
                <p>تاریخ بررسی منابع: {reference.checked_on}</p>
                <ul>{reference.samples.map(sample => <li key={sample.url}>
                  <a href={sample.url} target="_blank" rel="noopener noreferrer">
                    {sample.label} — {currency.format(sample.price)} تومان ↗
                  </a>
                </li>)}</ul>
              </section>}
            {listing.priceSearchUrl && (
              <a className="button outline price-search" href={listing.priceSearchUrl}
                target="_blank" rel="noopener noreferrer"
                aria-label="دیدن قیمت‌های مشابه در گوگل، در زبانهٔ جدید">
                <ExternalLink size={17} aria-hidden="true" />
                دیدن قیمت‌های مشابه
              </a>
            )}
          </aside>
        </div>}
      </section>
    </main>
  </>;
}

createRoot(document.getElementById('root')).render(<App />);
