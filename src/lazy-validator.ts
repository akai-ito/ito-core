import type { ValidateFunction } from "ajv/dist/2020.js";
import { createCell } from "#cell.ts";

// A schema compiled the first time something is checked against it, rather than as the server starts: compiling
// every route's schema, every motion kind's and every made page's took ~0.3 s of each start, and most aren't used
// for a while. It's called as the compiled function is, and its `errors` are that function's from the last check, as
// Fastify reads them. A schema that can't compile throws at its first check; test/speed.test.ts checks them all.
export const lazily = <Value = unknown>(compile: () => ValidateFunction<Value>): ValidateFunction<Value> => {
  const compiled = createCell<ValidateFunction<Value> | undefined>(undefined);
  const validator = (): ValidateFunction<Value> => {
    const known = compiled.get();
    if (known) return known;
    const made = compile();
    compiled.set(made);
    return made;
  };
  const stub = (() => false) as unknown as ValidateFunction<Value>;
  return new Proxy(stub, {
    apply: (_target, self, given: readonly unknown[]) => Reflect.apply(validator(), self, given) as unknown,
    get: (target, property): unknown =>
      property === "errors" ? compiled.get()?.errors : (Reflect.get(target, property) as unknown),
  });
};
