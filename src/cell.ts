export type Cell<Value> = {
  readonly get: () => Value;
  readonly set: (next: Value) => void;
  readonly update: (change: (current: Value) => Value) => Value;
};

export const createCell = <Value>(initial: Value): Cell<Value> => {
  const box = { value: initial };
  return {
    get: () => box.value,
    set: (next) => {
      box.value = next;
    },
    update: (change) => {
      box.value = change(box.value);
      return box.value;
    },
  };
};

// What's kept to save work, such as pages read from the Thread: changed in place, so keeping one more of hundreds
// doesn't copy the rest, and bounded, the oldest going past `most`. What keeps one must clear it on every write.
export type KeptMap<Key, Value> = {
  readonly get: (key: Key) => Value | undefined;
  readonly set: (key: Key, value: Value) => void;
  readonly forget: (key: Key) => void;
  readonly size: () => number;
};

export const createKeptMap = <Key, Value>(most: number): KeptMap<Key, Value> => {
  const map = new Map<Key, Value>();
  return {
    get: (key) => map.get(key),
    set: (key, value) => {
      map.delete(key);
      map.set(key, value);
      const oldest = map.size > most ? map.keys().next() : undefined;
      if (oldest?.done === false) map.delete(oldest.value);
    },
    forget: (key) => {
      map.delete(key);
    },
    size: () => map.size,
  };
};
