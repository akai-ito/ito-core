// The dot product memory's search ranks every chunk by, against the query: the vectors are normalised, so it's their
// cosine. It runs over every chunk on every recall and Life search (5,800 chunks of 384 numbers took 18 ms with
// `reduce`), so it's a plain loop, the one place outside src/cell.ts the lint rules allow one.
export const dot = (left: Float32Array, right: Float32Array): number => {
  if (left.length !== right.length) return 0;
  let sum = 0;
  for (let index = 0; index < left.length; index += 1) sum += (left[index] ?? 0) * (right[index] ?? 0);
  return sum;
};
