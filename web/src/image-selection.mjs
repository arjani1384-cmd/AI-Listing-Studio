// The server still validates every image it receives. This check is only for
// immediate feedback, without a network request or modification of the original.
const MAX_BYTES = 10 * 1024 * 1024;
const MAX_PIXELS = 25_000_000;
const INVALID = 'یک تصویر JPEG، PNG یا WebP سالم تا ۱۰ مگابایت انتخاب کن.';

function supportedSignature(bytes) {
  const match = (offset, signature) => signature.every((value, i) => bytes[offset + i] === value);
  return match(0, [0xff, 0xd8, 0xff]) ||
    match(0, [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]) ||
    (match(0, [0x52, 0x49, 0x46, 0x46]) && match(8, [0x57, 0x45, 0x42, 0x50]));
}

export async function validateLocalImage(file) {
  if (!file || !/\.(jpe?g|png|webp)$/i.test(file.name) || !file.size || file.size > MAX_BYTES) {
    throw new Error(INVALID);
  }
  const bytes = new Uint8Array(await file.slice(0, 12).arrayBuffer());
  if (!supportedSignature(bytes)) throw new Error(INVALID);

  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
  } catch {
    throw new Error('فایل تصویر سالم یا قابل خواندن نیست.');
  }
  try {
    if (!bitmap.width || !bitmap.height || bitmap.width * bitmap.height > MAX_PIXELS) {
      throw new Error('ابعاد تصویر بیش از حد مجاز است.');
    }
  } finally {
    bitmap.close();
  }
}
