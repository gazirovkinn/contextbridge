// QR code encoder (ISO/IEC 18004 model 2), byte mode, error correction level M,
// versions 1..20 (up to 666 bytes). Written for this project; the structure of the
// steps follows Project Nayuki's "QR Code generator library" (MIT), see rooms/NOTICE.md.
// Classic script that is also valid as an ES module body: it only touches globalThis.CBR.
(function (root) {
  "use strict";
  const CBR = (root.CBR = root.CBR || {});

  // Level M block structure per version: [ecCodewordsPerBlock, g1Blocks, g1DataCw, g2Blocks, g2DataCw]
  const BLOCKS_M = [
    null,
    [10, 1, 16, 0, 0], [16, 1, 28, 0, 0], [26, 1, 44, 0, 0], [18, 2, 32, 0, 0], [24, 2, 43, 0, 0],
    [16, 4, 27, 0, 0], [18, 4, 31, 0, 0], [22, 2, 38, 2, 39], [22, 3, 36, 2, 37], [26, 4, 43, 1, 44],
    [30, 1, 50, 4, 51], [22, 6, 36, 2, 37], [22, 8, 37, 1, 38], [24, 4, 40, 5, 41], [24, 5, 41, 5, 42],
    [28, 7, 45, 3, 46], [28, 10, 46, 1, 47], [26, 9, 43, 4, 44], [26, 3, 44, 11, 45], [26, 3, 41, 13, 42],
  ];
  const MAX_VERSION = 20;
  const ECC_FORMAT_BITS_M = 0; // L=1, M=0, Q=3, H=2

  function utf8(text) {
    return Array.from(new TextEncoder().encode(String(text)));
  }

  function numRawDataModules(ver) {
    let result = (16 * ver + 128) * ver + 64;
    if (ver >= 2) {
      const numAlign = Math.floor(ver / 7) + 2;
      result -= (25 * numAlign - 10) * numAlign - 55;
      if (ver >= 7) result -= 36;
    }
    return result;
  }

  function dataCodewords(ver) {
    const b = BLOCKS_M[ver];
    return b[1] * b[2] + b[3] * b[4];
  }

  function totalCodewords(ver) {
    const b = BLOCKS_M[ver];
    return b[1] * (b[2] + b[0]) + b[3] * (b[4] + b[0]);
  }

  function alignmentPositions(ver) {
    if (ver === 1) return [];
    const size = ver * 4 + 17;
    const numAlign = Math.floor(ver / 7) + 2;
    const step = Math.ceil((ver * 4 + 4) / (numAlign * 2 - 2)) * 2;
    const result = [6];
    for (let pos = size - 7; result.length < numAlign; pos -= step) result.splice(1, 0, pos);
    return result;
  }

  // GF(256) with polynomial 0x11D
  function gfMul(x, y) {
    let z = 0;
    for (let i = 7; i >= 0; i--) {
      z = (z << 1) ^ ((z >>> 7) * 0x11d);
      z ^= ((y >>> i) & 1) * x;
    }
    return z & 0xff;
  }

  function rsDivisor(degree) {
    const result = new Array(degree).fill(0);
    result[degree - 1] = 1;
    let root = 1;
    for (let i = 0; i < degree; i++) {
      for (let j = 0; j < degree; j++) {
        result[j] = gfMul(result[j], root);
        if (j + 1 < degree) result[j] ^= result[j + 1];
      }
      root = gfMul(root, 0x02);
    }
    return result;
  }

  function rsRemainder(data, divisor) {
    const result = new Array(divisor.length).fill(0);
    for (const b of data) {
      const factor = b ^ result.shift();
      result.push(0);
      for (let i = 0; i < result.length; i++) result[i] ^= gfMul(divisor[i], factor);
    }
    return result;
  }

  function chooseVersion(byteLen) {
    for (let v = 1; v <= MAX_VERSION; v++) {
      const ccBits = v <= 9 ? 8 : 16;
      if (4 + ccBits + 8 * byteLen <= dataCodewords(v) * 8) return v;
    }
    return 0;
  }

  function buildCodewords(bytes, ver) {
    const bits = [];
    const push = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
    };
    push(0x4, 4); // byte mode
    push(bytes.length, ver <= 9 ? 8 : 16);
    for (const b of bytes) push(b, 8);
    const capacity = dataCodewords(ver) * 8;
    push(0, Math.min(4, capacity - bits.length));
    push(0, (8 - (bits.length % 8)) % 8);
    const data = [];
    for (let i = 0; i < bits.length; i += 8) {
      let v = 0;
      for (let j = 0; j < 8; j++) v = (v << 1) | bits[i + j];
      data.push(v);
    }
    for (let pad = 0xec; data.length < dataCodewords(ver); pad ^= 0xec ^ 0x11) data.push(pad);
    return interleave(data, ver);
  }

  function interleave(data, ver) {
    const [ecLen, g1, g1Len, g2, g2Len] = BLOCKS_M[ver];
    const divisor = rsDivisor(ecLen);
    const blocks = [];
    let k = 0;
    for (let i = 0; i < g1 + g2; i++) {
      const len = i < g1 ? g1Len : g2Len;
      const dat = data.slice(k, k + len);
      k += len;
      blocks.push({ dat, ec: rsRemainder(dat, divisor) });
    }
    const out = [];
    const maxLen = Math.max(g1Len, g2Len);
    for (let i = 0; i < maxLen; i++) for (const b of blocks) if (i < b.dat.length) out.push(b.dat[i]);
    for (let i = 0; i < ecLen; i++) for (const b of blocks) out.push(b.ec[i]);
    return out;
  }

  function formatBits(mask) {
    const data = (ECC_FORMAT_BITS_M << 3) | mask;
    let rem = data;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    return ((data << 10) | rem) ^ 0x5412;
  }

  function versionBits(ver) {
    let rem = ver;
    for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
    return (ver << 12) | rem;
  }

  const bit = (x, i) => ((x >>> i) & 1) !== 0;

  function maskAt(mask, x, y) {
    switch (mask) {
      case 0: return (x + y) % 2 === 0;
      case 1: return y % 2 === 0;
      case 2: return x % 3 === 0;
      case 3: return (x + y) % 3 === 0;
      case 4: return (Math.floor(x / 3) + Math.floor(y / 2)) % 2 === 0;
      case 5: return ((x * y) % 2) + ((x * y) % 3) === 0;
      case 6: return (((x * y) % 2) + ((x * y) % 3)) % 2 === 0;
      default: return (((x + y) % 2) + ((x * y) % 3)) % 2 === 0;
    }
  }

  function makeGrid(ver) {
    const size = ver * 4 + 17;
    const mods = [];
    const fn = [];
    for (let y = 0; y < size; y++) {
      mods.push(new Array(size).fill(false));
      fn.push(new Array(size).fill(false));
    }
    const set = (x, y, dark) => {
      mods[y][x] = dark;
      fn[y][x] = true;
    };
    for (let i = 0; i < size; i++) {
      set(6, i, i % 2 === 0);
      set(i, 6, i % 2 === 0);
    }
    const finder = (cx, cy) => {
      for (let dy = -4; dy <= 4; dy++) {
        for (let dx = -4; dx <= 4; dx++) {
          const x = cx + dx, y = cy + dy;
          if (x < 0 || y < 0 || x >= size || y >= size) continue;
          const d = Math.max(Math.abs(dx), Math.abs(dy));
          set(x, y, d !== 2 && d !== 4);
        }
      }
    };
    finder(3, 3);
    finder(size - 4, 3);
    finder(3, size - 4);
    const pos = alignmentPositions(ver);
    const n = pos.length;
    for (let i = 0; i < n; i++) {
      for (let j = 0; j < n; j++) {
        if ((i === 0 && j === 0) || (i === 0 && j === n - 1) || (i === n - 1 && j === 0)) continue;
        for (let dy = -2; dy <= 2; dy++) {
          for (let dx = -2; dx <= 2; dx++) set(pos[i] + dx, pos[j] + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
        }
      }
    }
    drawFormat(mods, fn, size, 0); // reserve
    if (ver >= 7) {
      const vb = versionBits(ver);
      for (let i = 0; i < 18; i++) {
        const a = size - 11 + (i % 3), b = Math.floor(i / 3);
        set(a, b, bit(vb, i));
        set(b, a, bit(vb, i));
      }
    }
    return { size, mods, fn };
  }

  function drawFormat(mods, fn, size, mask) {
    const bits = formatBits(mask);
    const set = (x, y, dark) => {
      mods[y][x] = dark;
      fn[y][x] = true;
    };
    for (let i = 0; i <= 5; i++) set(8, i, bit(bits, i));
    set(8, 7, bit(bits, 6));
    set(8, 8, bit(bits, 7));
    set(7, 8, bit(bits, 8));
    for (let i = 9; i < 15; i++) set(14 - i, 8, bit(bits, i));
    for (let i = 0; i < 8; i++) set(size - 1 - i, 8, bit(bits, i));
    for (let i = 8; i < 15; i++) set(8, size - 15 + i, bit(bits, i));
    set(8, size - 8, true); // dark module
  }

  function placeData(mods, fn, size, codewords) {
    let i = 0;
    const total = codewords.length * 8;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let vert = 0; vert < size; vert++) {
        for (let j = 0; j < 2; j++) {
          const x = right - j;
          const upward = ((right + 1) & 2) === 0;
          const y = upward ? size - 1 - vert : vert;
          if (!fn[y][x] && i < total) {
            mods[y][x] = bit(codewords[i >>> 3], 7 - (i & 7));
            i++;
          }
        }
      }
    }
  }

  function applyMask(mods, fn, size, mask) {
    for (let y = 0; y < size; y++) {
      for (let x = 0; x < size; x++) if (!fn[y][x] && maskAt(mask, x, y)) mods[y][x] = !mods[y][x];
    }
  }

  // Penalty after the standard's four rules (simplified finder rule; it only steers mask choice).
  function penalty(m, size) {
    let score = 0;
    const lineScore = (get) => {
      let s = 0;
      for (let a = 0; a < size; a++) {
        let run = 1;
        for (let b = 1; b < size; b++) {
          if (get(a, b) === get(a, b - 1)) {
            run++;
            if (run === 5) s += 3;
            else if (run > 5) s += 1;
          } else run = 1;
        }
        for (let b = 0; b + 10 < size + 1; b++) {
          const p = [];
          for (let k = 0; k < 11 && b + k < size; k++) p.push(get(a, b + k) ? 1 : 0);
          if (p.length < 11) continue;
          const str = p.join("");
          if (str === "10111010000" || str === "00001011101") s += 40;
        }
      }
      return s;
    };
    score += lineScore((a, b) => m[a][b]);
    score += lineScore((a, b) => m[b][a]);
    for (let y = 0; y + 1 < size; y++) {
      for (let x = 0; x + 1 < size; x++) {
        const c = m[y][x];
        if (c === m[y][x + 1] && c === m[y + 1][x] && c === m[y + 1][x + 1]) score += 3;
      }
    }
    let dark = 0;
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (m[y][x]) dark++;
    const total = size * size;
    const k = Math.ceil(Math.abs(dark * 20 - total * 10) / total) - 1;
    score += Math.max(0, k) * 10;
    return score;
  }

  /** Returns { size, version, mask, modules: boolean[][] } (modules[y][x], true = dark). Throws if too long. */
  function encode(text, forcedMask) {
    const bytes = utf8(text);
    const ver = chooseVersion(bytes.length);
    if (!ver) throw new Error("qr_too_long");
    const cw = buildCodewords(bytes, ver);
    let best = null;
    const masks = typeof forcedMask === "number" ? [forcedMask] : [0, 1, 2, 3, 4, 5, 6, 7];
    for (const mask of masks) {
      const g = makeGrid(ver);
      placeData(g.mods, g.fn, g.size, cw);
      applyMask(g.mods, g.fn, g.size, mask);
      drawFormat(g.mods, g.fn, g.size, mask);
      const p = penalty(g.mods, g.size);
      if (!best || p < best.p) best = { p, mask, g };
    }
    return { size: best.g.size, version: ver, mask: best.mask, modules: best.g.mods };
  }

  CBR.qr = {
    encode,
    // exposed for tests
    _internal: { rsDivisor, rsRemainder, formatBits, versionBits, alignmentPositions, numRawDataModules, totalCodewords, dataCodewords, chooseVersion, MAX_VERSION },
  };
})(globalThis);
