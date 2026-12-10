/**
 * Markdown 渲染门禁：富文本/说明栏的 Markdown 由手写渲染器处理，
 * 链接转义与强调替换一旦回退就会悄悄写坏 URL，这里用最小用例拦住。
 */

import { renderMarkdown } from '../src/utils/markdown.js'

const CASES = [
  {
    name: '带查询参数的链接只转义一次',
    input: '[文档](https://a.com/p?x=1&y=2)',
    includes: ['href="https://a.com/p?x=1&amp;y=2"'],
    excludes: ['&amp;amp;'],
  },
  {
    name: '带查询参数的图片只转义一次',
    input: '![图](https://a.com/i.png?w=1&h=2)',
    includes: ['src="https://a.com/i.png?w=1&amp;h=2"'],
    excludes: ['&amp;amp;'],
  },
  {
    name: 'URL 里的下划线不被当成强调',
    input: '[路径](https://x/_foo_)',
    includes: ['href="https://x/_foo_"'],
    excludes: ['<em>'],
  },
  {
    name: '原文 HTML 一律转义',
    input: '<script>alert(1)</script>',
    includes: ['&lt;script&gt;'],
    excludes: ['<script>'],
  },
  {
    name: '非 http(s) 链接不生成 a 标签',
    input: '[x](javascript:alert(1))',
    includes: ['javascript:alert(1)'],
    excludes: ['<a '],
  },
  {
    name: '链接文字里的行内代码能展开',
    input: '[`code`](https://b.com)',
    includes: ['<a href="https://b.com"', '<code>code</code>'],
    excludes: ['\u0002'],
  },
  {
    name: '链接文字里的加粗能展开',
    input: '[**重要**](https://a.com)',
    includes: ['<strong>重要</strong>'],
    excludes: ['\u0002'],
  },
  {
    name: '图片 alt 不写入 HTML 标签',
    input: '![**图** 与 `code`](https://a.com/i.png)',
    includes: ['alt="图 与 code"'],
    excludes: ['alt="<strong>', '<code>code</code>'],
  },
  {
    name: '正常强调仍然生效',
    input: '这里 **加粗** 和 *斜体*',
    includes: ['<strong>加粗</strong>', '<em>斜体</em>'],
    excludes: [],
  },
]

let failed = 0
for (const item of CASES) {
  const html = renderMarkdown(item.input)
  const missing = (item.includes || []).filter((text) => !html.includes(text))
  const leaked = (item.excludes || []).filter((text) => html.includes(text))
  const dangling = html.includes('\u0002') ? ['未展开的占位符'] : []
  if (missing.length || leaked.length || dangling.length) {
    failed += 1
    console.error(`[FAIL] ${item.name}`)
    if (missing.length) console.error(`  缺少：${missing.join(', ')}`)
    if (leaked.length) console.error(`  不应出现：${leaked.join(', ')}`)
    if (dangling.length) console.error(`  ${dangling.join(', ')}`)
    console.error(`  实际：${html}`)
  }
}

if (failed) {
  console.error(`Markdown 渲染检查未通过：${failed} 个用例失败`)
  process.exit(1)
}
console.log('Markdown 渲染检查通过')
