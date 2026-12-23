// Upload small, resumable pieces. The server verifies the entire SHA-256 and
// file format before the reference can be used. No network request on selection.
const START_CHUNK = 16 * 1024;
const MIN_CHUNK = 1024;
const MAX_SIZE = 10 * 1024 * 1024;
const originals = new WeakMap();

function abortError() {
  return new DOMException('Aborted', 'AbortError');
}

function checkAbort(signal) {
  if (signal?.aborted) throw abortError();
}

export function networkFailure(response) {
  const status = response.status;
  const message = status === 408 || status === 504
    ? 'زمان ارتباط با سرور تمام شد. اتصال اینترنت را بررسی کن و دوباره تلاش کن.'
    : status === 401 ? 'نشست ورود منقضی شده. دوباره وارد حساب شو.'
    : status === 413 ? 'حجم ارسال بیش از حد مجاز است.'
    : status === 429 ? 'تعداد درخواست‌ها زیاد است. کمی صبر کن.'
    : 'درخواست انجام نشد. دوباره تلاش کن.';
  const error = new Error(message);
  error.retryable = status === 408 || status === 429 || (status >= 500 && status !== 507);
  return error;
}

async function timedFetch(url, options, timeout = 25000) {
  const parent = options.signal;
  checkAbort(parent);
  const local = new AbortController();
  const cancel = () => local.abort();
  parent?.addEventListener('abort', cancel, { once: true });
  const timer = setTimeout(cancel, timeout);
  try {
    const response = await fetch(url, { ...options, signal: local.signal, cache: 'no-store' });
    checkAbort(parent);
    if (!response.ok) {
      const error = networkFailure(response);
      const body = await response.json().catch(() => ({}));
      if (typeof body.detail === 'string') error.message = body.detail;
      throw error;
    }
    return await response.json();
  } catch (failure) {
    checkAbort(parent);
    if (failure instanceof TypeError || local.signal.aborted) {
      const error = new Error('انتقال تصویر کامل نشد. اینترنت را بررسی کن؛ ادامهٔ انتقال محفوظ است.');
      error.retryable = true;
      throw error;
    }
    throw failure;
  } finally {
    clearTimeout(timer);
    parent?.removeEventListener('abort', cancel);
  }
}

async function wait(ms, signal) {
  checkAbort(signal);
  return new Promise((resolve, reject) => {
    const cancel = () => {
      clearTimeout(timer);
      reject(abortError());
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', cancel);
      resolve();
    }, ms);
    signal?.addEventListener('abort', cancel, { once: true });
  });
}

// Preserve the local original; only use an optimized server copy for large
// photos. Transparent pixels remain transparent (WebP, never forced JPEG).
async function optimizeOriginal(blob) {
  if (blob.size <= 100 * 1024 || blob.type === 'image/webp') return blob;
  const bitmap = await createImageBitmap(blob);
  try {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    const ctx = canvas.getContext('2d');
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const optimized = await new Promise(resolve => canvas.toBlob(resolve, 'image/webp', 0.84));
    return optimized?.type === 'image/webp' && optimized.size < blob.size ? optimized : blob;
  } finally {
    bitmap.close();
  }
}

function originalCopy(blob) {
  if (!originals.has(blob)) {
    originals.set(blob, optimizeOriginal(blob).catch(() => blob));
  }
  return originals.get(blob);
}

async function digest(blob) {
  const bytes = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
  return Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, '0')).join('');
}

function progress(value, size) {
  if (!Number.isInteger(value?.offset) || value.offset < 0 || value.offset > size ||
      typeof value.ready !== 'boolean' || (value.ready && value.offset !== size)) {
    throw new Error('پاسخ انتقال تصویر معتبر نیست.');
  }
  return value;
}

export async function uploadImage(blob, signal, { original = false, accountId } = {}) {
  checkAbort(signal);
  const photo = original ? await originalCopy(blob) : blob;
  checkAbort(signal);
  if (!photo.size || photo.size > MAX_SIZE) throw new Error('حجم تصویر معتبر نیست.');
  const ref = await digest(photo);
  const url = '/api/image-transfer/' + ref;
  const headers = { 'X-Studio-Account': String(accountId) };
  const started = Date.now();
  let current;
  for (let attempt = 0; ; attempt++) {
    try {
      current = progress(await timedFetch(url, { signal, headers }), photo.size);
      break;
    } catch (error) {
      if (!error.retryable || attempt >= 2) throw error;
      await wait(500 * (attempt + 1), signal);
    }
  }
  if (current.ready) return ref;
  let chunkSize = START_CHUNK;
  let failures = 0;
  let stagnant = 0;
  while (!current.ready) {
    checkAbort(signal);
    if (Date.now() - started > 180000 || current.offset >= photo.size) {
      throw new Error('انتقال عکس کامل نشد. دوباره تلاش کن تا از همان نقطه ادامه پیدا کند.');
    }
    const offset = current.offset;
    const chunk = photo.slice(offset, Math.min(photo.size, offset + chunkSize));
    try {
      current = progress(await timedFetch(url + '?offset=' + offset + '&total=' + photo.size, {
        method: 'PUT', headers: { ...headers, 'Content-Type': 'application/octet-stream' }, body: chunk, signal,
      }), photo.size);
      failures = 0;
      stagnant = current.offset > offset ? 0 : stagnant + 1;
      if (stagnant > 3) throw new Error('انتقال تصویر پیشرفتی نداشت. دوباره تلاش کن.');
    } catch (error) {
      checkAbort(signal);
      if (!error.retryable || ++failures > 4) throw error;
      chunkSize = Math.max(MIN_CHUNK, chunkSize / 4);
      await wait(Math.min(2000, 400 * failures), signal);
      // The response might have been lost after the server committed a chunk.
      // Reusing the offset is safe: the server returns its actual position.
    }
  }
  return ref;
}

export async function appendPhotoReference(form, field, blob, signal, original = false, accountId) {
  if (blob) form.append(field + '_ref', await uploadImage(blob, signal, { original, accountId }));
}
