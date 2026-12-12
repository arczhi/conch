// Split an amount by weights so the parts add up to the total exactly.
// Round each part first, then hand out remainders largest weight first - same idea as the

export function allocate(total, weights) {
  if (!Array.isArray(weights) || weights.length === 0) throw new Error('weights 不能为空');
  if (!Number.isInteger(total)) throw new Error('total 必须是整数分');
  const clean = weights.map((w) => {
    if (!Number.isInteger(w) || w < 0) throw new Error('权重必须是非负整数');
    return w;
  });
  const sum = clean.reduce((a, b) => a + b, 0);
  if (sum === 0) throw new Error('权重之和不能为 0');

  const out = clean.map((w) => Math.floor((total * w) / sum));
  let given = out.reduce((a, b) => a + b, 0);
  // queue by remainder size; equal remainders keep their original order
  const order = clean
    .map((w, i) => ({ i, rem: (total * w) % sum }))
    .sort((a, b) => b.rem - a.rem || a.i - b.i)
    .map((x) => x.i);

  let k = 0;
  while (given < total) {
    out[order[k % order.length]] += 1;
    given += 1;
    k += 1;
  }
  return out;
}
