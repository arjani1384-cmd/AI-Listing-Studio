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

export async function readDraft(accountId) {
  const db = await openDraftDatabase();
  return new Promise((resolve, reject) => {
    const request = db.transaction('draft').objectStore('draft').get(accountId === 1 ? 'current' : accountId);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

export async function saveDraft(accountId, draft) {
  const db = await openDraftDatabase();
  return new Promise((resolve, reject) => {
    const transaction = db.transaction('draft', 'readwrite');
    const store = transaction.objectStore('draft');
    if (draft) store.put(draft, accountId === 1 ? 'current' : accountId);
    else store.delete(accountId === 1 ? 'current' : accountId);
    transaction.oncomplete = resolve;
    transaction.onabort = () => reject(transaction.error);
  });
}
