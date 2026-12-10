/**
 * 轻量 Markdown 渲染：先把原文整体转义，再解析结构。
 *
 * 需求单说明允许外部 AI 直接写 Markdown，所以这里不依赖第三方库，
 * 也不信任原文里的任何 HTML——所有文本先转义，只有本文件生成的标签
 * 会进入 v-html，链接地址再做一次协议白名单。
 */

const ESCAPE_MAP = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;',
}

function escapeHtml(text) {
  return String(text ?? '').replace(/[&<>"']/g, (ch) => ESCAPE_MAP[ch])
}

function safeUrl(raw) {
  const text = String(raw || '').trim().replace(/^<|>$/g, '')
  if (!text) return ''
  // raw 已经过 escapeHtml，这里只做协议白名单，不能再转义一次
  if (/^(https?:\/\/|mailto:|\/|#)/i.test(text)) return text
  return ''
}

function emphasize(text) {
  let out = text.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
  out = out.replace(/__([^_]+)__/g, '<strong>$1</strong>')
  out = out.replace(/~~([^~]+)~~/g, '<del>$1</del>')
  out = out.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
  out = out.replace(/(^|[^_\w])_([^_\n]+)_/g, '$1<em>$2</em>')
  return out
}

function expandSlots(text, slots) {
  let out = text
  // 链接文字里的占位符会随外层标签一起存进 slots，必须反复展开到稳定
  for (let i = 0; i <= slots.length; i += 1) {
    const next = out.replace(
      /\u0002(\d+)\u0002/g,
      (_, index) => slots[Number(index)] || ''
    )
    if (next === out) break
    out = next
  }
  return out
}

function renderInline(raw) {
  const slots = []
  const stash = (html) => {
    slots.push(html)
    return `\u0002${slots.length - 1}\u0002`
  }
  let text = escapeHtml(raw)
  // 行内代码、链接与图片先换成占位符，避免后续强调替换改到 href 内部
  text = text.replace(/`([^`]+)`/g, (_, code) => stash(`<code>${code}</code>`))
  text = text.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (match, alt, url) => {
    const src = safeUrl(url)
    if (!src) return match
    // alt 是纯文本属性：展开占位符后去掉标记标签，不能把 <strong>/<code> 写进属性
    const altText = expandSlots(emphasize(alt), slots).replace(/<[^>]+>/g, '')
    return stash(`<img src="${src}" alt="${altText}" loading="lazy">`)
  })
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (match, label, url) => {
    const href = safeUrl(url)
    if (!href) return match
    return stash(
      `<a href="${href}" target="_blank" rel="noopener noreferrer">${emphasize(
        label
      )}</a>`
    )
  })
  text = emphasize(text)
  return expandSlots(text, slots)
}

function isTableRow(line) {
  return /^\s*\|.*\|\s*$/.test(line)
}

function splitTableRow(line) {
  return line
    .trim()
    .replace(/^\||\|$/g, '')
    .split('|')
    .map((cell) => cell.trim())
}

function isTableDivider(line) {
  return /^\s*\|?[\s:|-]+\|?\s*$/.test(line) && line.includes('-')
}

export function renderMarkdown(source) {
  const text = String(source || '').replace(/\r\n?/g, '\n')
  if (!text.trim()) return ''

  const lines = text.split('\n')
  const out = []
  let paragraph = []
  let index = 0

  const flushParagraph = () => {
    if (!paragraph.length) return
    out.push(`<p>${paragraph.map(renderInline).join('<br>')}</p>`)
    paragraph = []
  }

  while (index < lines.length) {
    const line = lines[index]

    if (/^```/.test(line.trim())) {
      flushParagraph()
      const lang = line.trim().slice(3).trim()
      const buffer = []
      index += 1
      while (index < lines.length && !/^```/.test(lines[index].trim())) {
        buffer.push(lines[index])
        index += 1
      }
      index += 1
      const cls = lang ? ` class="language-${escapeHtml(lang)}"` : ''
      out.push(`<pre><code${cls}>${escapeHtml(buffer.join('\n'))}</code></pre>`)
      continue
    }

    if (!line.trim()) {
      flushParagraph()
      index += 1
      continue
    }

    const heading = line.match(/^(#{1,4})\s+(.*)$/)
    if (heading) {
      flushParagraph()
      const level = heading[1].length
      out.push(`<h${level}>${renderInline(heading[2])}</h${level}>`)
      index += 1
      continue
    }

    if (/^\s{0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) {
      flushParagraph()
      out.push('<hr>')
      index += 1
      continue
    }

    if (
      isTableRow(line) &&
      index + 1 < lines.length &&
      isTableDivider(lines[index + 1])
    ) {
      flushParagraph()
      const header = splitTableRow(line)
      index += 2
      const rows = []
      while (index < lines.length && isTableRow(lines[index])) {
        rows.push(splitTableRow(lines[index]))
        index += 1
      }
      const head = header.map((cell) => `<th>${renderInline(cell)}</th>`).join('')
      const body = rows
        .map(
          (row) =>
            `<tr>${header
              .map((_, cellIndex) => `<td>${renderInline(row[cellIndex] || '')}</td>`)
              .join('')}</tr>`
        )
        .join('')
      out.push(
        `<table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`
      )
      continue
    }

    if (/^>\s?/.test(line)) {
      flushParagraph()
      const buffer = []
      while (index < lines.length && /^>\s?/.test(lines[index])) {
        buffer.push(lines[index].replace(/^>\s?/, ''))
        index += 1
      }
      out.push(`<blockquote>${buffer.map(renderInline).join('<br>')}</blockquote>`)
      continue
    }

    if (/^\s*([-*+]|\d+\.)\s+/.test(line)) {
      flushParagraph()
      const ordered = /^\s*\d+\./.test(line)
      const items = []
      while (index < lines.length && /^\s*([-*+]|\d+\.)\s+/.test(lines[index])) {
        let content = lines[index].replace(/^\s*([-*+]|\d+\.)\s+/, '')
        content = content.replace(/^\[( |x|X)\]\s+/, (_, mark) =>
          mark.trim() ? '☑ ' : '☐ '
        )
        items.push(`<li>${renderInline(content)}</li>`)
        index += 1
      }
      const tag = ordered ? 'ol' : 'ul'
      out.push(`<${tag}>${items.join('')}</${tag}>`)
      continue
    }

    paragraph.push(line)
    index += 1
  }

  flushParagraph()
  return out.join('\n')
}

function inlineToMarkdown(node) {
  if (node.nodeType === Node.TEXT_NODE) return node.nodeValue
  if (node.nodeType !== Node.ELEMENT_NODE) return ''
  const tag = node.tagName.toLowerCase()
  const inner = () =>
    Array.from(node.childNodes).map(inlineToMarkdown).join('')
  switch (tag) {
    case 'br':
      return '\n'
    case 'strong':
    case 'b':
      return `**${inner()}**`
    case 'em':
    case 'i':
      return `*${inner()}*`
    case 'del':
    case 's':
    case 'strike':
      return `~~${inner()}~~`
    case 'code':
      return `\`${node.textContent}\``
    case 'a':
      return `[${inner()}](${node.getAttribute('href') || ''})`
    case 'img':
      return `![${node.getAttribute('alt') || ''}](${node.getAttribute('src') || ''})`
    default:
      return inner()
  }
}

function blockToMarkdown(node) {
  if (node.nodeType === Node.TEXT_NODE) return node.nodeValue.trim()
  if (node.nodeType !== Node.ELEMENT_NODE) return ''
  const tag = node.tagName.toLowerCase()

  if (/^h[1-6]$/.test(tag)) {
    const level = Number(tag[1])
    return `${'#'.repeat(level)} ${inlineToMarkdown(node).trim()}\n\n`
  }
  if (tag === 'p') return `${inlineToMarkdown(node).trim()}\n\n`
  if (tag === 'ul' || tag === 'ol') {
    const items = Array.from(node.children).map((item, itemIndex) => {
      const prefix = tag === 'ol' ? `${itemIndex + 1}.` : '-'
      return `${prefix} ${inlineToMarkdown(item).trim()}`
    })
    return `${items.join('\n')}\n\n`
  }
  if (tag === 'blockquote') {
    const body = inlineToMarkdown(node).trim()
    return `${body
      .split('\n')
      .map((line) => `> ${line}`)
      .join('\n')}\n\n`
  }
  if (tag === 'pre') {
    return `\`\`\`\n${node.textContent.replace(/\n$/, '')}\n\`\`\`\n\n`
  }
  if (tag === 'hr') return '---\n\n'
  if (tag === 'br') return '\n'
  if (tag === 'img') {
    return `![${node.getAttribute('alt') || ''}](${node.getAttribute('src') || ''})\n\n`
  }
  if (tag === 'video') {
    return `[视频](${node.getAttribute('src') || ''})\n\n`
  }
  if (tag === 'div' || tag === 'figure') {
    return `${Array.from(node.childNodes).map(blockToMarkdown).join('')}\n`
  }
  return `${inlineToMarkdown(node).trim()}\n\n`
}

export function htmlToMarkdown(html) {
  const source = String(html || '')
  if (!source.trim() || typeof DOMParser === 'undefined') return source
  const doc = new DOMParser().parseFromString(
    `<div>${source}</div>`,
    'text/html'
  )
  const root = doc.body.firstElementChild
  if (!root) return ''
  return Array.from(root.childNodes)
    .map(blockToMarkdown)
    .join('')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}
