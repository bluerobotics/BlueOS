const { relative, sep } = require('node:path')

const { ESLint } = require('eslint')

const baseline = require('./typescript-lint-baseline.json')

async function main() {
  const eslint = new ESLint({
    ignorePath: '.gitignore',
    overrideConfig: { ignorePatterns: ['src/components/vue-tour'] },
  })
  const results = await eslint.lintFiles('src/**/*.ts')
  const missingFiles = new Set(Object.keys(baseline))

  for (const { filePath, messages } of results) {
    const file = relative(process.cwd(), filePath).split(sep).join('/')
    missingFiles.delete(file)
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
    for (const [ruleId, count] of Object.entries(remaining)) {
      if (count > 0) {
        console.error(`${file}: the baseline allows ${count} more ${ruleId} finding(s) than exist, lower it`)
        process.exitCode = 1
      }
    }
  }

  for (const file of missingFiles) {
    console.error(`${file}: ESLint did not lint this file, remove it from the baseline`)
    process.exitCode = 1
  }
}

main().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
