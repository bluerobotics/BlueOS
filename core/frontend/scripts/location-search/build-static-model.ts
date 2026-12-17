// Prunes minishlab/potion-multilingual-128M down to latin script tokens plus every token
// the location descriptions need, and stores it as int8 with one scale per token.
import {
  existsSync, mkdirSync, readFileSync, writeFileSync,
} from 'fs'
import { join } from 'path'

import UnigramTokenizer from '@/libs/location-search/tokenizer'
import { locations } from '@/router/routes'

const model_url = 'https://huggingface.co/minishlab/potion-multilingual-128M/resolve/main'
const cache = join(import.meta.dir, '../../node_modules/.cache/location-search')
const output = join(import.meta.dir, '../../public/assets/location-search')
const vocabulary_size = Number(process.env.VOCABULARY_SIZE ?? 10000)
const latin = /^▁?[\p{Script=Latin}\d\p{P}]+$/u

async function download(name: string): Promise<string> {
  const path = join(cache, name)
  if (!existsSync(path)) {
    mkdirSync(cache, { recursive: true })
    console.log(`Downloading ${name}..`)
    const response = await fetch(`${model_url}/${name}`)
    if (!response.ok) throw new Error(`Failed to download ${name}: ${response.status}`)
    writeFileSync(path, Buffer.from(await response.arrayBuffer()))
  }
  return path
}

const tokenizer_json = JSON.parse(readFileSync(await download('tokenizer.json'), 'utf8'))
const { vocab } = tokenizer_json.model
const safetensors = readFileSync(await download('model.safetensors'))
const header_length = Number(safetensors.readBigUInt64LE(0))
const { embeddings } = JSON.parse(safetensors.subarray(8, 8 + header_length).toString())
if (embeddings.dtype !== 'F32') throw new Error(`Expected F32 embeddings, got ${embeddings.dtype}`)
const [, dim] = embeddings.shape
const weights = new Float32Array(
  safetensors.buffer.slice(safetensors.byteOffset + 8 + header_length + embeddings.data_offsets[0]),
)

const tokenizer = new UnigramTokenizer(vocab.map(([piece]) => piece), vocab.map(([, score]) => score))
const needed = new Set<number>()
for (const entry of locations) {
  for (const text of [entry.description, entry.place]) {
    tokenizer.tokenize(text).forEach((id) => needed.add(id))
  }
}
// Single characters keep every word reachable after pruning
const by_score = vocab.map(([piece, score], id) => ({ piece, score, id }))
  .filter(({ piece, id }) => id > 1 && latin.test(piece))
  .sort((a, b) => b.score - a.score)
by_score.filter(({ piece }) => piece.replace('▁', '').length <= 1).forEach(({ id }) => needed.add(id))
for (const { id } of by_score) {
  if (needed.size >= vocabulary_size) break
  needed.add(id)
}

const ids = [...needed].sort((a, b) => a - b)
const scales = new Float32Array(ids.length)
const vectors = new Int8Array(ids.length * dim)
ids.forEach((id, row) => {
  const vector = weights.subarray(id * dim, (id + 1) * dim)
  const scale = Math.max(...vector.map(Math.abs)) / 127 || 1
  scales[row] = scale
  vector.forEach((value, index) => { vectors[row * dim + index] = Math.round(value / scale) })
})

mkdirSync(output, { recursive: true })
writeFileSync(join(output, 'static-model.json'), JSON.stringify({
  pieces: ids.map((id) => vocab[id][0]),
  scores: ids.map((id) => Math.round(vocab[id][1] * 1000) / 1000),
  dim,
}))
writeFileSync(
  join(output, 'static-model.bin'),
  Buffer.concat([Buffer.from(scales.buffer), Buffer.from(vectors.buffer)]),
)
console.log(`Static model: ${ids.length} tokens x ${dim} dims`)
