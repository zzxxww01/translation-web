export type Change = { type: 'same' | 'delete' | 'insert'; text: string };

// Limit work even for long articles. Compare matching paragraphs independently and
// display a full replacement if a single changed section exceeds the cell budget.
export function changes(original: string, next: string): Change[] {
  const result: Change[] = [];
  let budget = 1_500_000;
  function emit(type: Change['type'], text: string) {
    if (!text) return;
    const last = result.at(-1);
    if (last?.type === type) last.text += text;
    else result.push({ type, text });
  }
  function compare(a: string, b: string) {
    if (a === b) {
      emit('same', a);
      return;
    }
    const left = Array.from(a),
      right = Array.from(b);
    let i = 0,
      m = left.length,
      n = right.length;
    while (i < m && i < n && left[i] === right[i]) i++;
    emit('same', left.slice(0, i).join(''));
    while (m > i && n > i && left[m - 1] === right[n - 1]) {
      m--;
      n--;
    }
    const width = n - i + 1,
      cells = (m - i + 1) * width;
    if (cells > budget || i === m || i === n) {
      emit('delete', left.slice(i, m).join(''));
      emit('insert', right.slice(i, n).join(''));
    } else {
      budget -= cells;
      const lcs = new Uint16Array(cells);
      const index = (x: number, y: number) => (x - i) * width + (y - i);
      for (let x = m - 1; x >= i; x--)
        for (let y = n - 1; y >= i; y--) {
          const pos = index(x, y);
          lcs[pos] =
            left[x] === right[y] ? 1 + lcs[pos + 1 + width] : Math.max(lcs[pos + 1], lcs[pos + width]);
        }
      let x = i,
        y = i;
      while (x < m || y < n) {
        if (x < m && y < n && left[x] === right[y]) {
          emit('same', left[x++]);
          y++;
        } else if (y === n || (x < m && lcs[index(x + 1, y)] >= lcs[index(x, y + 1)]))
          emit('delete', left[x++]);
        else emit('insert', right[y++]);
      }
    }
    emit('same', left.slice(m).join(''));
  }
  const a = original.split('\n'),
    b = next.split('\n');
  if (a.length !== b.length) compare(original, next);
  else
    a.forEach((p, i) => {
      if (i) emit('same', '\n');
      compare(p, b[i]);
    });
  // A single shared character in the middle of a rewritten phrase is usually
  // less useful than showing the original phrase followed by its replacement.
  const groups: Change[] = [];
  let before = '',
    after = '';
  function flush() {
    if (before) groups.push({ type: 'delete', text: before });
    if (after) groups.push({ type: 'insert', text: after });
    before = after = '';
  }
  result.forEach(({ type, text }, index) => {
    if (type === 'same' && (index === 0 || index === result.length - 1 || !/^\p{Script=Han}$/u.test(text))) {
      flush();
      groups.push({ type, text });
    } else {
      if (type !== 'insert') before += text;
      if (type !== 'delete') after += text;
    }
  });
  flush();
  return groups;
}
