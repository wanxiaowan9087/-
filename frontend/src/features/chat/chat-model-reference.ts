import { products } from './product-catalog'

// Only wording typed by the user reaches this resolver. A result identifies
// a catalog entry mentioned in a question, never what the user owns or what
// the assistant recommends. No assistant text, URLs or media are trusted.
const supported = new Set(['s8-echo', 'x9-comb', 'm6-spot'])
const catalogAliases = new Map<string, string>(products.map(({ id, name }) => [
  name.normalize('NFKC').toLowerCase().replace(/\s/g, ''), id,
]))
const canonicalIds = new Set(products.map(({ id }) => id))

export function resolveChatModelReference(question: string) {
  const value = question.normalize('NFKC').toLowerCase().replace(/[‐‑‒–−]/gu, '-')
  const ids = new Set<string>()
  const explicit = /(?<![a-z0-9-])(?:s8|x9|m6)(?:\s*-\s*|\s+)[a-z][a-z0-9]*(?:-[a-z0-9]+)*(?![a-z0-9-])/gu
  for (const match of value.matchAll(explicit)) {
    const id = match[0].replace(/\s*-\s*/g, '-').replace(/\s+/g, '-')
    // Treat unknown hyphenated model codes as possible competing SKUs too.
    if (canonicalIds.has(id) || match[0].includes('-')) ids.add(id)
  }
  const named = /(?<![a-z0-9-])(?:s8|x9|m6)\s*(?:回声|轻羽|皓月|梳影|凌界|曜石|方糖|霞陶)(?![a-z0-9-])/gu
  const aliasesWithoutCatalogName = new Map([['s8轻羽', 's8-air'], ['x9凌界', 'x9-edge']])
  for (const match of value.matchAll(named)) {
    const alias = match[0].replace(/\s/g, '')
    ids.add(catalogAliases.get(alias) ?? aliasesWithoutCatalogName.get(alias) ?? alias)
  }
  if (ids.size !== 1) return null
  const [id] = ids
  if (!id || !supported.has(id)) return null
  return products.find(product => product.id === id) ?? null
}
