"""注入课程页面执行的 JavaScript 片段。

拆分第 1 步只搬入 UCampusBot 用到的两段，第 2 步再把主模块其余页面 JS 常量挪进来。
"""

# 关键细节：录音器开始拉流后的前 ~0.6 秒必丢块并把丢失部分补成静音，
# 所以参考音频前面要垫 LEAD_PAD 秒静音（实测 0.8s 时逐词满分）。
RECORD_MIC_BOOTSTRAP_JS = r"""
(function () {
  if (window.__ucRec) { return; }
  const md = navigator.mediaDevices || (navigator.mediaDevices = {});
  const api = { buf: null, ctx: null, pad: 0.8, calls: 0, dur: 0, srcDur: 0, maxDur: 0 };
  api.ctxOf = function () {
    const ctx = api.ctx || (api.ctx = new AudioContext());
    try { ctx.resume(); } catch (e) {}
    return ctx;
  };
  api.silent = function () {
    return api.ctxOf().createMediaStreamDestination().stream;
  };
  api.stream = function () {
    const ctx = api.ctxOf();
    if (!api.buf) { return ctx.createMediaStreamDestination().stream; }
    const padSec = api.pad || 0;
    const sr = api.buf.sampleRate;

    let srcFrames = api.buf.length;
    if (api.maxDur > 0 && srcFrames > Math.round(api.maxDur * sr)) {
      srcFrames = Math.round(api.maxDur * sr);
    }
    const frames = srcFrames + Math.round(padSec * sr);
    const buf = ctx.createBuffer(api.buf.numberOfChannels, frames, sr);
    const fade = Math.min(Math.round(0.25 * sr), Math.floor(srcFrames / 4));
    for (let c = 0; c < api.buf.numberOfChannels; c++) {
      const src = api.buf.getChannelData(c);
      const dst = buf.getChannelData(c);
      dst.set(src.subarray(0, srcFrames), Math.round(padSec * sr));
      for (let i = 0; i < fade; i++) {
        dst[frames - 1 - i] *= i / fade;
      }
    }
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const dest = ctx.createMediaStreamDestination();
    src.connect(dest);
    src.start();
    api.calls += 1;
    api.dur = buf.duration;
    return dest.stream;
  };
  md.getUserMedia = function () { return Promise.resolve(api.stream()); };
  md.getDisplayMedia = md.getDisplayMedia || function () { return Promise.resolve(api.silent()); };
  window.__ucRec = api;
})();
"""

