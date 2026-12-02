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
      migrated = { ...legacy.result, id: crypto.randomUUID(), updatedAt: Date.now() };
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
