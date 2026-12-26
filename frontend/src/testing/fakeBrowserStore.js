// Stand-ins for the two browser features jsdom lacks: IndexedDB (the few
// calls utils/unsentAudio makes, over Maps) and Web Locks.

const later = (work) => { Promise.resolve().then(work); };

export function fakeIndexedDB() {
  const databases = new Map();
  const disk = {
    full: false,
    dead: false,  // open() never answers
    /** Whether there is a database at all. */
    isThere: () => databases.size > 0,
    /** What a store of the only database holds. */
    rows: (store) => [...databases.values()].flatMap((stores) => [...stores.get(store).values()]),
    open(name) {
      const request = {};
      if (disk.dead) return request;
      later(() => {
        const isNew = !databases.has(name);
        const stores = databases.get(name) || new Map();
        request.result = {
          createObjectStore: (store) => { stores.set(store, new Map()); },
          transaction: () => transaction(stores),
          close() {},
        };
        let aborted = false;
        request.transaction = { abort: () => { aborted = true; } };
        if (isNew) request.onupgradeneeded();
        if (aborted) { request.onerror(); return; }
        databases.set(name, stores);
        request.onsuccess();
      });
      return request;
    },
  };
  // Each write is applied at the end, all or none, as a real one is.
  function transaction(stores) {
    const tx = { error: null };
    const writes = [];
    tx.objectStore = (name) => {
      const rows = stores.get(name);
      return {
        put: (row) => { writes.push(() => rows.set(row.key, { ...row })); return {}; },
        delete: (key) => { writes.push(() => rows.delete(key)); return {}; },
        get: (key) => ({ result: rows.get(key) }),
        getAll: () => {
          const request = { result: [...rows.values()].map((row) => ({ ...row })) };
          later(() => request.onsuccess?.());
          return request;
        },
      };
    };
    // After what a request's onsuccess still writes.
    later(() => later(() => {
      if (disk.full && writes.length > 0) {
        tx.error = Object.assign(new Error('no room'), { name: 'QuotaExceededError' });
        tx.onabort();
        return;
      }
      writes.forEach((write) => write());
      tx.oncomplete();
    }));
    return tx;
  }
  return disk;
}

export function fakeLocks() {
  const held = new Set();
  const lines = new Map();  // by name, what the last in line waits for
  return {
    request(name, options, work) {
      const run = work || options;
      if (work && options.ifAvailable && held.has(name)) return Promise.resolve(run(null));
      const go = () => {
        held.add(name);
        return Promise.resolve(run({ name })).finally(() => held.delete(name));
      };
      const over = held.has(name) ? lines.get(name).then(go) : go();
      lines.set(name, over);
      return over;
    },
    query: () => Promise.resolve({ held: [...held].map((name) => ({ name })) }),
  };
}
