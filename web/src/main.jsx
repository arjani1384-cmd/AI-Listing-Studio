import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ArrowDownToLine, ArrowLeft, Camera, CircleAlert, ClipboardCopy, CopyPlus, FileText, History, ImagePlus, ImageUp,
  LoaderCircle, LogOut, Plus, Sparkles, Trash2,
} from 'lucide-react';
import { listServerDrafts, readDrafts, readServerDraft, saveDraft, syncServerDraft } from './draft';
import Auth from './auth';
import { validateLocalImage } from './image-selection.mjs';
import { appendPhotoReference, networkFailure } from './image-transfer.mjs';
import { prepareHistorySave, replaceHistoryRecord } from './history-identity.mjs';
import StudioAdjustments, { composeStudio, studioDefaults } from './studio-adjustments';
import categories from './categories.json';
import './style.css';

const initialDetails = { category: '', categoryGroup: '', categoryType: '', brand: '', model: '', condition: '', city: '', notes: '' };
const SAMPLE = '/sample-headphones.jpg';
const HISTORY_KEY = 'ai-listing-studio.listing-history.v1';
const HISTORY_PAGE_SIZE = 20;
const HISTORY_OPEN_KEY = 'ai-listing-studio.history-open';

function readHistoryPreference() {
  try {
    return localStorage.getItem(HISTORY_OPEN_KEY) === 'true';
  } catch {
    return false;
  }
}

