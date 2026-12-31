const MODULE_NAME = /^[a-z][a-z0-9_]*$/;

export function manifestDependencies(source) {
  const key = /(['"])depends\1\s*:\s*\[/m.exec(source);
  if (!key) return [];
  let index = key.index + key[0].length;
  const dependencies = [];
  while (index < source.length) {
    while (/\s/.test(source[index] ?? '')) index += 1;
    if (source[index] === '#') {
      while (index < source.length && source[index] !== '\n') index += 1;
      continue;
    }
    if (source[index] === ']') return dependencies;
    if (source[index] === ',') { index += 1; continue; }
    const quote = source[index];
    if (quote !== "'" && quote !== '"') throw new Error('addon dependencies must be literal strings');
    index += 1;
    const start = index;
    while (index < source.length && source[index] !== quote) {
      if (source[index] === '\\') throw new Error('escaped addon dependencies are unsupported');
      index += 1;
    }
    if (index >= source.length) throw new Error('invalid dependency string');
    const name = source.slice(start, index);
    if (!MODULE_NAME.test(name)) throw new Error('invalid addon dependency name');
    dependencies.push(name);
    index += 1;
  }
  throw new Error('invalid depends list in addon manifest');
}
