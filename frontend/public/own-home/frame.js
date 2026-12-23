/* Loore's own program inside the frame of a person's Home page
   (OWN_HOME_V1, A.234, docs/OWN-HOME.md). src/ownHome/frameDoc.js puts this
   text into the frame as it stands: it is not bundled and not translated,
   so that nothing of the app is in the frame.

   The person's page was written by a model from their wish. Its script
   never gets this document. It runs in a worker (bootstrap below) and can
   only send messages: "draw this HTML", "read the intentions", "open the
   recording". Everything that comes from the worker is checked here, and
   every request for Loore is checked once more by Loore's page
   (src/ownHome/bridge.js), which alone can reach the server.

   Why a worker and not a script in this sandboxed frame: a frame has two
   ways out that no Content-Security-Policy closes (WebRTC, and looking up
   a host name with <link rel="dns-prefetch">), and a script that never
   ends would stop Loore's own page with it. A worker has no document, no
   WebRTC, no links and no navigation, and can be stopped. */
(function () {
  'use strict';

  // ── Heuristics (named in docs/OWN-HOME.md) ────────────────────────────
  var MAX_HTML = 200000;          // characters of one drawing
  var MAX_ELEMENTS = 3000;        // elements of one drawing
  var MAX_MESSAGES = 200;         // messages of the page in one second
  var MAX_WAITING = 50;           // requests not answered yet
  var MAX_DRAW_MS = 500;          // drawing in one second, three in a row
  var SILENT_TICKS = 4;           // seconds without an answer: it hangs
  var EMPTY_TICKS = 5;            // seconds with nothing to see: it is empty
  var PRESS_MS = 5000;            // how long a press allows one deed

  var READS = ['intentions', 'entries', 'entry', 'todo'];
  var DEEDS = ['record', 'write', 'open', 'play', 'go'];
  var MEMORY = ['recall', 'remember'];

  var root = document.getElementById('page');
  var port = null, worker = null, stopped = false;

  // ── In the worker ─────────────────────────────────────────────────────

  function bootstrap() {
    var G = self;
    var post = G.postMessage.bind(G);
    var load = G.importScripts.bind(G);
    // The policy stops each of these already (connect-src and the rest are
    // 'none'); without them a page can't even try.
    ['fetch', 'fetchLater', 'XMLHttpRequest', 'WebSocket', 'WebSocketStream',
      'WebTransport', 'EventSource', 'Worker', 'SharedWorker', 'importScripts',
      'BroadcastChannel', 'indexedDB', 'caches', 'Notification', 'close',
      'RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel',
      'TCPSocket', 'UDPSocket', 'webkitRequestFileSystem',
      'webkitRequestFileSystemSync', 'webkitResolveLocalFileSystemURL',
      'webkitResolveLocalFileSystemSyncURL', 'FontFace',
    ].forEach(function (name) {
      for (var o = G; o; o = Object.getPrototypeOf(o)) {
        try { delete o[name]; } catch (e) { /* stays, and is hidden below */ }
      }
      Object.defineProperty(G, name, {
        value: undefined, writable: true, configurable: true });
    });
    // No scripts put together at run time, and none given an address of
    // their own (a source map's address is asked for by open browser tools).
    delete URL.createObjectURL;

    var waiting = {}, last = 0, handlers = {}, shift = 0, theme = 'dark';
    // What Loore could not do just now (no connection, a recording that
    // can't be loaded). Loore tells the person that itself; it is no
    // mistake of the page's, also when the page didn't wait for the answer.
    var loores = new WeakSet();
    var codeUrl = '';

    function lineOf(error) {
      var stack = String((error && error.stack) || '');
      var at = codeUrl ? stack.indexOf(codeUrl + ':') : -1;
      return at < 0 ? 0
        : parseInt(stack.slice(at + codeUrl.length + 1), 10) || 0;
    }
    function ask(name, args) {
      return new Promise(function (yes, no) {
        var id = ++last;
        waiting[id] = [yes, no];
        post({ t: 'ask', id: id, name: name, args: args });
      });
    }
    function dated(entry) {
      if (entry) entry.date = new Date(entry.date);
      return entry;
    }

    var loore = {
      show: function (html) { post({ t: 'show', html: String(html) }); },
      on: function (name, fn) { handlers['$' + name] = fn; },
      esc: function (text) {
        return String(text === undefined || text === null ? '' : text)
          .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
          .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
      },
      intentions: function () { return ask('intentions'); },
      entries: function (o) {
        return ask('entries', { count: (o && o.count) || 10 })
          .then(function (list) { return list.map(dated); });
      },
      entry: function (id) { return ask('entry', { id: id }).then(dated); },
      todo: function () { return ask('todo'); },
      record: function (o) {
        return ask('record', { question: (o && o.question) || '' });
      },
      write: function (o) {
        return ask('write', { question: (o && o.question) || '' });
      },
      open: function (id) { return ask('open', { id: id }); },
      play: function (id) { return ask('play', { id: id }); },
      go: function (place) { return ask('go', { place: place }); },
      recall: function () { return ask('recall'); },
      remember: function (value) {
        return ask('remember', { value: JSON.stringify(value) });
      },
      now: function () { return new Date(Date.now() + shift); },
    };
    Object.defineProperty(loore, 'theme', { get: function () { return theme; } });
    G.loore = Object.freeze(loore);

    G.addEventListener('unhandledrejection', function (e) {
      e.preventDefault();
      if (loores.has(e.reason)) return;
      post({ t: 'broke', line: lineOf(e.reason) });
    });
    G.addEventListener('message', function (e) {
      var d = e.data;
      if (d.t === 'ping') {
        post({ t: 'pong' });
      } else if (d.t === 'answer') {
        var who = waiting[d.id];
        delete waiting[d.id];
        if (!who) return;
        if (d.ok) { who[0](d.value); return; }
        var why = new Error(d.why);
        if (d.told) loores.add(why);
        who[1](why);
      } else if (d.t === 'do') {
        var fn = handlers['$' + d.name];
        if (typeof fn !== 'function') return;
        var slip = function (error) {
          if (!loores.has(error)) post({ t: 'slip', line: lineOf(error) });
        };
        try {
          Promise.resolve(fn(d.event)).catch(slip);
        } catch (error) { slip(error); }
      } else if (d.t === 'theme') {
        theme = d.theme;
      } else if (d.t === 'start') {
        codeUrl = d.code;
        shift = d.shift;
        theme = d.theme;
        load(d.code);
      }
    });
  }

  // ── Loore's page and the worker ───────────────────────────────────────

  function tell(message) { if (port) port.postMessage(message); }

  function stop(kind, line) {
    if (stopped) return;
    stopped = true;
    if (worker) worker.terminate();
    root.textContent = '';
    tell({ t: 'stopped', kind: kind, line: line || 0 });
  }

  function blob(text) {
    return URL.createObjectURL(new Blob([text], { type: 'text/javascript' }));
  }

  // import(...) is a word of the language and can't be taken out of the
  // worker as the names above can. The policy stops it. So that this is not
  // the only thing that does, a page that uses it is not run (the server
  // refuses it as well, own_home.parse_page).
  var IMPORT = /\bimport\s*(?:\/\*[^]*?\*\/\s*|\/\/[^\n]*\n\s*)*(?:\(|\.\s*meta)/;

  function start(d) {
    if (IMPORT.test(d.js)) { stop('left'); return; }
    look(d);
    pageStyle(d.css);
    worker = new Worker(blob('(' + bootstrap + ')()'));
    worker.onmessage = function (e) { if (!stopped) heard(e.data); };
    worker.onerror = function (e) {
      e.preventDefault();
      stop('error', e.lineno);
    };
    worker.postMessage({
      t: 'start', code: blob(d.js), shift: d.now - Date.now(), theme: d.theme });
    setInterval(tick, 1000);
  }

  // What a page asks of Loore's page while it waits for the answer.
  var asked = 0, messages = 0, since = 0, lastPress = -PRESS_MS;

  function refuse(id, why) {
    worker.postMessage({ t: 'answer', id: id, ok: false, why: why });
  }

  function heard(d) {
    // By the clock, not by the ticks below: a browser gives a tab behind
    // another one a tick a minute, and the page goes on.
    if (performance.now() - since > 1000) { since = performance.now(); messages = 0; }
    if (++messages > MAX_MESSAGES) { stop('busy'); return; }
    if (!d || typeof d !== 'object') return;
    if (d.t === 'pong') {
      silent = 0;
      waitingForPong = false;
    } else if (d.t === 'show') {
      show(d.html);
    } else if (d.t === 'broke') {
      stop('error', whole(d.line));
    } else if (d.t === 'slip') {
      tell({ t: 'slip', line: whole(d.line) });
    } else if (d.t === 'ask') {
      askLoore(d);
    }
  }

  function whole(n) {
    return typeof n === 'number' && n > 0 && n < 1e6 ? Math.floor(n) : 0;
  }

  function askLoore(d) {
    var id = whole(d.id), name = d.name, args = d.args || {};
    if (!id) return;
    if (asked >= MAX_WAITING) { refuse(id, 'Too many requests at once.'); return; }
    if (DEEDS.indexOf(name) >= 0) {
      // One deed for one press of the person's.
      if (performance.now() - lastPress > PRESS_MS) {
        refuse(id, 'Only in answer to a press.');
        return;
      }
      lastPress = -PRESS_MS;
    } else if (READS.indexOf(name) < 0 && MEMORY.indexOf(name) < 0) {
      refuse(id, 'Loore does not know this.');
      return;
    }
    // Only these five, each of its own kind, whatever else the worker sent.
    var sent = {};
    if (typeof args.count === 'number') sent.count = args.count;
    if (typeof args.id === 'number' || typeof args.id === 'string') {
      sent.id = Number(args.id);
    }
    ['question', 'place', 'value'].forEach(function (key) {
      if (typeof args[key] === 'string') sent[key] = args[key].slice(0, 40000);
    });
    asked += 1;
    tell({ t: 'ask', id: id, name: name, args: sent,
      typed: name === 'remember' ? typed : undefined });
  }

  // ── Is it still there ─────────────────────────────────────────────────

  var silent = 0, waitingForPong = false, empty = 0, drawMs = 0, slow = 0;
  var seen = false;

  function somethingToSee() {
    if (!root.firstChild || root.scrollHeight < 4) return false;
    return !!(root.innerText.trim()
      || root.querySelector('svg, input, textarea, select'));
  }

  // The browser tab is in front, and the frame has a size: on a narrow
  // screen Loore hides it while the other of two pages is shown.
  function onScreen() { return !document.hidden && window.innerWidth > 0; }

  function tick() {
    if (stopped) return;
    // A page nobody sees gets no turns from the browser and no height:
    // seconds are counted only while it is on the screen.
    if (!onScreen()) {
      silent = empty = drawMs = slow = 0;
      waitingForPong = false;
      return;
    }
    if (waitingForPong) {
      silent += 1;
      if (silent >= SILENT_TICKS) { stop('hang'); return; }
    }
    waitingForPong = true;
    worker.postMessage({ t: 'ping' });
    slow = drawMs > MAX_DRAW_MS ? slow + 1 : 0;
    drawMs = 0;
    if (slow >= 3) { stop('busy'); return; }
    if (somethingToSee()) {
      empty = 0;
      if (!seen) { seen = true; tell({ t: 'seen' }); }
    } else if (!asked) {
      empty += 1;
      if (empty >= EMPTY_TICKS) stop('empty');
    }
  }

  // ── Drawing ───────────────────────────────────────────────────────────

  var HTML_TAGS = words('main section header footer article nav div p span h1 '
    + 'h2 h3 h4 ul ol li dl dt dd blockquote pre code em strong b i u s small '
    + 'sub sup mark br hr time button input textarea select option optgroup '
    + 'label fieldset legend details summary table caption thead tbody tfoot '
    + 'tr th td figure figcaption progress meter output abbr cite q');
  var SVG_TAGS = words('svg g path circle ellipse rect line polyline polygon '
    + 'text tspan title desc defs linearGradient radialGradient stop clipPath');
  // Of these not even the text stays. Of any other element it does.
  var WHOLLY_GONE = words('script style template noscript iframe object embed '
    + 'title textpath foreignObject svg math head link meta base audio video');
  var ATTRIBUTES = words('class id title lang dir role tabindex hidden type '
    + 'value checked disabled readonly placeholder min max step rows cols '
    + 'maxlength name for open datetime colspan rowspan scope selected low '
    + 'high optimum start reversed label inputmode width height style d cx cy '
    + 'r rx ry x y x1 y1 x2 y2 dx dy viewBox fill stroke stroke-width '
    + 'stroke-linecap stroke-linejoin stroke-dasharray stroke-dashoffset '
    + 'stroke-opacity fill-opacity fill-rule clip-rule opacity transform '
    + 'points offset stop-color stop-opacity gradientUnits gradientTransform '
    + 'preserveAspectRatio text-anchor dominant-baseline font-size '
    + 'font-family font-weight letter-spacing clip-path clipPathUnits '
    + 'pathLength vector-effect');
  var INPUT_TYPES = words('text search number date time month range checkbox '
    + 'radio');
  var SVG_NS = 'http://www.w3.org/2000/svg';

  function words(text) {
    var set = Object.create(null);
    text.split(' ').forEach(function (w) { set[w] = true; });
    return set;
  }

  // An address anywhere in a value, except a part of the same drawing and
  // a picture that is written out in full.
  function reachesOut(value) {
    return /(?:url|src)\(\s*(?!["']?(?:#|data:image\/))/i.test(value)
      || /(?:image-set|element|paint)\(/i.test(value);
  }

  function cleanStyle(style) {
    for (var i = style.length - 1; i >= 0; i -= 1) {
      var name = style[i], value = style.getPropertyValue(name);
      // A variable keeps its text as it was typed, escapes included.
      if (reachesOut(value) || (name.slice(0, 2) === '--' && /\\/.test(value))) {
        style.removeProperty(name);
      }
    }
  }

  function cleanRules(holder) {
    for (var i = holder.cssRules.length - 1; i >= 0; i -= 1) {
      var rule = holder.cssRules[i];
      if (rule.style) cleanStyle(rule.style);
      if (rule.cssRules && rule.cssRules.length) cleanRules(rule);
      var kept = rule.style || rule.cssRules;
      if (rule instanceof CSSFontFaceRule || (!kept && reachesOut(rule.cssText))) {
        holder.deleteRule(i);
      }
    }
  }

  function pageStyle(css) {
    var sheet = new CSSStyleSheet();
    sheet.replaceSync(css);  // leaves every @import out
    cleanRules(sheet);
    document.adoptedStyleSheets = [sheet];
  }

  var probe = document.implementation.createHTMLDocument('')
    .createElement('div');
  var styles = new Map();

  function styleText(text) {
    if (!styles.has(text)) {
      if (styles.size > 2000) styles.clear();
      probe.style.cssText = text;
      cleanStyle(probe.style);
      styles.set(text, probe.style.cssText);
    }
    return styles.get(text);
  }

  function allowed(name) {
    return ATTRIBUTES[name] || /^(?:aria|data)-[a-z0-9-]+$/.test(name);
  }

  var count = 0;

  // The children of *from* that may be drawn: [node, tag] for an element.
  function children(from, inSvg, out) {
    for (var n = from.firstChild; n; n = n.nextSibling) {
      if (n.nodeType === 3) out.push([n, null]);
      if (n.nodeType !== 1) continue;
      var tag = n.localName, svg = n.namespaceURI === SVG_NS;
      if (svg ? SVG_TAGS[tag] && (inSvg || tag === 'svg')
        : HTML_TAGS[tag] && !inSvg) {
        out.push([n, tag]);
      } else if (!svg && !inSvg && !WHOLLY_GONE[tag]) {
        children(n, inSvg, out);
      }
    }
    return out;
  }

  function keyOf(node) {
    return node.getAttribute('data-key') || node.getAttribute('id') || '';
  }

  function fits(live, tag, key) {
    return live && live.nodeType === 1 && live.localName === tag
      && live.drawn && live.drawn.key === key;
  }

  function morph(live, from, inSvg) {
    var at = live.firstChild;
    children(from, inSvg, []).forEach(function (pair) {
      var node = pair[0], tag = pair[1];
      if (!tag) {
        if (at && at.nodeType === 3) {
          if (at.data !== node.data) at.data = node.data;
          at = at.nextSibling;
        } else {
          live.insertBefore(document.createTextNode(node.data), at);
        }
        return;
      }
      if (++count > MAX_ELEMENTS) throw new Error('big');
      var key = keyOf(node), el = at;
      while (key && el && !fits(el, tag, key)) el = el.nextSibling;
      if (!fits(el, tag, key)) {
        el = node.namespaceURI === SVG_NS
          ? document.createElementNS(SVG_NS, tag) : document.createElement(tag);
        el.drawn = { key: key, attributes: {} };
      }
      if (el === at) at = at.nextSibling;
      else live.insertBefore(el, at);
      // The text of a field is its value (below), not its children.
      if (tag !== 'textarea') morph(el, node, inSvg || tag === 'svg');
      dress(el, node, tag);
    });
    while (at) {
      var next = at.nextSibling;
      live.removeChild(at);
      at = next;
    }
  }

  // Only what differs from the last drawing is set: what the person has
  // opened, ticked or typed since stays until the page itself changes it.
  function dress(el, node, tag) {
    var was = el.drawn.attributes, now = {};
    for (var i = 0; i < node.attributes.length; i += 1) {
      var name = node.attributes[i].name, value = node.attributes[i].value;
      if (!allowed(name)) continue;
      if (name === 'style') value = styleText(value);
      else if (name.slice(0, 5) !== 'data-' && reachesOut(value)
        && node.namespaceURI === SVG_NS) continue;
      if (name === 'type' && tag === 'input' && !INPUT_TYPES[value]) value = 'text';
      now[name] = value;
    }
    if (tag === 'button') now.type = 'button';
    if (tag === 'input' || tag === 'textarea') now.autocomplete = 'off';
    if (tag === 'textarea') now.value = node.textContent;
    var field = tag === 'textarea' || (tag === 'input'
      && !/^(checkbox|radio)$/.test(now.type || ''));
    Object.keys(was).forEach(function (name) {
      if (!(name in now)) {
        el.removeAttribute(name);
        if (name === 'checked') el.checked = false;
        if (name === 'selected') el.selected = false;
      }
    });
    Object.keys(now).forEach(function (name) {
      var changed = was[name] !== now[name];
      if (field && name === 'value') {
        // Not under the person's hands, unless they have just finished
        // with the field (Enter) or the page gives it another value.
        if (changed || el !== document.activeElement || el.drawn.finished) {
          if (el.value !== now.value) el.value = now.value;
        }
        return;
      }
      if (!changed) return;
      el.setAttribute(name, now[name]);
      if (name === 'checked') el.checked = true;
      if (name === 'selected') el.selected = true;
    });
    el.drawn.finished = false;
    el.drawn.attributes = now;
  }

  var html = null, drawn = false, timer = null, heights = 0;

  function show(text) {
    if (typeof text !== 'string') return;
    if (text.length > MAX_HTML) { stop('big'); return; }
    html = text;
    if (timer === null) timer = setTimeout(draw, 10);
  }

  function draw() {
    timer = null;
    if (stopped || html === null) return;
    var from = performance.now();
    count = 0;
    heights = 0;
    try {
      morph(root, new DOMParser().parseFromString(html, 'text/html').body, false);
    } catch (error) {
      stop('big');
      return;
    }
    drawn = true;
    measure();
    drawMs += performance.now() - from;
  }

  function measure() {
    // At most so many heights for one drawing: a page whose height depends
    // on the frame's would otherwise grow without end.
    if (stopped || !drawn || heights > 30) return;
    heights += 1;
    tell({ t: 'height', height: Math.ceil(Math.max(
      root.getBoundingClientRect().height, root.scrollHeight)) });
  }
  new ResizeObserver(measure).observe(root);

  // ── What the person does ──────────────────────────────────────────────

  // The last things the person typed here themselves: what a page keeps is
  // compared with what it was given to read, and these are theirs to keep.
  var typed = [];

  function pressed(e, el) {
    lastPress = performance.now();
    var data = {};
    Object.keys(el.dataset).forEach(function (key) {
      if (key !== 'do') data[key] = el.dataset[key];
    });
    worker.postMessage({ t: 'do', name: el.dataset.do, event: {
      value: 'value' in el ? String(el.value) : '',
      checked: !!el.checked, data: data } });
  }
  // A slider and a search field say each value while it is chosen, and so
  // not a second time when the person is done.
  function atOnce(el) { return /^(range|search)$/.test(el.type); }
  function isField(el) { return /^(input|textarea|select)$/.test(el.localName); }
  function named(e) {
    return e.isTrusted && !stopped && e.target.closest
      ? e.target.closest('[data-do]') : null;
  }
  root.addEventListener('click', function (e) {
    var el = named(e);
    if (el && !isField(el) && !el.disabled) pressed(e, el);
  });
  root.addEventListener('change', function (e) {
    var el = named(e);
    if (el && el === e.target && isField(el)) {
      if (el.drawn) el.drawn.finished = true;
      if (el.localName !== 'select') typed = typed.concat(el.value).slice(-20);
      if (atOnce(el) && el.drawn && el.drawn.said === el.value) return;
      pressed(e, el);
    }
  });
  root.addEventListener('input', function (e) {
    var el = named(e);
    if (el && el === e.target && atOnce(el)) {
      if (el.drawn) el.drawn.said = el.value;
      pressed(e, el);
    }
  });
  root.addEventListener('keydown', function (e) {
    var el = named(e);
    if (el && el === e.target && (e.key === 'Enter' || e.key === ' ')
      && !isField(el) && !/^(button|summary)$/.test(el.localName)) {
      e.preventDefault();
      pressed(e, el);
    }
  });

  // ── From Loore's page ─────────────────────────────────────────────────

  function look(d) {
    document.documentElement.setAttribute('data-theme', d.theme);
    Object.keys(d.vars || {}).forEach(function (name) {
      document.documentElement.style.setProperty(name, d.vars[name]);
    });
    if (worker) worker.postMessage({ t: 'theme', theme: d.theme });
  }

  window.addEventListener('message', function first(e) {
    if (e.source !== window.parent || !e.ports[0]) return;
    window.removeEventListener('message', first);
    port = e.ports[0];
    port.onmessage = function (event) {
      var d = event.data;
      if (d.t === 'start') {
        start(d);
      } else if (d.t === 'look') {
        look(d);
      } else if (d.t === 'answer') {
        asked = Math.max(0, asked - 1);
        if (!stopped) worker.postMessage(d);
      } else if (d.t === 'fonts') {
        d.fonts.forEach(function (font) {
          document.fonts.add(new FontFace(font.family, font.data, font.how));
        });
      }
    };
    tell({ t: 'ready' });
  });
}());
