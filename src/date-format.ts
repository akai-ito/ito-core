import { createCell } from "#cell.ts";

// Making an Intl.DateTimeFormat costs about 50 µs and formatting with one about 1 µs, and the day helpers run
// thousands of times in one request (People, Life, a place's page), so each locale and set of options is made once
// and kept. A time zone that doesn't exist throws, as `new Intl.DateTimeFormat` does, and nothing is kept for it.
// One without a time zone follows the process's, which can change, so it's made each time.
const mostKept = 256;

const kept = createCell<ReadonlyMap<string, Intl.DateTimeFormat>>(new Map());

export const dateFormat = (locale?: string, options: Intl.DateTimeFormatOptions = {}): Intl.DateTimeFormat => {
  if (options.timeZone === undefined) return new Intl.DateTimeFormat(locale, options);
  const key = `${locale ?? ""} ${JSON.stringify(options)}`;
  const known = kept.get().get(key);
  if (known) return known;
  const made = new Intl.DateTimeFormat(locale, options);
  kept.update((current) => new Map([...(current.size >= mostKept ? [] : current), [key, made]]));
  return made;
};
