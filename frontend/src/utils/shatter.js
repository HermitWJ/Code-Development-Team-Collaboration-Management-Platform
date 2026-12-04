/**
 * 删除时的「粉尘化」动效。
 *
 * 目标：整行/整块内容瞬间化成极细的粉尘，像沙子一样顺重力向下流走，
 * 既不是碎块向中间收缩，也不是炸开飞散。
 *
 * 实现：
 *   1. 克隆一份原内容放在原地，快速虚化、下沉、淡出（"物质正在解体"）；
 *   2. 在原位置铺一层 1–2.4px 的微粒，全部向下加速坠落，越落越淡；
 *   3. 微粒用 WAAPI 驱动（合成层动画，不占主线程），颜色取自文字与状态胶囊。
 */

const FALL = 62 // 元素下方允许流出的距离
const MAX_DUST = 900

function prefersReduced() {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** 把元素克隆进舞台；表格行要包一层同款 <table> 才能还原列宽 */
function buildContentLayer(element, rect, tableLeftOffset) {
  if (element.tagName === 'TR') {
    const table = element.closest('table')
    const node = document.createElement('table')
    node.className = table.className
    node.style.cssText = [
      'position:absolute',
      `left:${-tableLeftOffset}px`,
      'top:0',
      `width:${rect.width}px`,
      'min-width:0',
      'margin:0',
      'pointer-events:none',
    ].join(';')
    const colgroup = table.querySelector('colgroup')
    if (colgroup) node.appendChild(colgroup.cloneNode(true))
    const tbody = document.createElement('tbody')
    tbody.appendChild(element.cloneNode(true))
    node.appendChild(tbody)
    return node
  }
  const node = element.cloneNode(true)
  node.style.cssText = [
    'position:absolute',
    'left:0',
    'top:0',
    `width:${rect.width}px`,
    `height:${rect.height}px`,
    'margin:0',
    'pointer-events:none',
  ].join(';')
  return node
}

/** 取状态胶囊/徽标的颜色，做成按横向区间取色的色带 */
function collectBands(element, rect) {
  const bands = []
  element
    .querySelectorAll('.status-chip, .done-badge, .type-mark, .legend__dot, .sync-badge')
    .forEach((node) => {
      const r = node.getBoundingClientRect()
      const cs = getComputedStyle(node)
      const isDot = node.classList.contains('legend__dot')
      const color = isDot
        ? cs.backgroundColor
        : cs.color && cs.color !== 'rgba(0, 0, 0, 0)'
          ? cs.color
          : cs.backgroundColor
      if (!color) return
      bands.push({ x0: r.left - rect.left, x1: r.right - rect.left, color })
    })
  return bands
}

function buildPalette(element) {
  const cs = getComputedStyle(element)
  const read = (name, fallback) => (cs.getPropertyValue(name) || fallback).trim()
  return {
    ink3: read('--ink-3', '#62748C'),
    ink2: read('--ink-2', '#42536B'),
    line: read('--line-base', '#C6D4E6'),
    accent: read('--accent', '#0B8068'),
    blue: read('--accent-blue', '#1F5FC4'),
  }
}

function pickColor(x, palette, bands) {
  const band = bands.find((b) => x >= b.x0 && x <= b.x1)
  if (band && Math.random() < 0.72) return band.color
  const roll = Math.random()
  if (roll < 0.52) return palette.ink3
  if (roll < 0.78) return palette.ink2
  if (roll < 0.9) return palette.line
  return Math.random() < 0.6 ? palette.accent : palette.blue
}

/**
 * 对元素播一次粉尘化动效，动画结束后 resolve。
 * 元素会立即隐藏，删除失败时调用方用 restoreShatter(el) 还原。
 */
export function shatter(element) {
  return new Promise((resolve) => {
    if (!element || !element.isConnected) {
      resolve()
      return
    }
    const rect = element.getBoundingClientRect()
    if (prefersReduced() || rect.width < 8 || rect.height < 8) {
      resolve()
      return
    }

    const isRow = element.tagName === 'TR'
    const table = isRow ? element.closest('table') : null
    const tableRect = table ? table.getBoundingClientRect() : null
    const tableLeftOffset = isRow ? tableRect.left - rect.left : 0

    const stage = document.createElement('div')
    stage.className = 'shatter-stage'
    stage.style.cssText = [
      'position:fixed',
      `left:${rect.left}px`,
      `top:${rect.top}px`,
      `width:${rect.width}px`,
      `height:${rect.height + FALL}px`,
      'overflow:hidden',
      'pointer-events:none',
      'z-index:95',
    ].join(';')

    // 1) 内容层：先克隆，再隐藏原件
    const content = buildContentLayer(element, rect, tableLeftOffset)
    stage.appendChild(content)

    // 2) 粉尘层
    const palette = buildPalette(element)
    const bands = collectBands(element, rect)
    const area = rect.width * rect.height
    const count = Math.min(MAX_DUST, Math.max(220, Math.round(area / 90)))

    const animations = []
    for (let i = 0; i < count; i += 1) {
      const size = 1.2 + Math.random() * 1.4
      const x = Math.random() * rect.width
      const y = Math.random() * rect.height
      const dot = document.createElement('span')
      dot.style.cssText = [
        'position:absolute',
        `left:${x}px`,
        `top:${y}px`,
        `width:${size}px`,
        `height:${size * (1.1 + Math.random() * 0.6)}px`,
        'border-radius:1px',
        `background:${pickColor(x, palette, bands)}`,
        'opacity:0',
      ].join(';')
      stage.appendChild(dot)

      // 垂直坠落：越往下越快（关键帧偏移近似重力），全程不缩放、不向中心靠拢
      const fall = 18 + Math.random() * 46
      const drift = (Math.random() - 0.5) * 22
      const alpha = 0.45 + Math.random() * 0.4
      const delay = Math.random() * 80

      animations.push(
        dot
          .animate(
            [
              { transform: 'translate3d(0, 0, 0)', opacity: 0, offset: 0 },
              {
                transform: `translate3d(${drift * 0.2}px, ${fall * 0.16}px, 0)`,
                opacity: alpha,
                offset: 0.14,
              },
              {
                transform: `translate3d(${drift * 0.55}px, ${fall * 0.52}px, 0)`,
                opacity: alpha * 0.5,
                offset: 0.52,
              },
              {
                transform: `translate3d(${drift}px, ${fall}px, 0)`,
                opacity: 0,
                offset: 1,
              },
            ],
            {
              duration: 620 + Math.random() * 380,
              delay,
              easing: 'linear',
              fill: 'forwards',
            }
          )
          .finished.catch(() => {})
      )
    }

    // 再隐藏原件，避免克隆体继承隐藏状态
    element.classList.add('is-shattered')
    document.body.appendChild(stage)
    element.style.opacity = '0'
    element.style.pointerEvents = 'none'

    content.animate(
      [
        { opacity: 1, transform: 'translate3d(0, 0, 0)', filter: 'blur(0px)' },
        { opacity: 0, transform: 'translate3d(0, 7px, 0)', filter: 'blur(2px)' },
      ],
      { duration: 340, easing: 'cubic-bezier(0.4, 0, 0.7, 1)', fill: 'forwards' }
    )

    Promise.all(animations).then(() => {
      stage.remove()
      resolve()
    })
  })
}

/** 删除失败时把元素恢复回来 */
export function restoreShatter(element) {
  if (!element) return
  element.classList.remove('is-shattered')
  element.style.opacity = ''
  element.style.pointerEvents = ''
}
