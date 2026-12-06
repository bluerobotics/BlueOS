const { relative, sep } = require('node:path')

const { ESLint } = require('eslint')

const baseline = require('./typescript-lint-baseline.json')

async function main() {
  const eslint = new ESLint({
    ignorePath: '.gitignore',
    overrideConfig: { ignorePatterns: ['src/components/vue-tour'] },
  })
  const results = await eslint.lintFiles('src/**/*.ts')

  for (const { filePath, messages } of results) {
    const file = relative(process.cwd(), filePath).split(sep).join('/')
    // Allow existing findings by file and rule so unrelated files can adopt lint immediately.
    const remaining = { ...baseline[file] }
    for (const { ruleId, fatal, line, column, message } of messages) {
      if (!fatal && ruleId && remaining[ruleId] > 0) {
        remaining[ruleId] -= 1
        continue
      }
      console.error(`${file}:${line}:${column}: ${message} (${ruleId ?? 'eslint'})`)
      process.exitCode = 1
    }
  }
}

main().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
