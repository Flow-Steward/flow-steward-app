type Line = { kind: "same" | "del" | "ins"; text: string };

/** Lines the two texts do not share, by their longest common subsequence. */
export function changedLines(before: string, after: string): Line[] {
  const left = before ? before.split("\n") : [];
  const right = after ? after.split("\n") : [];
  // Two very long texts are shown whole rather than compared for seconds.
  if (left.length * right.length > 1_000_000) {
    return [...left.map((text): Line => ({ kind: "del", text })), ...right.map((text): Line => ({ kind: "ins", text }))];
  }
  const common = Array.from({ length: left.length + 1 }, () => new Uint32Array(right.length + 1));
  for (let i = left.length - 1; i >= 0; i -= 1) {
    for (let j = right.length - 1; j >= 0; j -= 1) {
      common[i][j] = left[i] === right[j] ? common[i + 1][j + 1] + 1 : Math.max(common[i + 1][j], common[i][j + 1]);
    }
  }
  const lines: Line[] = [];
  let i = 0;
  let j = 0;
  while (i < left.length || j < right.length) {
    if (i < left.length && j < right.length && left[i] === right[j]) {
      lines.push({ kind: "same", text: left[i] });
      i += 1;
      j += 1;
    } else if (j >= right.length || (i < left.length && common[i + 1][j] >= common[i][j + 1])) {
      lines.push({ kind: "del", text: left[i] });
      i += 1;
    } else {
      lines.push({ kind: "ins", text: right[j] });
      j += 1;
    }
  }
  return lines;
}
