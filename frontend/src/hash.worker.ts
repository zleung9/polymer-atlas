// SHA-256 per FIPS 180-4. Read 4 MiB chunks so large trajectories never occupy a full ArrayBuffer.
const constants = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);
const rotate = (x: number, n: number) => (x >>> n) | (x << (32 - n));
export async function sha256(file: Blob, report: (bytes: number) => void) {
  const h = new Uint32Array([
    0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
  ]);
  const w = new Uint32Array(64);
  const chunk = 4 * 1024 * 1024;
  for (let start = 0; start < file.size || start === 0; start += chunk) {
    let block = await file.slice(start, start + chunk).arrayBuffer();
    if (start + chunk >= file.size) {
      const padded = new Uint8Array(Math.ceil((block.byteLength + 9) / 64) * 64);
      padded.set(new Uint8Array(block));
      padded[block.byteLength] = 128;
      new DataView(padded.buffer).setBigUint64(padded.length - 8, BigInt(file.size) * 8n);
      block = padded.buffer;
    }
    const view = new DataView(block);
    for (let o = 0; o < block.byteLength; o += 64) {
      for (let i = 0; i < 16; i++) w[i] = view.getUint32(o + 4 * i);
      for (let i = 16; i < 64; i++) {
        const x = w[i - 15],
          y = w[i - 2];
        w[i] =
          w[i - 16] +
          (rotate(x, 7) ^ rotate(x, 18) ^ (x >>> 3)) +
          w[i - 7] +
          (rotate(y, 17) ^ rotate(y, 19) ^ (y >>> 10));
      }
      let a = h[0],
        b = h[1],
        c = h[2],
        d = h[3],
        e = h[4],
        f = h[5],
        g = h[6],
        last = h[7];
      for (let i = 0; i < 64; i++) {
        const v =
          last +
          (rotate(e, 6) ^ rotate(e, 11) ^ rotate(e, 25)) +
          ((e & f) ^ (~e & g)) +
          constants[i] +
          w[i];
        const u = (rotate(a, 2) ^ rotate(a, 13) ^ rotate(a, 22)) + ((a & b) ^ (b & c) ^ (a & c));
        last = g;
        g = f;
        f = e;
        e = (d + v) | 0;
        d = c;
        c = b;
        b = a;
        a = (v + u) | 0;
      }
      h[0] += a;
      h[1] += b;
      h[2] += c;
      h[3] += d;
      h[4] += e;
      h[5] += f;
      h[6] += g;
      h[7] += last;
    }
    report(Math.min(start + chunk, file.size));
  }
  return Array.from(h, (n) => n.toString(16).padStart(8, '0')).join('');
}
self.onmessage = async (e: MessageEvent<File>) => {
  try {
    const digest = await sha256(e.data, (progress) => self.postMessage({ progress }));
    self.postMessage({ digest });
  } catch {
    self.postMessage({ error: true });
  }
};