BACKGROUND_GUARD_JS = r"""
(function () {
  if (typeof window === 'undefined' || window.__ucBgGuard) { return; }
  const guard = { installed: true, rafFallbackActive: false };
  window.__ucBgGuard = guard;

  const docProto = (typeof Document !== 'undefined' && Document.prototype) || null;
  const docTarget = docProto || (typeof document !== 'undefined' ? document : null);
  const defineGetter = function (target, prop, value) {
    if (!target) { return; }
    try {
      Object.defineProperty(target, prop, { configurable: true, get: function () { return value; } });
    } catch (_) {}
  };
  defineGetter(docTarget, 'hidden', false);
  defineGetter(docTarget, 'webkitHidden', false);
  defineGetter(docTarget, 'visibilityState', 'visible');
  defineGetter(docTarget, 'webkitVisibilityState', 'visible');
  if (docTarget) {
    try {
      Object.defineProperty(docTarget, 'hasFocus', {
        configurable: true,
        writable: true,
        value: function hasFocus() { return true; }
      });
    } catch (_) {}
  }

  const stopVisibility = function (e) {
    if (e && typeof e.stopImmediatePropagation === 'function') {
      e.stopImmediatePropagation();
    }
  };
  const stopWindowBlur = function (e) {
    if (e && e.target === window && typeof e.stopImmediatePropagation === 'function') {
      e.stopImmediatePropagation();
    }
  };
  if (typeof window.addEventListener === 'function') {
    window.addEventListener('visibilitychange', stopVisibility, true);
    window.addEventListener('webkitvisibilitychange', stopVisibility, true);
    window.addEventListener('blur', stopWindowBlur, true);
  }
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('visibilitychange', stopVisibility, true);
    document.addEventListener('webkitvisibilitychange', stopVisibility, true);
  }

  const origSetTimeout = typeof window.setTimeout === 'function' ? window.setTimeout.bind(window) : setTimeout;
  const origClearTimeout = typeof window.clearTimeout === 'function' ? window.clearTimeout.bind(window) : clearTimeout;
  const origRaf = typeof window.requestAnimationFrame === 'function' ? window.requestAnimationFrame.bind(window) : null;
  const origCancelRaf = typeof window.cancelAnimationFrame === 'function' ? window.cancelAnimationFrame.bind(window) : null;
  const now = function () {
    return (typeof performance !== 'undefined' && typeof performance.now === 'function')
      ? performance.now()
      : Date.now();
  };

  if (origRaf || typeof origSetTimeout === 'function') {
    const pending = new Map();
    let nextId = 1;
    let probePending = false;
    let lastProbe = 0;
    let probeRafId = null;
    let probeTimerId = null;

    const runEntry = function (id, cb, ts) {
      const entry = pending.get(id);
      if (!entry) { return; }
      pending.delete(id);
      if (entry.rafId !== null && origCancelRaf) {
        try { origCancelRaf(entry.rafId); } catch (_) {}
      }
      if (entry.timerId !== null) {
        try { origClearTimeout(entry.timerId); } catch (_) {}
      }
      if (typeof cb === 'function') {
        cb(typeof ts === 'number' ? ts : now());
      }
    };

    const maybeProbeNative = function () {
      if (!origRaf || probePending) { return; }
      const t = Date.now();
      if (t - lastProbe < 2000) { return; }
      lastProbe = t;
      probePending = true;
      let settled = false;
      probeTimerId = origSetTimeout(function () {
        if (settled) { return; }
        settled = true;
        probePending = false;
        probeTimerId = null;
        if (probeRafId !== null && origCancelRaf) {
          try { origCancelRaf(probeRafId); } catch (_) {}
        }
        probeRafId = null;
      }, 50);
      probeRafId = origRaf(function () {
        if (settled) { return; }
        settled = true;
        if (probeTimerId !== null) {
          try { origClearTimeout(probeTimerId); } catch (_) {}
          probeTimerId = null;
        }
        probePending = false;
        probeRafId = null;
        guard.rafFallbackActive = false;
      });
    };

    window.requestAnimationFrame = function requestAnimationFrame(cb) {
      const id = nextId++;
      const entry = { rafId: null, timerId: null };
      pending.set(id, entry);
      if (guard.rafFallbackActive || !origRaf) {
        if (origRaf) { maybeProbeNative(); }
        entry.timerId = origSetTimeout(function () { runEntry(id, cb, now()); }, 16);
        return id;
      }
      entry.timerId = origSetTimeout(function () {
        guard.rafFallbackActive = true;
        lastProbe = Date.now();
        runEntry(id, cb, now());
      }, 80);
      entry.rafId = origRaf(function (ts) {
        runEntry(id, cb, ts);
      });
      return id;
    };

    window.cancelAnimationFrame = function cancelAnimationFrame(id) {
      const entry = pending.get(id);
      if (!entry) { return; }
      pending.delete(id);
      if (entry.rafId !== null && origCancelRaf) {
        try { origCancelRaf(entry.rafId); } catch (_) {}
      }
      if (entry.timerId !== null) {
        try { origClearTimeout(entry.timerId); } catch (_) {}
      }
    };
  }

  const wrapAudioContext = function (name) {
    const Orig = window[name];
    if (typeof Orig !== 'function' || Orig.__ucBgWrapped) { return; }
    const Wrapped = function () {
      const ctx = new Orig(...arguments);
      try {
        if (ctx && typeof ctx.addEventListener === 'function' && typeof ctx.resume === 'function') {
          let lastResume = 0;
          ctx.addEventListener('statechange', function () {
            if (ctx.state === 'suspended') {
              const t = Date.now();
              if (t - lastResume >= 200) {
                lastResume = t;
                try {
                  const res = ctx.resume();
                  if (res && typeof res.catch === 'function') { res.catch(function () {}); }
                } catch (_) {}
              }
            }
          });
        }
      } catch (_) {}
      return ctx;
    };
    Wrapped.prototype = Orig.prototype;
    try { Object.setPrototypeOf(Wrapped, Orig); } catch (_) {}
    Wrapped.__ucBgWrapped = true;
    window[name] = Wrapped;
  };
  wrapAudioContext('AudioContext');
  wrapAudioContext('webkitAudioContext');
})();
"""
