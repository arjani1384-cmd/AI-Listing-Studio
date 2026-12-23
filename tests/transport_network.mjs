// Integration test: Node's Fetch and Web Crypto with a real local HTTP API.
// Inject a received 408, then lose the response of an actually committed chunk.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { uploadImage } from '../web/src/image-transfer.mjs';

const base = process.argv[2];
const realFetch = globalThis.fetch;
const registration = await realFetch(base + '/api/auth/register', {
  method:'POST', headers:{'Content-Type':'application/json'},
  body: JSON.stringify({username:'network-test',password:'test-only-password'}),
});
assert.equal(registration.status, 204);
const cookie = registration.headers.get('set-cookie').split(';')[0];
let uploads = 0;
const chunkSizes = [];
globalThis.fetch = async (url, init = {}) => {
  const request = { ...init, headers: {...init.headers, Cookie:cookie} };
  if (init.method === 'PUT' && url.startsWith('/api/image-transfer/')) {
    uploads++;
    chunkSizes.push(init.body.size);
    if (uploads === 1) return new Response('', {status:408});
    if (uploads === 2) {
      const result = await realFetch(base + url, request);
      assert.equal(result.status, 200);
      // The server received and stored the bytes but the client loses its reply.
      throw new TypeError('simulated dropped response');
    }
  }
  return realFetch(base + url, request);
};
const sample = await readFile(new URL('../web/public/sample-headphones.jpg', import.meta.url));
// Distinct valid image digest; not eligible for the public sample shortcut.
const image = new Blob([sample,new Uint8Array(1000)], {type:'image/jpeg'});
const ref = await uploadImage(image, undefined, {original:true,accountId:1});
assert.ok(uploads > 3);
assert.equal(chunkSizes[0],16384);
assert.ok(chunkSizes[1]<=4096 && chunkSizes[2]<=1024);
const count = uploads;
assert.equal(await uploadImage(image, undefined, {original:true,accountId:1}),ref);
assert.equal(uploads,count,'already uploaded image must not be sent again');
const form = new FormData();
form.append('image_ref',ref);
form.append('details',JSON.stringify({category:'هدفون',condition:'used'}));
const result = await fetch('/api/listings',{method:'POST',body:form});
assert.equal(result.status,200);
assert.equal((await result.json()).demo,true);
const controller = new AbortController();
controller.abort();
await assert.rejects(uploadImage(image,controller.signal,{accountId:1}),{name:'AbortError'});
console.log('NETWORK: 408 RECOVERY, LOST RESPONSE, SMALLER CHUNKS, REF REUSE, CANCEL: PASS');
console.log(JSON.stringify({chunks:uploads,firstChunk:chunkSizes[0],smallChunk:chunkSizes[2]}));
