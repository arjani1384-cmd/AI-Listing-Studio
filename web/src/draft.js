import { appendPhotoReference } from './image-transfer.mjs';

// IndexedDB preserves File and Blob objects across page reloads.
let database;

function openDraftDatabase() {
  if (!database) {
    database = new Promise((resolve, reject) => {
      const request = indexedDB.open('ai-listing-studio-draft', 1);
      request.onupgradeneeded = () => request.result.createObjectStore('draft');
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    }).catch(error => {
      database = undefined;
      throw error;
    });
  }
  return database;
}

const prefix = accountId => `drafts:${accountId}:`;

export async function readDrafts(accountId) {
  const db = await openDraftDatabase();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction('draft', 'readwrite');
    const store = transaction.objectStore('draft');
    const base = prefix(accountId);
    const legacyKey = accountId === 1 ? 'current' : accountId;
    const records = store.getAll(IDBKeyRange.bound(base, base + '\uffff'));
    const legacy = store.get(legacyKey);
    let migrated;
    legacy.onsuccess = () => {
      if (!legacy.result) return;
      migrated = { ...legacy.result, local: true, dirty: true, id: crypto.randomUUID(), updatedAt: Date.now() };
      store.put(migrated, base + migrated.id);
      store.delete(legacyKey);
    };
    transaction.oncomplete = () => resolve(migrated ? [...records.result, migrated] : records.result);
    transaction.onabort = () => reject(transaction.error);
  });
}

export async function saveDraft(accountId, id, draft) {
  const db = await openDraftDatabase();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction('draft', 'readwrite');
    const store = transaction.objectStore('draft');
    const key = prefix(accountId) + id;
    if (draft) store.put(draft, key);
    else store.delete(key);
    transaction.oncomplete = resolve;
    transaction.onabort = () => reject(transaction.error);
  });
}

export async function listServerDrafts(signal) {
  const response = await fetch('/api/drafts', { cache: 'no-store', signal });
  if (!response.ok) throw new Error('Draft list unavailable');
  return response.json();
}

export async function readServerDraft(record) {
  if (record.local) return record;
  async function photo(kind, exists) {
    if (!exists) return null;
    const response = await fetch(`/api/drafts/${record.id}/photos/${kind}?version=${record.version}`, { cache: 'no-store' });
    if (!response.ok) throw new Error('Draft photo unavailable');
    return response.blob();
  }
  const [original, studio, studioCutout] = await Promise.all([
    photo('original', record.hasImage), photo('studio', record.hasStudio), photo('cutout', record.hasCutout),
  ]);
  const extension = { 'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp' }[original?.type] || 'png';
  return { ...record, local: true, image: original ? new File([original], `product.${extension}`, { type: original.type }) : null,
    studio, studioCutout };
}

export async function syncServerDraft(accountId, record, version, signal) {
  const base = `/api/drafts/${record.id}`;
  const headers = { 'X-Draft-Account': String(accountId), 'X-Studio-Account': String(accountId) };
  if (record.deleted) {
    const response = await fetch(version ? base + '?version=' + encodeURIComponent(version) : base,
      { method: 'DELETE', headers, signal });
    if (response.status === 409) {
      const error = new Error('Draft conflict');
      error.conflict = true;
      throw error;
    }
    if (!response.ok) throw draftFailure(response, 'Draft deletion failed');
    return null;
  }
  const form = new FormData();
  form.append('record', JSON.stringify({
    details: record.details, studioSettings: record.studioSettings, updatedAt: record.updatedAt, version, writeVersion: record.writeVersion,
  }));
  await appendPhotoReference(form, 'original', record.image, signal, true, accountId);
  await appendPhotoReference(form, 'studio', record.studio, signal, false, accountId);
  await appendPhotoReference(form, 'cutout', record.studioCutout, signal, false, accountId);
  const response = await fetch(base, { method: 'PUT', headers, body: form, signal });
  if (response.status === 409) {
    const error = new Error('Draft conflict');
    error.conflict = true;
    throw error;
  }
  if (!response.ok) throw draftFailure(response, 'Draft save failed');
  return (await response.json()).version;
}

function draftFailure(response, message) {
  const error = new Error(message);
  error.retryable = response.status === 408 || response.status === 429 || response.status >= 500;
  return error;
}