async function historyApi(method, suffix = '', body, accountId, signal) {
  const multipart = body instanceof FormData;
  const response = await fetch('/api/history' + suffix, {
    method,
    headers: { ...(body === undefined || multipart ? {} : { 'Content-Type': 'application/json' }),
      ...(accountId === undefined ? {} : { 'X-Studio-Account': String(accountId) }) },
    signal,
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
const historyEditDate = new Intl.DateTimeFormat('fa-IR', { dateStyle: 'medium', timeStyle: 'medium' });

function readHistory() {
  try {
    const items = JSON.parse(localStorage.getItem(HISTORY_KEY) ?? '[]');
    return Array.isArray(items) ? items.filter(item =>
      typeof item?.id === 'string' &&
      typeof item.createdAt === 'number' && Math.abs(item.createdAt) <= 8.64e15 &&
      typeof item.title === 'string' &&
      typeof item.description === 'string' &&
      typeof item.featureText === 'string'
    ) : [];
  } catch {
    return [];
  }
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

function AccountMenu({ plan, onLogout }) {
  const menu = useRef(null);
  const trigger = useRef(null);
  const [avatar, setAvatar] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const avatarUrl = usePreview(avatar);
  const { username, paid, until } = plan;

  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/auth/avatar', { signal: controller.signal, cache: 'no-store' })
      .then(response => response.status === 200 ? response.blob() : null)
      .then(blob => { if (!controller.signal.aborted) setAvatar(current => current ?? blob); })
      .catch(() => {});
    function closeOutside(event) {
      if (!menu.current?.contains(event.target)) menu.current?.removeAttribute('open');
    }
    document.addEventListener('pointerdown', closeOutside);
    return () => {
      controller.abort();
      document.removeEventListener('pointerdown', closeOutside);
    };
  }, []);

  async function changeAvatar(event) {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    setError('');
    if (file.size > 5 * 1024 * 1024) {
      setError('حجم عکس پروفایل باید حداکثر ۵ مگابایت باشد.');
      return;
    }
    const body = new FormData();
    body.append('image', file);
    setSaving(true);
    try {
      const response = await fetch('/api/auth/avatar', { method: 'PUT', body });
      if (!response.ok) {
        const { detail } = await response.json().catch(() => ({}));
        throw new Error(typeof detail === 'string' ? detail : 'ذخیرهٔ عکس انجام نشد.');
      }
      setAvatar(await response.blob());
    } catch (failure) {
      setError(failure instanceof TypeError ? 'اتصال به برنامه برقرار نشد.' : failure.message);
    } finally {
      setSaving(false);
    }
  }

  const avatarContent = avatarUrl ? <img src={avatarUrl} alt="" /> : username?.[0] || '؟';
  return <details className="account-menu" ref={menu} onKeyDown={event => {
    if (event.key === 'Escape' && menu.current.open) {
      menu.current.open = false;
      trigger.current.focus();
    }
  }}>
    <summary className="account-avatar" aria-label="حساب کاربری" ref={trigger}>
      <span aria-hidden="true">{avatarContent}</span>
    </summary>
    <div className="account-popover">
      <div className="account-identity">
        <span className="account-avatar" aria-hidden="true">{avatarContent}</span>
        <div>
          <strong><bdi>{username}</bdi></strong>
          <small>{paid ? `اشتراک فعال تا ${new Date(until * 1000).toLocaleDateString('fa-IR')}` : 'حساب رایگان'}</small>
        </div>
      </div>
      <label className="button outline account-upload">
        <ImagePlus size={17} aria-hidden="true" />
        {saving ? 'در حال ذخیره…' : avatar ? 'تغییر عکس پروفایل' : 'افزودن عکس پروفایل'}
        <input type="file" accept="image/jpeg,image/png,image/webp" disabled={saving} onChange={changeAvatar} />
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      {plan.isAdmin && <a className="button outline" href="#/admin">پنل مدیریت</a>}
      <Button className="plain" icon={LogOut} onClick={onLogout}>خروج از حساب</Button>
    </div>
  </details>;
}

function DraftRow({ draft, current, disabled, onOpen, onDelete }) {
  const localUrl = usePreview(draft.studio || draft.image);
  const remotePhoto = !draft.local && (draft.hasStudio ? 'studio' : draft.hasImage ? 'original' : '');
  const url = localUrl || (remotePhoto ? `/api/drafts/${draft.id}/photos/${remotePhoto}?version=${draft.version}` : '');
  const name = [draft.details?.category, draft.details?.brand, draft.details?.model].filter(Boolean).join(' ');
  return <li aria-current={current ? 'true' : undefined}>
    <button className="history-label archive-item" type="button" disabled={disabled} onClick={onOpen}>
      <span className="archive-thumb" aria-hidden="true">
        <FileText size={20} />
        {url && <img key={url} src={url} alt="" loading="lazy"
          onError={event => { event.currentTarget.hidden = true; }} />}
      </span>
      <span><strong dir="auto">{name || 'پیش‌نویس بدون نام'}</strong>
        {draft.conflict && <small className="archive-category">برای ادامه یک نسخهٔ جدا باز کن</small>}
        <time dateTime={new Date(draft.updatedAt).toISOString()}>{historyDate.format(draft.updatedAt)}</time>
      </span>
    </button>
    <Button icon={Trash2} className="outline history-delete" disabled={disabled} onClick={onDelete}>حذف</Button>
  </li>;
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

async function callApi(path, image, details, signal, accountId) {
  const form = new FormData();
  await appendPhotoReference(form, 'image', image, signal, true, accountId);
  if (details) form.append('details', JSON.stringify(details));
  const response = await fetch(path, { method: 'POST', body: form, signal, headers: { 'X-Studio-Account': String(accountId) } });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const failure = networkFailure(response);
    if (typeof error.detail === 'string') failure.message = error.detail;
    throw failure;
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

function ListingExport({ listing }) {
  const [variant, setVariant] = useState('full');
  const [shortEdit, setShortEdit] = useState(null);
  const [copyResult, setCopyResult] = useState(null);
  const title = listing.title.trim();
  const description = listing.description.trim();
  const full = [title, description, listing.featureText.trim()].filter(Boolean).join('\n\n');
  const firstLine = description.split(/\r?\n/, 1)[0].trim();
  const excerpt = firstLine.length > 240
    ? firstLine.slice(0, 240).replace(/\s+\S*$/, '').trimEnd() + '…'
    : firstLine;
  const suggestedShort = [title, excerpt].filter(Boolean).join('\n\n');
  const preview = variant === 'short' ? shortEdit ?? suggestedShort : full;
  const ready = Boolean(preview.trim());
  const copyStatus = copyResult?.variant === variant && copyResult?.text === preview
    ? copyResult.status : '';

  async function copyListing() {
    setCopyResult(null);
    const copied = { variant, text: preview };
    try {
      await navigator.clipboard.writeText(preview);
      setCopyResult({ ...copied, status: 'copied' });
    } catch {
      setCopyResult({ ...copied, status: 'failed' });
    }
  }

  return <section className="listing-export" aria-labelledby="listing-export-title">
    <h3 id="listing-export-title">پیش‌نمایش خروجی</h3>
    <div className="listing-output-actions" role="group" aria-label="نسخهٔ خروجی">
      <Button className="outline" aria-pressed={variant === 'full'}
        onClick={() => { setVariant('full'); setCopyResult(null); }}>کامل</Button>
      <Button className="outline" aria-pressed={variant === 'short'}
        onClick={() => { setVariant('short'); setCopyResult(null); }}>کوتاه</Button>
    </div>
    <label>{variant === 'short' ? 'متن کوتاه قابل ویرایش' : 'متن کامل برای انتشار'}
      <textarea rows={variant === 'short' ? 4 : 6} dir="auto" value={preview}
        readOnly={variant === 'full'} onChange={event => {
          setShortEdit(event.target.value);
          setCopyResult(null);
        }} />
    </label>
    {variant === 'short' && shortEdit !== null && <Button className="plain"
      onClick={() => { setShortEdit(null); setCopyResult(null); }}>بازگردانی متن کوتاه پیشنهادی</Button>}
    <div className="listing-output-actions">
      <Button icon={ClipboardCopy} className="primary" disabled={!ready} onClick={copyListing}>کپی متن آگهی</Button>
      <Button icon={ArrowDownToLine} className="outline" disabled={!ready}
        onClick={() => download(new Blob([preview], { type: 'text/plain;charset=utf-8' }),
          variant === 'short' ? 'listing-short.txt' : 'listing.txt')}>دانلود TXT</Button>
    </div>
    <div aria-live="polite">
      {copyStatus === 'copied' && <p className="mode">متن آگهی کپی شد.</p>}
      {copyStatus === 'failed' && <p className="error">کپی انجام نشد. متن را انتخاب کن یا فایل TXT را دانلود کن.</p>}
    </div>
  </section>;
}

function QuotaCounter({ icon: Icon, label, quota, paid }) {
  const exhausted = !paid && quota.remaining === 0;
  return <section className="quota-counter">
    <div className="quota-overview">
      <span className="icon-chip quota-icon" aria-hidden="true"><Icon size={17} /></span>
      <div className="quota-reading">
        <div className="quota-label">
          <h3>{label}</h3>
          {exhausted && <span className="quota-empty">سهمیه تمام شد</span>}
        </div>
        <p role="status">{paid ? <span className="quota-unlimited">نامحدود</span> :
          `${quota.remaining.toLocaleString('fa-IR')} از ${quota.limit.toLocaleString('fa-IR')} باقی‌مانده`}</p>
      </div>
      {!paid && <span className="quota-markers" aria-hidden="true">
        {Array.from({ length: quota.limit }, (_, index) =>
          <span key={index} data-available={index < quota.remaining} />)}
      </span>}
    </div>
    {!paid && <details className="quota-details">
      <summary>ریز مصرف {label}</summary>
      <div className="quota-details-body">
        {quota.usage.length > 0 ? <ul>{quota.usage.map((entry, index) => <li key={index}>
          {entry.title && <>{entry.title} — </>}
          {new Date(entry.time * 1000).toLocaleString('fa-IR')}
        </li>)}</ul> : <p>هنوز مصرفی ثبت نشده</p>}
        <p>هر تولید موفق، حتی تولید دوباره، از سهمیهٔ همان قابلیت کم می‌شود.</p>
      </div>
    </details>}
  </section>;
}

function QuotaExhaustionDialog({ notice, subscriptionUrl, onDismiss }) {
  const dialog = useRef(null);
  const [showContact, setShowContact] = useState(false);
  useEffect(() => { dialog.current.showModal(); }, []);

  const listing = notice.kind === 'listing';
  const label = listing ? 'متن آگهی' : 'تصویر استودیویی';
  const otherLabel = listing ? 'ساخت تصویر استودیویی' : 'تولید متن آگهی';
  return <dialog ref={dialog} className="panel quota-dialog" aria-labelledby="quota-dialog-title"
    aria-describedby="quota-dialog-message" onClose={onDismiss}>
    <h2 id="quota-dialog-title">سهمیهٔ رایگان {label} تمام شد</h2>
    <p id="quota-dialog-message">
      {notice.otherRemaining > 0
        ? `برای ${otherLabel} هنوز ${notice.otherRemaining.toLocaleString('fa-IR')} فرصت داری.`
        : 'با اشتراک فعال می‌تونی به تولید ادامه بدی.'}
    </p>
    {showContact && <p role="status">برای تهیهٔ اشتراک با مدیر استودیو تماس بگیر.</p>}
    <div className="quota-dialog-actions">
      {subscriptionUrl
        ? <a className="button primary" href={subscriptionUrl} onClick={() => dialog.current.close()}>مشاهدهٔ اشتراک</a>
        : <Button className="primary" onClick={() => setShowContact(true)}>مشاهدهٔ اشتراک</Button>}
      <Button className="outline" autoFocus onClick={() => dialog.current.close()}>متوجه شدم</Button>
    </div>
  </dialog>;
}

function App({ onLogout, accountId, plan, refresh }) {
  const [details, setDetails] = useState(initialDetails);
  const [photoReplaced, setPhotoReplaced] = useState(false);
  const [image, setImage] = useState(null);
  const [studio, setStudio] = useState(null);
  const [quotaNotice, setQuotaNotice] = useState(null);
  const [history, setHistory] = useState([]);
  const [archiveQuery, setArchiveQuery] = useState({ q: '', group: '', kind: '', offset: 0 });
  const [archive, setArchive] = useState(null);
  const [historyLoading, setHistoryLoading] = useState(true);
  const historyQueue = useRef([]);
  const historySaving = useRef(false);
  const historyController = useRef(new AbortController());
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
  const [drafts, setDrafts] = useState([]);
  const [draftOpen, setDraftOpen] = useState(false);
  const [draftId, setDraftId] = useState(() => crypto.randomUUID());
  const pendingDrafts = useRef(new Set());
  const draftVersions = useRef(new Map());
  const dirtyDrafts = useRef(new Map());
  const draftController = useRef(null);
  const draftMounted = useRef(false);
  const draftLoaded = useRef(false);
  const draftOpeningRef = useRef(false);
  const [draftSyncing, setDraftSyncing] = useState(false);
  const [draftOnline, setDraftOnline] = useState(navigator.onLine);
  const draftTimer = useRef(null);
  const draftFailures = useRef(0);
  const loadedDraft = useRef(null);
  const [draftSyncError, setDraftSyncError] = useState(false);
  const [draftOpening, setDraftOpening] = useState(false);
  const listing = history.find(item => item.id === activeId);
  const [busy, setBusyState] = useState('');
  const busyRef = useRef('');
  const [error, setError] = useState({ image: '', listing: '' });
  const [validateListing, setValidateListing] = useState(false);
  const selectedGroup = categories[details.categoryGroup];
  const legacyCategory = !details.categoryGroup && !details.categoryType && /\p{L}/u.test(details.category);
  const validCategory = legacyCategory || Boolean(selectedGroup &&
    (details.categoryType === 'other'
      ? /\p{L}/u.test(details.category)
      : selectedGroup.types[details.categoryType]));
  const missingCategory = validateListing && !validCategory;
  const [photoWarning, setPhotoWarning] = useState(null);
  const pendingListing = photoWarning && photoWarning.image === image && photoWarning.details === details ? photoWarning : null;
  const missingCondition = validateListing && !details.condition;
  const missingImage = validateListing && !image;
  const [dragging, setDragging] = useState(false);
  const [status, setStatus] = useState({ mode: '', ready: false });
  const [pendingImage, setPendingImage] = useState(null);
  const originalUrl = usePreview(image);
  const studioUrl = usePreview(studio);
  const [studioCutout, setStudioCutout] = useState(null);
  const [studioSettings, setStudioSettings] = useState(studioDefaults);
  const [adjustStudio, setAdjustStudio] = useState(false);
  const fileInput = useRef(null);
  const similarNotice = useRef(null);
  const [similarDraft, setSimilarDraft] = useState(false);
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
      historyController.current.abort();
    };
  }, []);

  function restoreDraft(draft) {
    setPendingImage(null);
    loadedDraft.current = draft;
    if (draft.version) draftVersions.current.set(draft.id, draft.version);
    setDraftId(draft.id);
    setDetails({ ...initialDetails, ...draft.details });
    setImage(draft.image ?? null);
    setPhotoReplaced(draft.photoReplaced ?? false);
    setStudio(draft.studio ?? null);
    setStudioCutout(draft.studioCutout ?? null);
    setStudioSettings(draft.studioSettings ?? studioDefaults);
    setActiveId(draft.activeId ?? null);
  }

  // The local draft is saved first. Network work is debounced, serialized and
  // interrupted whenever a foreground operation takes priority.
  function canSyncDrafts() {
    return draftMounted.current && draftLoaded.current && navigator.onLine &&
      !busyRef.current && !draftOpeningRef.current && !historySaving.current;
  }

  function hasSyncWork() {
    return [...dirtyDrafts.current.values()].some(record => !record.conflict && !record.syncBlocked);
  }

  function scheduleDraftSync(delay = 2000) {
    clearTimeout(draftTimer.current);
    if (canSyncDrafts() && hasSyncWork() && !draftController.current) {
      draftTimer.current = setTimeout(() => { void syncDrafts(); }, delay);
    }
  }

  function pauseDraftSync() {
    clearTimeout(draftTimer.current);
    draftController.current?.abort();
  }

  function setBusy(value) {
    busyRef.current = value;
    if (value) pauseDraftSync();
    setBusyState(value);
    if (!value) scheduleDraftSync();
  }

  async function syncDrafts(manual = false) {
    if (manual) {
      draftFailures.current = 0;
      for (const record of dirtyDrafts.current.values()) record.syncBlocked = false;
    }
    clearTimeout(draftTimer.current);
    if (!canSyncDrafts() || draftController.current || !hasSyncWork()) return;
    const controller = new AbortController();
    draftController.current = controller;
    setDraftSyncing(true);
    let failed = false;
    let retry = false;
    try {
      for (const id of [...dirtyDrafts.current.keys()]) {
        if (!canSyncDrafts() || controller.signal.aborted) break;
        const record = dirtyDrafts.current.get(id);
        if (!record || record.conflict || record.syncBlocked) continue;
        // Persist the client-generated version BEFORE uploading. If the response
        // is lost, it identifies our own write rather than another device's edit.
        if (!record.deleted) {
          record.writeVersion ||= crypto.randomUUID();
          record.pendingVersions = [...new Set([...(record.pendingVersions || []), record.writeVersion])];
          try { await saveDraft(accountId, id, record); }
          catch { if (draftMounted.current) setDraftError(true); }
        }
        if (dirtyDrafts.current.get(id) !== record || !canSyncDrafts() || controller.signal.aborted) continue;
        const timeout = setTimeout(() => controller.abort('timeout'), 90000);
        try {
          let version;
          try {
            version = await syncServerDraft(accountId, record, draftVersions.current.get(id) ?? record.version, controller.signal);
          } catch (failure) {
            if (!failure.conflict || controller.signal.aborted) throw failure;
            const remote = (await listServerDrafts(controller.signal)).find(item => item.id === id);
            if (remote && record.pendingVersions?.includes(remote.version)) {
              // A prior interrupted request of ours actually committed. Retry
              // against that exact version; normal optimistic locking still applies.
              draftVersions.current.set(id, remote.version);
              const latest = dirtyDrafts.current.get(id);
              if (latest) {
                latest.version = remote.version;
                await saveDraft(accountId, id, latest);
              }
              retry = true;
              continue;
            }
            if (dirtyDrafts.current.get(id) !== record) continue;
            if (record.deleted) {
              await saveDraft(accountId, id, null);
              if (dirtyDrafts.current.get(id) === record) {
                dirtyDrafts.current.delete(id);
                if (remote) {
                  draftVersions.current.set(id, remote.version);
                  if (draftMounted.current) setDrafts(items => [...items.filter(item => item.id !== id), remote]);
                }
              }
            } else {
              record.conflict = true;
              await saveDraft(accountId, id, record);
              if (draftMounted.current) setDrafts(items => items.map(item => item.id === id ? { ...item, conflict: true } : item));
            }
            failed = true;
            continue;
          }
          if (version) draftVersions.current.set(id, version);
          const latest = dirtyDrafts.current.get(id);
          if (latest !== record) {
            if (latest && version) {
              latest.version = version;
              latest.pendingVersions = [];
              await saveDraft(accountId, id, latest);
            }
            continue;
          }
          const clean = { ...record, dirty: false, version, pendingVersions: [], writeVersion: undefined };
          await saveDraft(accountId, id, record.deleted ? null : clean);
          if (dirtyDrafts.current.get(id) === record) {
            dirtyDrafts.current.delete(id);
            if (!record.deleted && draftMounted.current) {
              setDrafts(items => items.map(item => item.id === id ? clean : item));
            }
          }
        } catch (failure) {
          if (controller.signal.aborted && controller.signal.reason !== 'timeout') break;
          failed = true;
          retry = true;
          // Invalid inputs/authentication are not retried in a tight loop.
          if (failure.retryable === false || draftFailures.current >= 2) record.syncBlocked = true;
          if (controller.signal.aborted) break;
        } finally {
          clearTimeout(timeout);
        }
      }
    } finally {
      if (draftController.current === controller) draftController.current = null;
      if (draftMounted.current) {
        setDraftSyncing(false);
        setDraftSyncError(failed || [...dirtyDrafts.current.values()].some(item => item.conflict || item.syncBlocked));
        if (failed) draftFailures.current += 1;
        else if (!controller.signal.aborted) draftFailures.current = 0;
        scheduleDraftSync(failed ? Math.min(60000, 15000 * 2 ** (draftFailures.current - 1)) : retry ? 500 : 2000);
      }
    }
  }

  useEffect(() => {
    let mounted = true;
    draftMounted.current = true;
    draftLoaded.current = false;
    Promise.allSettled([readDrafts(accountId), listServerDrafts()]).then(async ([local, remote]) => {
      if (!mounted) return;
      const records = new Map((remote.value || []).map(record => [record.id, record]));
      for (const record of local.value || []) {
        const item = { ...record, local: true, dirty: record.dirty ?? !record.version };
        if (item.dirty) {
          dirtyDrafts.current.set(item.id, item);
          if (item.deleted) records.delete(item.id);
          else records.set(item.id, item);
        } else if (remote.status === 'rejected' || records.get(item.id)?.version === item.version) {
          records.set(item.id, item);
        }
      }
      const sorted = [...records.values()].sort((first, second) => second.updatedAt - first.updatedAt);
      setDrafts(sorted);
      setDraftError(local.status === 'rejected');
      setDraftSyncError(remote.status === 'rejected');
      if (sorted[0]) {
        try {
          const record = await readServerDraft(sorted[0]);
          if (mounted) {
            restoreDraft(record);
            await saveDraft(accountId, record.id, { ...record, dirty: record.dirty ?? false });
          }
        } catch {
          if (mounted) setDraftError(true);
        }
      }
      if (mounted) {
        draftLoaded.current = true;
        setDraftReady(true);
        scheduleDraftSync();
      }
    });
    const retry = () => {
      setDraftOnline(true);
      draftFailures.current = 0;
      for (const record of dirtyDrafts.current.values()) record.syncBlocked = false;
      scheduleDraftSync(500);
    };
    const offline = () => { setDraftOnline(false); pauseDraftSync(); };
    window.addEventListener('online', retry);
    window.addEventListener('offline', offline);
    return () => {
      mounted = false;
      draftMounted.current = false;
      draftLoaded.current = false;
      pauseDraftSync();
      window.removeEventListener('online', retry);
      window.removeEventListener('offline', offline);
    };
  }, [accountId]);

  const restoringPhotos = busy === 'restore';
  useEffect(() => {
    if (!draftReady || !draftId || activeId || restoringPhotos
      || pendingDrafts.current.has(draftId)) return;
    if (!image && !Object.keys(initialDetails).some(key => details[key] !== initialDetails[key])) return;
    const loaded = loadedDraft.current;
    if (loaded?.id === draftId && loaded.details && image === loaded.image && studio === loaded.studio
      && studioCutout === (loaded.studioCutout ?? null)
      && Object.keys(initialDetails).every(key => details[key] === (loaded.details[key] ?? initialDetails[key]))) {
      loadedDraft.current = null;
      return;
    }
    const previous = dirtyDrafts.current.get(draftId);
    const record = { id: draftId, updatedAt: Date.now(), details, image, studio, studioCutout,
      studioSettings, photoReplaced, local: true, dirty: true, version: draftVersions.current.get(draftId),
      pendingVersions: previous?.pendingVersions || [], writeVersion: crypto.randomUUID(), conflict: previous?.conflict };
    setDrafts(items => [record, ...items.filter(item => item.id !== draftId)]);
    dirtyDrafts.current.set(draftId, record);
    saveDraft(accountId, draftId, record)
      .then(() => setDraftError(false), () => setDraftError(true));
    scheduleDraftSync();
  }, [accountId, draftReady, draftId, restoringPhotos, details, image, studio, studioCutout, studioSettings, activeId, photoReplaced]);

  async function deleteDraft(id) {
    const previous = dirtyDrafts.current.get(id);
    const current = drafts.find(item => item.id === id);
    const record = { id, dirty: true, deleted: true, version: draftVersions.current.get(id) ?? current?.version,
      pendingVersions: previous?.pendingVersions || [] };
    dirtyDrafts.current.set(id, record);
    pauseDraftSync();
    try {
      await saveDraft(accountId, id, record);
      setDrafts(items => items.filter(item => item.id !== id));
      setDraftError(false);
      return true;
    } catch {
      if (dirtyDrafts.current.get(id) === record) {
        if (previous) dirtyDrafts.current.set(id, previous);
        else dirtyDrafts.current.delete(id);
      }
      setDraftError(true);
      return false;
    } finally {
      scheduleDraftSync(500);
    }
  }

  async function openDraft(draft, asCopy = false) {
    draftOpeningRef.current = true;
    pauseDraftSync();
    setDraftOpening(true);
    try {
      const record = await readServerDraft(draft);
      clearOutputs();
      if (asCopy) {
        const remote = (await listServerDrafts()).find(item => item.id === draft.id);
        const id = crypto.randomUUID();
        restoreDraft({ ...record, id, version: null });
        loadedDraft.current = null;
        await saveDraft(accountId, draft.id, null);
        dirtyDrafts.current.delete(draft.id);
        setDrafts(items => [...items.filter(item => item.id !== draft.id), ...(remote ? [remote] : [])]);
      } else {
        restoreDraft(record);
        await saveDraft(accountId, record.id, { ...record, dirty: record.dirty ?? false });
      }
      setDraftOpen(false);
    } catch {
      setDraftError(true);
    } finally {
      draftOpeningRef.current = false;
      setDraftOpening(false);
      scheduleDraftSync();
    }
  }

  async function flushHistory() {
    if (historySaving.current) return;
    historySaving.current = true;
    pauseDraftSync();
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
      scheduleDraftSync();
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

  const [importMessage, setImportMessage] = useState('');
  const [importing, setImporting] = useState(false);
  async function importGuestHistory() {
    setImporting(true);
    try {
      const response = await fetch('/api/auth/import-guest-history', { method: 'POST' });
      if (!response.ok) throw new Error();
      const { moved } = await response.json();
      setImportMessage(moved ? 'آگهی‌های مهمان به تاریخچهٔ این حساب منتقل شدند.' : 'آگهی تازه‌ای برای انتقال پیدا نشد.');
      await loadSavedHistory();
      await refresh();
    } catch {
      setImportMessage('انتقال تاریخچه انجام نشد. دوباره تلاش کن.');
    } finally {
      setImporting(false);
    }
  }

  async function loadSavedHistory() {
    setHistoryLoading(true);
    try {
      const legacy = accountId === 1 ? readHistory() : [];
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

  useEffect(() => {
    if (!historyOpen || historyLoading || savingHistory) return;
    let cancelled = false;
    const url = '/archive?' + new URLSearchParams(archiveQuery);
    const timer = setTimeout(async () => {
      try {
        const result = await historyApi('GET', url);
        if (!cancelled) setArchive(result);
      } catch {
        if (!cancelled) setArchive({ error: true });
      }
    }, 180);
    return () => { cancelled = true; clearTimeout(timer); };
  }, [archiveQuery, historyOpen, historyLoading, savingHistory, history]);

  function changeArchive(changes) {
    setArchive(null);
    setArchiveQuery(current => ({ ...current, offset: 0, ...changes }));
  }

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
      // A deliberately deleted draft-backed listing must never reuse its tombstone.
      setDraftId(current => current === id ? crypto.randomUUID() : current);
    });
  }

  async function openListing(item) {
    clearOutputs();
    setDraftId(null);
    setImage(null);
    setDetails({ ...initialDetails, ...item.details });
    setActiveId(item.id);
    requestAnimationFrame(() => output.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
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
    setPendingImage(null);
    if (!keepListing) setSimilarDraft(false);
    request.current?.abort();
    request.current = null;
    setStudio(null);
    setStudioCutout(null);
    setStudioSettings(studioDefaults);
    setAdjustStudio(false);
    if (!keepListing) setActiveId(null);
    setPhotoReplaced(false);
    setBusy('');
    setError({ image: '', listing: '' });
    setValidateListing(false);
    setPhotoWarning(null);
  }

  async function selectImage(file) {
    if (!file) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setPendingImage(file);
    setError(current => ({ ...current, image: '' }));
    setBusy('validate-image');

    try {
      await validateLocalImage(file);
      if (request.current !== controller || controller.signal.aborted) return;
      clearOutputs({ keepListing: true });
      setPhotoReplaced(true);
      setImage(file);
    } catch (failure) {
      if (request.current !== controller || controller.signal.aborted) return;
      setPendingImage(null);
      setError(current => ({ ...current, image: failure.message || 'بررسی عکس انجام نشد.' }));
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy('');
      }
    }
  }

  function cancelImageUpload() {
    if (busy === 'validate-image') {
      request.current?.abort();
      request.current = null;
      setBusy('');
    }
    setPendingImage(null);
    setError(current => ({ ...current, image: '' }));
  }

  function reset() {
    clearOutputs();
    setDraftId(crypto.randomUUID());
    setImage(null);
    setDetails(initialDetails);
    if (fileInput.current) fileInput.current.value = '';
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function createSimilarListing(item) {
    if (!item.details || !draftReady || busy || savingHistory) return;
    const { category, categoryGroup, categoryType, brand, model } = item.details;
    clearOutputs();
    setDraftId(crypto.randomUUID());
    setImage(null);
    if (fileInput.current) fileInput.current.value = '';
    setDetails({
      ...initialDetails, category: category || '', categoryGroup: categoryGroup || '',
      categoryType: categoryType || '', brand: brand || '', model: model || '',
    });
    setSimilarDraft(true);
    requestAnimationFrame(() => {
      similarNotice.current?.focus({ preventScroll: true });
      similarNotice.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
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
      setDraftId(crypto.randomUUID());
      setImage(new File([blob], 'headphones.jpg', { type: 'image/jpeg' }));
      setDetails({ ...initialDetails, categoryGroup: 'digital', categoryType: 'headphones',
        category: categories.digital.types.headphones, condition: 'used' });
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

  const { listing: listingQuota, studio: studioQuota } = plan.quotas;
  const listingExhausted = !plan.paid && listingQuota.remaining === 0;
  const studioExhausted = !plan.paid && studioQuota.remaining === 0;
  const draftSyncPending = drafts.some(draft => draft.dirty);
  const currentDraftSaved = !activeId && drafts.some(draft => draft.id === draftId && !draft.dirty && draft.version);

  function updateStudioPhoto(photo) {
    setStudio(photo);
    if (!listing?.hasImage || photoReplaced) return;
    enqueueHistory(async () => {
      const form = new FormData();
      const signal = historyController.current.signal;
      await appendPhotoReference(form, 'photo', photo, signal, false, accountId);
      await historyApi('PUT', '/' + listing.id + '/studio', form, accountId, signal);
      updateHistory(items => items.map(item => item.id === listing.id
        ? { ...item, hasStudio: true } : item));
    });
  }

  async function generate(kind) {
    if (!image || pendingImage || busy || historySaving.current || (kind === 'studio' ? studioExhausted : listingExhausted)) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(kind);
    const deadline = setTimeout(() => controller.abort('timeout'), 240000);
    const panel = kind === 'studio' ? 'image' : 'listing';
    setError(current => ({ ...current, [panel]: '' }));
    try {
      const response = await callApi(
        kind === 'studio' ? '/api/studio?cutout=true' : '/api/listings',
        image, kind === 'listing' ? details : null, controller.signal, accountId,
      );
      const data = kind === 'studio' ? await response.blob() : await response.json();
      if (controller.signal.aborted) return;
      if (kind === 'studio') {
        const photo = await composeStudio(data, studioDefaults);
        if (controller.signal.aborted) return;
        setStudioCutout(data);
        setStudioSettings(studioDefaults);
        updateStudioPhoto(photo);
      } else {
        const { photo_mismatch: mismatch, ...result } = data;
        if (mismatch === true) setPhotoWarning({ image, details, result });
        else storeListing(result);
      }
      const otherRemaining = response.headers.get('X-Other-Quota-Remaining');
      if (otherRemaining !== null) setQuotaNotice({ kind, otherRemaining: Number(otherRemaining) });
    } catch (failure) {
      if (!controller.signal.aborted || controller.signal.reason === 'timeout') {
        const message = controller.signal.reason === 'timeout' ? 'زمان تولید تمام شد. از اتصال اینترنت مطمئن شو و دوباره تلاش کن.' : failure instanceof TypeError ? 'ارتباط با سرور قطع شد. اینترنت را بررسی کن و دوباره تلاش کن.' : failure.message;
        setError(current => ({ ...current, [panel]: message }));
      }
    } finally {
      clearTimeout(deadline);
      if (request.current === controller) {
        setBusy('');
        request.current = null;
      }
      if (!controller.signal.aborted) void refresh();
    }
  }

  function storeListing(data) {
    setSimilarDraft(false);
    setPhotoWarning(null);
    const { saved, suffix, completedDraft } = prepareHistorySave({
      data, activeId, draftId, history: latestHistory.current, details, studio,
    });
    updateHistory(items => replaceHistoryRecord(items, saved));
    if (completedDraft) pendingDrafts.current.add(completedDraft);
    enqueueHistory(async () => {
      const form = new FormData();
      form.append('record', JSON.stringify(saved));
      const signal = historyController.current.signal;
      await appendPhotoReference(form, 'original', image, signal, true, accountId);
      await appendPhotoReference(form, 'studio', studio, signal, false, accountId);
      await historyApi('PUT', suffix, form, accountId, signal);
      // Reopen the first archive page after regeneration, without changing filters.
      // The archive uses the committed, server-assigned last-edit timestamp.
      if (activeId) setArchiveQuery(current => current.offset ? { ...current, offset: 0 } : current);
      if (completedDraft) {
        await deleteDraft(completedDraft);
        pendingDrafts.current.delete(completedDraft);
      }
    });
    setActiveId(saved.id);
    setPhotoReplaced(false);
    requestAnimationFrame(() => output.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  const outputPhoto = !photoReplaced && !restoringPhotos ? studioUrl || originalUrl : '';

  function field(name, label, placeholder, maxLength) {
    return <label>{label}<input
      value={details[name]} onChange={event => setDetails({ ...details, [name]: event.target.value })}
      placeholder={placeholder} maxLength={maxLength} dir="auto"
    /></label>;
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
        <div className="top-actions studio-actions">
          <Button icon={History} className="outline" aria-expanded={historyOpen} aria-controls="listing-history"
            onClick={() => setHistoryOpen(open => !open)}>تاریخچه</Button>
          <Button icon={FileText} className="outline" aria-expanded={draftOpen} aria-controls="listing-drafts"
            onClick={() => setDraftOpen(open => !open)}>پیش‌نویس‌ها</Button>
          <Button icon={Plus} className="outline" disabled={!draftReady || !!busy || draftOpening} onClick={reset}>آگهی جدید</Button>
          {plan.isAdmin === true && <a className="button outline" href="#/admin">پنل مدیریت</a>}
          <AccountMenu plan={plan} onLogout={onLogout} />
        </div>
      </div>
    </header>
    <main>
      {adjustStudio && studioCutout && <StudioAdjustments cutout={studioCutout} settings={studioSettings}
        onDismiss={() => setAdjustStudio(false)} onApply={(photo, settings) => {
          updateStudioPhoto(photo);
          setStudioSettings(settings);
        }} />}
      {quotaNotice && <QuotaExhaustionDialog notice={quotaNotice}
        subscriptionUrl="#/checkout"
        onDismiss={() => setQuotaNotice(null)} />}
      {plan.username && <div className="welcome-card">
        <p>خوش اومدی، <bdi>{plan.username}</bdi></p>
      </div>}
      <section className="panel quota-bar" aria-label="سهمیهٔ تولید">
        <div className="quota-row">
          <QuotaCounter icon={FileText} label="متن آگهی" quota={listingQuota} paid={plan.paid} />
          <QuotaCounter icon={Camera} label="تصویر استودیویی" quota={studioQuota} paid={plan.paid} />
          <div className="quota-subscription">
            <a className="button outline quota-purchase" href="#/checkout">
              {plan.paid ? 'تمدید اشتراک' : 'خرید اشتراک'}
            </a>
            <small>{plan.amount.toLocaleString('fa-IR')} تومان / ۳۰ روز</small>
          </div>
        </div>
        {!plan.paid && <div className="quota-footer">
          <p>بازهٔ متحرک ۳۰روزه</p>
        </div>}
      </section>

      {plan.guestHistoryCount > 0 && <div className="panel">
        <p>{plan.guestHistoryCount.toLocaleString('fa-IR')} آگهی در تاریخچهٔ مهمان این مرورگر داری.</p>
        <Button className="outline" disabled={importing} onClick={importGuestHistory}>انتقال آگهی‌های مهمان به این حساب</Button>
      </div>}
      {importMessage && <p role="status">{importMessage}</p>}
      {draftError && <p className="error" role="alert">ذخیره یا بازیابی پیش‌نویس در این مرورگر انجام نشد.</p>}
      {(draftSyncPending || draftSyncing || currentDraftSaved) && <div className="draft-photo-sync">
        <p role="status">{draftSyncing ? 'در حال ذخیرهٔ پیش‌نویس در سرور…'
          : draftSyncPending ? (!draftOnline ? 'پیش‌نویس در انتظار اتصال اینترنت است.' : draftSyncError ? 'پیش‌نویس در انتظار همگام‌سازی است. در صورت تداخل، از بخش پیش‌نویس‌ها نسخهٔ جدا باز کن.'
            : 'پیش‌نویس در انتظار همگام‌سازی خودکار با سرور است.')
          : 'پیش‌نویس در سرور ذخیره شد.'}</p>
        {draftSyncPending && <Button className="outline" disabled={!draftOnline || !!busy || draftOpening || savingHistory || draftSyncing}
          onClick={() => syncDrafts(true)}>همگام‌سازی پیش‌نویس</Button>}
      </div>}
      {savingHistory && <p role="status" className="mode">در حال ذخیرهٔ آگهی و تصاویر در تاریخچه…</p>}
      {historyError && <div className="error" role="alert">
        دسترسی به تاریخچه یا ذخیرهٔ تغییرات ناموفق بود.
        <Button className="outline" onClick={() => historyQueue.current.length ? flushHistory() : loadSavedHistory()}>
          تلاش دوباره
        </Button>
      </div>}
      <section id="listing-drafts" className="panel history-panel" aria-labelledby="draft-title" hidden={!draftOpen}>
        <h2 id="draft-title">پیش‌نویس‌ها</h2>
        <p className="mode">پیش‌نویس‌های همگام‌شده روی دستگاه‌های دیگر این حساب هم در دسترس‌اند.</p>
        {draftSyncError && <p className="error" role="status">برخی تغییرات هنوز با سرور همگام نشده‌اند.
          <Button className="outline" disabled={!draftOnline || !!busy || draftOpening || savingHistory || draftSyncing} onClick={() => syncDrafts(true)}>تلاش دوباره</Button>
        </p>}
        <ul className="history-list">
          {drafts.map(draft => <DraftRow key={draft.id} draft={draft}
            current={draft.id === draftId && !activeId}
            disabled={!!busy || savingHistory || draftOpening || pendingDrafts.current.has(draft.id)}
            onOpen={() => openDraft(draft, draft.conflict)}
            onDelete={async () => {
              if (window.confirm('این پیش‌نویس حذف شود؟') && await deleteDraft(draft.id)
                && draft.id === draftId && !activeId) reset();
            }} />)}
        </ul>
        {!drafts.length && <p className="mode">هنوز پیش‌نویسی نداری.</p>}
      </section>
      <section id="listing-history" className="panel history-panel" aria-labelledby="history-title" hidden={!historyOpen}>
        <h2 id="history-title">تاریخچهٔ آگهی‌ها</h2>
        <div className="archive-filters">
          <label>جست‌وجو<input type="search" dir="auto" maxLength={100} value={archiveQuery.q}
            placeholder="عنوان، برند، مدل یا نام کالا"
            onChange={event => changeArchive({ q: event.target.value })} /></label>
          <label>گروه کالا<select value={archiveQuery.group}
            onChange={event => changeArchive({ group: event.target.value, kind: '' })}>
            <option value="">همهٔ گروه‌ها</option>
            {Object.entries(categories).map(([id, group]) => <option key={id} value={id}>{group.label}</option>)}
          </select></label>
          <label>نوع کالا<select value={archiveQuery.kind} disabled={!archiveQuery.group}
            onChange={event => changeArchive({ kind: event.target.value })}>
            <option value="">همهٔ انواع</option>
            {Object.entries(categories[archiveQuery.group]?.types || {}).map(([id, label]) =>
              <option key={id} value={id}>{label}</option>)}
            {archiveQuery.group && <option value="other">نوع دیگر</option>}
          </select></label>
        </div>
        {!archive || historyLoading ? <p className="mode" role="status">در حال خواندن تاریخچه…</p> :
          archive.error ? <p className="error" role="alert">خواندن تاریخچه انجام نشد.
            <Button className="outline" onClick={() => changeArchive({ offset: archiveQuery.offset })}>تلاش دوباره</Button>
          </p> : <>
          {archive.items.length ? <ul className="history-list" tabIndex={0} aria-label="فهرست آگهی‌های ذخیره‌شده">
            {archive.items.map(item => <li key={item.id} aria-current={item.id === activeId ? 'true' : undefined}>
              <button type="button" className="history-label archive-item" disabled={!draftReady || !!busy || savingHistory || draftOpening}
                onClick={() => openListing(item)}>
                <span className="archive-thumb" aria-hidden="true">
                  <FileText size={20} />
                  {(item.hasImage || item.hasStudio) && <img loading="lazy"
                    src={`/api/history/${item.id}/thumbnail`} alt="" onError={event => { event.currentTarget.hidden = true; }} />}
                </span>
                <span>
                  <strong dir="auto">{item.title.trim() || 'آگهی بدون عنوان'}</strong>
                  {item.id === activeId && <span className="history-current">آگهی باز</span>}
                  {item.details?.category && <small className="archive-category" dir="auto">{item.details.category}</small>}
                  {item.updatedAt != null ? <time dateTime={new Date(item.updatedAt).toISOString()}>
                    آخرین ویرایش: {historyEditDate.format(item.updatedAt)}
                  </time> : <time dateTime={new Date(item.createdAt).toISOString()}>{historyDate.format(item.createdAt)}</time>}
                </span>
              </button>
              <div className="archive-actions">
                {item.details?.category && <Button icon={CopyPlus} className="outline"
                  disabled={!draftReady || !!busy || savingHistory || draftOpening}
                  onClick={() => createSimilarListing(item)}>ساخت آگهی مشابه</Button>}
                <Button icon={Trash2} className="outline history-delete" disabled={!!busy}
                  onClick={() => removeListing(item.id)}>حذف</Button>
              </div>
            </li>)}
          </ul> : <p className="mode">{archiveQuery.q || archiveQuery.group ? 'آگهی مطابق جست‌وجو پیدا نشد.' : 'آگهی‌ای در این صفحه نیست.'}</p>}
          {(archiveQuery.offset > 0 || archive.nextOffset !== null) && <div className="archive-pagination">
            <Button className="outline" disabled={!archiveQuery.offset}
              onClick={() => changeArchive({ offset: Math.max(0, archiveQuery.offset - HISTORY_PAGE_SIZE) })}>صفحهٔ قبل</Button>
            <Button className="outline" disabled={archive.nextOffset === null}
              onClick={() => changeArchive({ offset: archive.nextOffset })}>صفحهٔ بعد</Button>
          </div>}
        </>}
      </section>
      <div className="intro">
        <h1>آگهی فروش بساز</h1>
        <p>عکس کالا رو آماده کن، جزئیات رو بنویس و آگهی رو دانلود کن.</p>
      </div>
      {similarDraft && <p ref={similarNotice} tabIndex={-1} role="status" className="similar-listing-notice">
        مشخصات کالا منتقل شد. عکس جدید رو اضافه کن و وضعیت کالا رو انتخاب کن.
      </p>}
      <div className="workspace" inert={!draftReady || draftOpening}>
        <section className="panel photo-panel" aria-label="عکس محصول">
          <PanelTitle icon={Camera} title={<>عکس محصول{requiredMark}</>} note="عکس اصلی و نسخهٔ استودیویی" />
          <input ref={fileInput} type="file" accept=".jpg,.jpeg,.png,.webp" hidden
            onChange={event => {
              selectImage(event.target.files[0]);
              event.target.value = '';
            }}
          />
          {pendingImage ? <>
            <div className="image-upload-status" role="status">
              <div className="image-upload-label">
                <LoaderCircle className="spin" size={20} />
                <strong>در حال بررسی عکس روی دستگاه…</strong>
              </div>
              <small>برای انتخاب عکس نیازی به ارسال به سرور نیست.</small>
            </div>
            <div className="photo-actions">
              <Button className="outline" onClick={cancelImageUpload}>انصراف</Button>
              <Button className="plain" icon={ImagePlus}
                onClick={() => fileInput.current.click()}>انتخاب عکس دیگر</Button>
            </div>
          </> : image ? <>
            <div className={`preview-grid ${studioUrl ? 'comparison' : ''}`}>
              <figure><img src={originalUrl || undefined} alt="عکس اصلی محصول" /><figcaption>عکس اصلی</figcaption></figure>
              {studioUrl && <figure><img src={studioUrl} alt="تصویر استودیویی محصول" /><figcaption>تصویر استودیویی</figcaption></figure>}
            </div>
            <div className="photo-actions">
              <Button icon={Sparkles} className="soft" disabled={studioExhausted || !!busy || savingHistory} waiting={busy === 'studio'}
                onClick={() => generate('studio')}>{studio ? 'ساخت دوباره' : 'ساخت تصویر استودیویی'}</Button>
              {studioCutout && <Button className="outline" disabled={!!busy}
                onClick={() => setAdjustStudio(true)}>تنظیم تصویر</Button>}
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
          <PanelTitle icon={FileText} title="جزئیات کالا" note="اطلاعات دقیق‌تر به نوشتن متن آگهی کمک می‌کنه." />
          <form noValidate onSubmit={event => {
            event.preventDefault();
            setValidateListing(true);
            if (image && !pendingImage && validCategory && details.condition && !pendingListing) generate('listing');
          }}>
            <div className="form-grid">
              <label>
                <span className="required-label">گروه کالا{requiredMark}</span>
                <select required value={legacyCategory ? 'legacy' : details.categoryGroup}
                  aria-invalid={missingCategory && !selectedGroup}
                  aria-describedby={missingCategory ? 'category-required' : undefined}
                  onChange={event => {
                    const categoryGroup = event.target.value;
                    setDetails({ ...details, categoryGroup, categoryType: categoryGroup === 'other' ? 'other' : '', category: '' });
                  }}>
                  <option value="" disabled>انتخاب گروه</option>
                  {legacyCategory && <option value="legacy" disabled>دسته‌بندی قبلی</option>}
                  {Object.entries(categories).map(([id, group]) => <option key={id} value={id}>{group.label}</option>)}
                </select>
              </label>
              <label>
                <span className="required-label">نوع کالا{requiredMark}</span>
                <select required disabled={!selectedGroup || details.categoryGroup === 'other'}
                  value={legacyCategory ? 'legacy' : details.categoryType}
                  aria-invalid={missingCategory && Boolean(selectedGroup) && !details.categoryType}
                  aria-describedby={missingCategory ? 'category-required' : undefined}
                  onChange={event => {
                    const categoryType = event.target.value;
                    setDetails({ ...details, categoryType, category: selectedGroup.types[categoryType] || '' });
                  }}>
                  <option value="" disabled>{selectedGroup ? 'انتخاب نوع کالا' : 'اول گروه کالا رو انتخاب کن'}</option>
                  {legacyCategory && <option value="legacy">{details.category}</option>}
                  {Object.entries(selectedGroup?.types || {}).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                  {selectedGroup && <option value="other">نوع دیگر</option>}
                </select>
              </label>
              {details.categoryType === 'other' && <label className="category-wide">
                <span className="required-label">نام دقیق کالا{requiredMark}</span>
                <input required value={details.category} maxLength={100} dir="auto"
                  aria-invalid={missingCategory} aria-describedby={missingCategory ? 'category-required' : undefined}
                  placeholder="مثلاً دستگاه ضبط صدا"
                  onChange={event => setDetails({ ...details, category: event.target.value })} />
              </label>}
              {missingCategory && <p className="error category-wide" id="category-required" role="alert">
                {details.categoryType === 'other' ? 'نام دقیق کالا رو وارد کن.' : 'گروه و نوع کالا رو انتخاب کن.'}
              </p>}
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
            <button type="submit" className="button primary full" disabled={listingExhausted || !!busy || savingHistory || !!pendingImage || historyLoading || !status.ready || !!pendingListing}>
              {busy === 'listing' ? <LoaderCircle className="spin" size={18} /> : <Sparkles size={18} />}
              {busy === 'listing' ? 'در حال ساخت آگهی' : listing ? 'تولید دوباره و جایگزینی متن' : 'تولید آگهی'}
            </button>
          </form>
        </section>
      </div>

      <section ref={output} className="panel result-panel" aria-label="آگهی آماده">
        <PanelTitle icon={FileText} title="آگهی آماده" note={listing ? 'متن رو بررسی کن و خروجی آگهی رو بردار.' : 'بعد از تولید، متن قابل ویرایش اینجا نمایش داده می‌شود.'} />
        {listing && <div className="listing-output">
          <div className="listing-output-photo">
            {outputPhoto ? <figure>
              <img src={outputPhoto} alt={studioUrl ? 'تصویر استودیویی کالا' : 'عکس اصلی کالا'} />
              <figcaption>{studioUrl ? 'تصویر استودیویی' : 'عکس اصلی'}</figcaption>
            </figure> : <p>{restoringPhotos ? 'در حال بازیابی عکس آگهی…' : 'عکس این خروجی در دسترس نیست.'}</p>}
            {outputPhoto && studio && studioUrl && <Button icon={ArrowDownToLine} className="outline"
              onClick={() => download(studio, 'studio.png')}>دانلود تصویر استودیویی</Button>}
          </div>
          <div className="editor">
            {listing.demo && <p className="mode">این آگهی خروجی نمونه است.</p>}
            <label>عنوان<input value={listing.title} maxLength={270}
              onChange={event => editListing('title', event.target.value)} /></label>
            <label>توضیحات<textarea rows={6} value={listing.description} maxLength={3000}
              onChange={event => editListing('description', event.target.value)} /></label>
            <label>ویژگی‌ها<textarea rows={3} placeholder="هر ویژگی را در یک خط بنویس."
              value={listing.featureText} maxLength={2000}
              onChange={event => editListing('featureText', event.target.value)} /></label>
            {!!listing.missing_information?.length && <aside className="extra" aria-label="اطلاعات نیازمند تأیید">
              <strong>اطلاعات نیازمند تأیید</strong>
              <ul>{listing.missing_information.map(question => <li key={question}>{question}</li>)}</ul>
              <p className="mode">این موارد در متن قابل انتشار قرار نمی‌گیرند.</p>
            </aside>}
          </div>
          <ListingExport key={listing.id} listing={listing} />
        </div>}
      </section>
    </main>
  </>;
}

createRoot(document.getElementById('root')).render(<Auth>{(onLogout, plan, refresh) => <App key={plan.accountId} accountId={plan.accountId} plan={plan} refresh={refresh} onLogout={onLogout} />}</Auth>);
