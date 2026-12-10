/**
 * CSS 变量门禁：所有 `var(--x)`（无兜底值）必须在样式里定义过。
 *
 * 背景：`padding: var(--space-5)` 在变量不存在时整条声明会被浏览器丢弃，
 * 表现不是「值不对」而是「内边距完全消失」，肉眼很难第一眼定位。
 * 这个脚本在 `npm run dev` 与 `npm run build` 前执行，把这类问题拦在启动阶段。
 *
 * 约定：
 * - `var(--x, fallback)` 有兜底，不算错误；
 * - `var(--status-${value})` 这类动态拼接（变量名以 `-` 结尾）跳过；
 * - 定义可以来自任意 `.vue` / `.css` 文件，因为 CSS 自定义属性会继承。
 */

import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url))
const SRC_DIR = path.resolve(SCRIPT_DIR, '..', 'src')
const DEFINITION_RE = /(--[A-Za-z0-9_-]+)\s*:/g
const USAGE_RE = /var\(\s*(--[A-Za-z0-9_-]+)\s*(,)?/g

function collectFiles(dir) {
  const files = []
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) files.push(...collectFiles(full))
    else if (/\.(vue|css)$/.test(entry.name)) files.push(full)
  }
  return files
}

export function checkCssVars(srcDir = SRC_DIR) {
  const files = collectFiles(srcDir)
  const defined = new Set()
  const sources = new Map()

  for (const file of files) {
    const text = fs.readFileSync(file, 'utf8')
    sources.set(file, text)
    for (const match of text.matchAll(DEFINITION_RE)) {
      defined.add(match[1])
    }
  }

  const errors = []
  for (const [file, text] of sources) {
    for (const match of text.matchAll(USAGE_RE)) {
      const name = match[1]
      const hasFallback = Boolean(match[2])
      if (hasFallback) continue
      if (name.endsWith('-')) continue
      if (defined.has(name)) continue
      const line = text.slice(0, match.index).split('\n').length
      errors.push({
        file: path.relative(path.resolve(srcDir, '..'), file).replaceAll('\\', '/'),
        line,
        name,
      })
    }
  }
  return errors
}

export function formatCssVarErrors(errors) {
  return [
    '发现未定义的 CSS 变量（整条声明会被浏览器丢弃）：',
    ...errors.map(
      (item) => `  ${item.file}:${item.line}  var(${item.name})`
    ),
    '请在 src/styles/tokens.css 或对应组件样式里定义，或给 var() 加兜底值。',
  ].join('\n')
}

const isCli =
  process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)

if (isCli) {
  const errors = checkCssVars()
  if (errors.length) {
    console.error(formatCssVarErrors(errors))
    process.exit(1)
  }
  console.log('CSS 变量检查通过')
}
