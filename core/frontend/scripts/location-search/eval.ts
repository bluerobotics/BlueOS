// Measures how often the expected place shows up for vague questions, with the shipped search and with
// the lexical search it falls back to without the model.
// eval-real.json has real forum and issue titles, each mapped to the places that answer it.
// Usage: bun scripts/location-search/eval.ts [--verbose]
import { join } from 'path'

import { LocationSearch } from '@/libs/location-search/search'
import { StaticEmbedder } from '@/libs/location-search/static-embedding'
import { locations } from '@/router/routes'

const assets = join(import.meta.dir, '../../public/assets/location-search')
const questions: { query: string, expected: string[] }[] = await Bun.file(
  join(import.meta.dir, 'eval-real.json'),
).json()
const verbose = process.argv.includes('--verbose')

const places = new Set(locations.map((entry) => entry.place))
const static_embedder = new StaticEmbedder(
  await Bun.file(join(assets, 'static-model.json')).json(),
  await Bun.file(join(assets, 'static-model.bin')).arrayBuffer(),
)
const variants: [string, StaticEmbedder | undefined][] = [
  ['lexical', undefined],
  ['lexical + static', static_embedder],
]

// ranks hold the position of the first expected place in the top 8, -1 when it is missing
function top(ranks: number[], count: number): string {
  return `top${count} ${ranks.filter((rank) => rank >= 0 && rank < count).length}/${ranks.length}`
}

const unreachable = questions.filter(({ expected }) => !expected.some((place) => places.has(place)))
console.log(`${places.size} places, ${questions.length} questions, ${unreachable.length} without a place`)
for (const [name, embedder] of variants) {
  const search = new LocationSearch(locations, embedder)
  const failures: string[] = []
  const ranks = questions.map(({ query, expected }) => {
    const found = search.search(query, 8).map((result) => result.entry.place)
    const rank = found.findIndex((place) => expected.includes(place))
    if (rank < 0 || rank >= 3) failures.push(`  ${query} [${expected.join(' | ')}] -> ${found.slice(0, 3).join(' | ')}`)
    return rank
  })
  console.log(`${name.padEnd(18)} ${top(ranks, 1)}  ${top(ranks, 3)}${embedder ? `  ${top(ranks, 8)}` : ''}`)
  if (verbose) console.log(failures.join('\n'))
}
