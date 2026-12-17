import MiniSearch from 'minisearch'

import { Entry } from '@/router/routes'

import { dot, normalize, StaticEmbedder } from './static-embedding'

export interface Result {
  entry: Entry
  score: number
}

// Question words carry no meaning for lexical matching, the embeddings still see them
const stopwords = new Set(`
  a an and are can do does for from how i in is it my of on or the this to what where which why with
`.trim().split(/\s+/))

// Pages that mention a bit of everything win vague queries they can't answer
const catch_all_places = new Set([
  'Main',
  'Wizard',
  'Extensions',
  'Vehicle Setup',
  'Vehicle Setup › Configure',
  'Vehicle Setup › Overview',
  'Vehicle Reboot Required Tray Menu',
])
const catch_all_weight = 0.7

export class LocationSearch {
  private lexical = new MiniSearch<Entry & { id: number }>({
    fields: ['description', 'place'],
    processTerm: (term) => {
      const lower = term.toLowerCase()
      return lower.length > 1 && !stopwords.has(lower) ? lower : null
    },
  })

  private vectors: Float32Array[]

  // Without an embedder the search is lexical only
  constructor(private entries: Entry[], private embedder?: StaticEmbedder) {
    this.lexical.addAll(entries.map((entry, id) => ({ ...entry, id })))
    // Entry vectors mix the description with the name of the place
    this.vectors = embedder ? entries.map(({ description, place }) => {
      const description_vector = embedder.embed(description)
      const place_vector = embedder.embed(place)
      return normalize(description_vector.map((value, index) => value + 0.5 * place_vector[index]))
    }) : []
  }

  search(query: string, limit = 5): Result[] {
    // Lexical alone must still reach full scores, or the display cutoff hides its results
    const semantic_weight = this.embedder ? 0.4 : 0
    const scores = new Float32Array(this.entries.length)
    const lexical = this.lexical.search(query, {
      // Short words are acronyms or particles: "SD" must not turn into "SDP" or "ID" into "IDE"
      fuzzy: (term) => term.length >= 4 && 0.2,
      prefix: (term) => term.length >= 3,
    })
    const lexical_max = lexical[0]?.score ?? 1
    for (const result of lexical) {
      scores[result.id] = (1 - semantic_weight) * result.score / lexical_max
    }
    if (this.embedder) {
      const query_vector = this.embedder.embed(query)
      const semantic = this.vectors.map((vector) => dot(vector, query_vector))
      // Cosine ranges differ a lot between models, so only how far above average an entry is counts
      const mean = semantic.reduce((sum, value) => sum + value, 0) / semantic.length
      const range = Math.max(...semantic) - mean || 1
      semantic.forEach((value, id) => { scores[id] += semantic_weight * Math.max(0, value - mean) / range })
    }
    return [...scores].map((score, id) => {
      const entry = this.entries[id]
      return { entry, score: catch_all_places.has(entry.place) ? score * catch_all_weight : score }
    }).filter((result) => result.score > 0).sort((a, b) => b.score - a.score).slice(0, limit)
  }
}
