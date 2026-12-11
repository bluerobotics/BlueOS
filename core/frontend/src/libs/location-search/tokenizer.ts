// Unigram (sentencepiece) tokenizer, enough of it to read model2vec vocabularies

export default class UnigramTokenizer {
  private pieces = new Map<string, number>()

  private max_length = 0

  constructor(pieces: string[], private scores: ArrayLike<number>) {
    pieces.forEach((piece, id) => {
      this.pieces.set(piece, id)
      this.max_length = Math.max(this.max_length, piece.length)
    })
  }

  // Viterbi over the vocabulary, characters missing from it are dropped
  tokenizeWord(word: string): number[] {
    const text = `▁${word}`
    const best = new Float64Array(text.length + 1).fill(-Infinity)
    const from: { start: number, id: number }[] = new Array(text.length + 1)
    best[0] = 0
    for (let start = 0; start < text.length; start += 1) {
      if (best[start] === -Infinity) continue
      for (let end = start + 1; end <= Math.min(text.length, start + this.max_length); end += 1) {
        const id = this.pieces.get(text.slice(start, end))
        if (id === undefined) continue
        const score = best[start] + this.scores[id]
        if (score > best[end]) {
          best[end] = score
          from[end] = { start, id }
        }
      }
      if (best[start] - 100 > best[start + 1]) {
        best[start + 1] = best[start] - 100
        from[start + 1] = { start, id: -1 }
      }
    }
    const ids: number[] = []
    for (let end = text.length; end > 0; end = from[end].start) {
      if (from[end].id >= 0) ids.push(from[end].id)
    }
    return ids.reverse()
  }

  tokenize(text: string): number[] {
    return text.normalize('NFKC').toLowerCase()
      .replace(/[!-/:-@[-`{-~]/g, ' $& ')
      .split(/\s+/)
      .filter((word) => word.length > 0)
      .flatMap((word) => this.tokenizeWord(word))
  }
}
