import { expect, test } from '@playwright/test'
import type { Locator } from '@playwright/test'

const user = {
  id: 'showcase-user',
  username: 'showcase_user',
  nickname: '展示用户',
  avatar_url: 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E',
  role: 'user',
  created_at: '2026-08-16T00:00:00Z',
}

function envelope(data: unknown) {
  return { code: 'OK', message: 'success', data, request_id: 'showcase-e2e' }
}

async function readWebglPixels(canvas: Locator) {
  return canvas.evaluate((element: HTMLCanvasElement) => {
    const gl = element.getContext('webgl2') || element.getContext('webgl')
    if (!gl) return { colored: 0, total: 0, margin: 0 }
    const width = gl.drawingBufferWidth
    const height = gl.drawingBufferHeight
    const pixels = new Uint8Array(width * height * 4)
    gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, pixels)
    let colored = 0
    for (let index = 0; index < pixels.length; index += 16) {
      const r = pixels[index]
      const g = pixels[index + 1]
      const b = pixels[index + 2]
      if (pixels[index + 3] > 128 && (Math.max(r, g, b) - Math.min(r, g, b) > 10 || r < 205 || g < 195 || b < 185)) colored += 1
    }
    let margin = Math.min(width, height)
    for (let i = 0; i < width * height; i++) {
      if (pixels[i * 4 + 3] <= 128) continue
      const x = i % width
      const y = Math.floor(i / width)
      margin = Math.min(margin, x, width - x - 1, y, height - y - 1)
    }
    return { colored, total: pixels.length / 16, margin }
  })
}

test.beforeEach(async ({ page }) => {
  await page.addInitScript((authUser) => {
    localStorage.setItem('agent.access-token', 'showcase-token')
    localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 60 * 60 * 1000))
    localStorage.setItem('agent.auth-user', JSON.stringify(authUser))
  }, user)

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    if (url.pathname.endsWith('/auth/me')) {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(envelope(user)) })
      return
    }
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(envelope({ items: [], next_cursor: null })),
    })
  })
})

test('opening scene fills the viewport and six products form a single-column gallery', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.locator('.sidebar')).toHaveCount(0)
  await expect(page.getByRole('navigation', { name: '产品导航' }).getByRole('link')).toHaveCount(4)
  await expect(page.locator('.robot-lineup__series')).toHaveCount(3)
  await expect(page.locator('.robot-lineup__card')).toHaveCount(6)
  await expect(page.locator('.robot-hero__headline')).toContainText('让家的每一处')
  const topbar = page.locator('.topbar--showcase')
  await expect(topbar).toHaveCSS('position', 'fixed')
  const topbarBeforeScroll = await topbar.boundingBox()
  expect(topbarBeforeScroll).not.toBeNull()
  for (const [seriesName, products] of [
    ['S8 系列', ['S8 皓月', 'S8 Air']],
    ['X9 系列', ['X9 曜石', 'X9 Edge']],
    ['M6 系列', ['M6 霞陶', 'M6 Mini']],
  ] as const) {
    const series = page.locator('.robot-lineup__series').filter({ has: page.getByRole('heading', { name: seriesName }) })
    await expect(series.locator('.robot-lineup__card')).toHaveCount(2)
    for (const name of products) await expect(series.getByRole('button', { name: new RegExp(name) })).toBeVisible()
  }
  await page.screenshot({ path: test.info().outputPath('series-opening-desktop.png') })
  const opening = await page.evaluate(() => ({
    hero: document.querySelector('.robot-hero')!.getBoundingClientRect(),
    lineup: document.querySelector('.robot-lineup')!.getBoundingClientRect(),
    viewport: window.innerHeight,
  }))
  expect(opening.hero.height).toBeGreaterThanOrEqual(opening.viewport)
  expect(opening.lineup.top).toBeGreaterThanOrEqual(opening.viewport)
  await page.mouse.wheel(0, 100)
  await expect.poll(async () => page.evaluate(() => window.scrollY)).toBeGreaterThan(700)
  const topbarAfterScroll = await topbar.boundingBox()
  expect(topbarAfterScroll).not.toBeNull()
  expect(Math.abs(topbarAfterScroll!.y - topbarBeforeScroll!.y)).toBeLessThan(1)
  const positions = await page.evaluate(() => {
    const hero = document.querySelector('.robot-hero')!.getBoundingClientRect()
    const lineup = document.querySelector('.robot-lineup')!.getBoundingClientRect()
    const card = document.querySelector('.robot-lineup__card')!.getBoundingClientRect()
    const visual = document.querySelector('.robot-lineup__image')!.getBoundingClientRect()
    const details = document.querySelector('.robot-lineup__details')!.getBoundingClientRect()
    return { heroTop: hero.top, lineupTop: lineup.top, card, visual, details }
  })
  expect(positions.heroTop).toBe(0)
  expect(Math.abs(positions.lineupTop)).toBeLessThan(35)
  expect(positions.visual.x).toBeLessThan(positions.details.x)
  expect(positions.card.width).toBeGreaterThan(900)
  const imageWidth = await page.locator('.robot-lineup__card').first().locator('img').evaluate((image) => image.getBoundingClientRect().width)
  expect(imageWidth).toBeGreaterThan(positions.visual.width * 0.60)
  expect(imageWidth).toBeLessThan(positions.visual.width * 0.65)
  await page.screenshot({ path: test.info().outputPath('series-gallery-desktop.png') })
  await page.evaluate(() => window.scrollTo(0, window.innerHeight + 220))
  const cover = await page.evaluate(() => ({
    heroTop: document.querySelector('.robot-hero')!.getBoundingClientRect().top,
    topElement: document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 2)?.closest('.robot-lineup')?.id,
  }))
  expect(cover.heroTop).toBe(0)
  expect(cover.topElement).toBe('robot-lineup')
})

test('top navigation reaches its matching product series', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('navigation', { name: '产品导航' }).getByRole('link', { name: 'M6 系列' }).click()
  await expect(page).toHaveURL(/#series-m6$/)
  await expect(page.locator('#series-m6').getByRole('heading', { name: 'M6 系列' })).toBeVisible()
  const heading = await page.locator('#series-m6').getByRole('heading', { name: 'M6 系列' }).boundingBox()
  const topbar = await page.locator('.topbar--showcase').boundingBox()
  expect(heading).not.toBeNull()
  expect(topbar).not.toBeNull()
  expect(heading!.y).toBeGreaterThan(topbar!.y + topbar!.height)
})

test('reduced-motion users keep native scrolling instead of the cover snap', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/')
  await page.mouse.wheel(0, 100)
  await expect.poll(async () => page.evaluate(() => window.scrollY)).toBeGreaterThan(0)
  expect(await page.evaluate(() => window.scrollY)).toBeLessThan(500)
})

test('a small first wheel input immediately starts the cover transition', async ({ page }) => {
  await page.goto('/')
  await page.mouse.move(1100, 400)
  await page.mouse.wheel(0, 16)
  await expect.poll(() => page.evaluate(() => window.scrollY), { timeout: 300 }).toBeGreaterThan(20)
  await expect.poll(() => page.evaluate(() => Math.abs(document.getElementById('robot-lineup')!.getBoundingClientRect().top))).toBeLessThan(2)
})

test('opposite wheel input interrupts the cover transition without a late snap', async ({ page }) => {
  await page.goto('/')
  await page.mouse.move(1100, 400)
  await page.mouse.wheel(0, 100)
  await expect.poll(() => page.evaluate(() => window.scrollY), { timeout: 300 }).toBeGreaterThan(80)
  await page.mouse.wheel(0, -100)
  await page.waitForTimeout(650)
  expect(await page.evaluate(() => window.scrollY)).toBe(0)
})

test('an upward wheel at the collection entrance springs back to the opening scene', async ({ page }) => {
  await page.goto('/')
  const entrance = await page.evaluate(() => {
    const top = document.getElementById('robot-lineup')!.getBoundingClientRect().top + window.scrollY
    window.scrollTo({ top, behavior: 'instant' })
    return top
  })
  await page.mouse.move(1100, 400)
  await page.mouse.wheel(0, -16)
  await expect.poll(() => page.evaluate(() => window.scrollY), { timeout: 300 }).toBeLessThan(entrance - 20)
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(0)
})

test('upward scrolling deeper in the catalog stays native', async ({ page }) => {
  await page.goto('/')
  const start = await page.evaluate(() => {
    const top = document.getElementById('robot-lineup')!.getBoundingClientRect().top + window.scrollY + 800
    window.scrollTo({ top, behavior: 'instant' })
    return top
  })
  await page.mouse.move(1100, 400)
  await page.mouse.wheel(0, -60)
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeLessThan(start)
  await page.waitForTimeout(550)
  expect(await page.evaluate(() => window.scrollY)).toBeGreaterThan(start - 200)
})

test('a downward gesture can reverse an in-flight collapse', async ({ page }) => {
  await page.goto('/')
  const entrance = await page.evaluate(() => {
    const top = document.getElementById('robot-lineup')!.getBoundingClientRect().top + window.scrollY
    window.scrollTo({ top, behavior: 'instant' })
    return top
  })
  await page.mouse.move(1100, 400)
  await page.mouse.wheel(0, -16)
  await expect.poll(() => page.evaluate(() => window.scrollY), { timeout: 300 }).toBeLessThan(entrance - 20)
  await page.mouse.wheel(0, 16)
  await expect.poll(() => page.evaluate(() => Math.abs(document.getElementById('robot-lineup')!.getBoundingClientRect().top))).toBeLessThan(2)
})

test('line-based wheels respond and product dialogs keep their own scrolling', async ({ page }) => {
  await page.goto('/')
  await page.locator('.robot-hero').dispatchEvent('wheel', { deltaY: 1, deltaMode: 1 })
  await expect.poll(() => page.evaluate(() => window.scrollY), { timeout: 300 }).toBeGreaterThan(20)
  await expect.poll(() => page.evaluate(() => Math.abs(document.getElementById('robot-lineup')!.getBoundingClientRect().top))).toBeLessThan(2)
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }))
  await page.getByRole('button', { name: '查看 X9 曜石', exact: true }).click()
  await page.getByRole('dialog').dispatchEvent('wheel', { deltaY: 100, deltaMode: 0 })
  await page.waitForTimeout(550)
  expect(await page.evaluate(() => window.scrollY)).toBe(0)
})

test('series cards stay readable on a narrow mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.locator('.robot-lineup__series')).toHaveCount(3)
  const headline = await page.locator('.robot-hero__headline').boundingBox()
  const assistant = await page.locator('.robot-hero__assistant').boundingBox()
  expect(headline).not.toBeNull()
  expect(assistant).not.toBeNull()
  expect(assistant!.y).toBeGreaterThan(headline!.y + headline!.height + 12)
  await page.screenshot({ path: test.info().outputPath('series-opening-mobile.png') })
  await page.locator('.robot-lineup__series').last().scrollIntoViewIfNeeded()
  const widths = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth,
    content: document.documentElement.scrollWidth,
  }))
  expect(widths.content).toBeLessThanOrEqual(widths.viewport)
  await page.screenshot({ path: test.info().outputPath('series-mobile.png') })
})

test('product hover frames the robot and the 3D view renders real pixels', async ({ page }) => {
  test.setTimeout(180_000)
  await page.setViewportSize({ width: 1366, height: 860 })
  const glbRequests: string[] = []
  page.on('request', req => { if (req.url().endsWith('.glb')) glbRequests.push(req.url()) })
  const pageErrors: string[] = []
  const consoleErrors: string[] = []
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })

  await page.goto('/')
  const card = page.locator('.robot-lineup__card').filter({ hasText: 'S8 皓月' })
  await card.scrollIntoViewIfNeeded()
  await card.hover()

  const imageBox = await card.locator('.robot-lineup__image').boundingBox()
  const frame = card.locator('.robot-lineup__focus-frame')
  const frameLabel = frame.getByText('S8 皓月', { exact: true })
  await expect(frameLabel).toBeVisible()
  const frameBox = await frame.boundingBox()
  const labelBox = await frameLabel.boundingBox()
  expect(imageBox).not.toBeNull()
  expect(frameBox).not.toBeNull()
  expect(labelBox).not.toBeNull()
  expect(frameBox!.width).toBeGreaterThan(imageBox!.width * 0.72)
  expect(frameBox!.height).toBeGreaterThan(imageBox!.height * 0.62)
  expect(labelBox!.y).toBeGreaterThanOrEqual(imageBox!.y)
  expect(labelBox!.y + labelBox!.height).toBeLessThanOrEqual(imageBox!.y + imageBox!.height)
  await card.screenshot({ path: test.info().outputPath('s8-hover-frame.png') })

  const alpha = await page.evaluate(async () => {
    const response = await fetch(document.querySelector<HTMLImageElement>('.robot-lineup__card img[alt^="S8 皓月"]')!.src)
    const bitmap = await createImageBitmap(await response.blob())
    const canvas = document.createElement('canvas')
    canvas.width = bitmap.width
    canvas.height = bitmap.height
    const context = canvas.getContext('2d')!
    context.drawImage(bitmap, 0, 0)
    const corners = [[0, 0], [bitmap.width - 1, 0], [0, bitmap.height - 1], [bitmap.width - 1, bitmap.height - 1]]
    return corners.map(([x, y]) => context.getImageData(x, y, 1, 1).data[3])
  })
  expect(alpha).toEqual([0, 0, 0, 0])

  expect(glbRequests).toHaveLength(0)
  const modelResponse = page.waitForResponse(response => response.url().endsWith('/models/s8-luna.glb'))
  await card.click()
  await expect(page).toHaveURL(/#\/products\/s8-luna$/)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('.source-note')).toContainText('项目目录参考，待正式资料核实')
  await expect(page.locator('[data-product-page]')).not.toContainText(/[¥￥㎡]|平方米|以官方渠道为准/)
  await expect(page.locator('#product-features .feature')).toHaveCount(4)
  await expect(page.locator('#product-features')).toContainText('烘干不等于清洗或消毒')
  await expect(page.getByRole('button', { name: '3D 效果' })).toHaveAttribute('aria-pressed', 'true')
  const response = await modelResponse
  expect(response.status()).toBe(200)
  expect(response.headers()['content-type']).not.toContain('text/html')
  expect(Number(response.headers()['content-length'] ?? 0)).toBeGreaterThan(1_000_000)

  const stage = page.getByRole('region', { name: 'S8 皓月 3D 效果' })
  await expect(stage).toHaveAttribute('data-render-state', 'ready', { timeout: 20_000 })
  await expect(stage.getByRole('button', { name: '重置 3D 视角' })).toBeVisible()

  const pixelStats = await readWebglPixels(stage.locator('canvas'))
  expect(pixelStats.total).toBeGreaterThan(1_000)
  expect(pixelStats.colored / pixelStats.total).toBeGreaterThan(0.015)
  await stage.screenshot({ path: test.info().outputPath('s8-3d-desktop.png') })
  await page.screenshot({ path: test.info().outputPath('desktop.png'), fullPage: true })
  const canvas = stage.locator('canvas')
  const before = await readWebglPixels(canvas)
  const bounds = (await canvas.boundingBox())!
  await page.mouse.move(bounds.x + bounds.width * .42, bounds.y + bounds.height * .45)
  await page.mouse.down()
  await page.mouse.move(bounds.x + bounds.width * .68, bounds.y + bounds.height * .52, { steps: 3 })
  await page.mouse.up()
  await expect.poll(async () => (await readWebglPixels(canvas)).colored).not.toBe(before.colored)
  expect((await readWebglPixels(canvas)).margin).toBeGreaterThanOrEqual(8)
  await stage.getByRole('button', { name: '重置 3D 视角' }).click()
  await page.mouse.move(bounds.x + bounds.width * .33, bounds.y + bounds.height * .5)
  await page.mouse.down()
  await page.mouse.move(bounds.x + bounds.width * .66, bounds.y + bounds.height * .5)
  await page.mouse.up()
  expect((await readWebglPixels(canvas)).margin).toBeGreaterThanOrEqual(8)
  expect(glbRequests).toHaveLength(1)
  expect(pageErrors).toEqual([])
  expect(consoleErrors).toEqual([])
})

test('3D view remains visible on mobile', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  const card = page.locator('.robot-lineup__card').filter({ hasText: 'S8 皓月' })
  await card.scrollIntoViewIfNeeded()
  await card.click()

  const stage = page.getByRole('region', { name: 'S8 皓月 3D 效果' })
  await expect(stage).toHaveAttribute('data-render-state', 'ready', { timeout: 20_000 })
  const stageBox = await stage.boundingBox()
  expect(stageBox).not.toBeNull()
  expect(stageBox!.width).toBeLessThanOrEqual(362)
  const pixelStats = await readWebglPixels(stage.locator('canvas'))
  expect(pixelStats.colored / pixelStats.total).toBeGreaterThan(0.015)
  await stage.screenshot({ path: test.info().outputPath('s8-3d-mobile.png') })
  await page.screenshot({ path: test.info().outputPath('mobile.png'), fullPage: true })
})

test('failed GLB loading shows a product fallback instead of a blank panel', async ({ page }) => {
  await page.route('**/models/s8-luna.glb', route => route.fulfill({ status: 503, body: '' }), { times: 1 })
  await page.goto('/')
  const card = page.locator('.robot-lineup__card').filter({ hasText: 'S8 皓月' })
  await card.scrollIntoViewIfNeeded()
  await card.click()

  const stage = page.getByRole('region', { name: 'S8 皓月 3D 效果' })
  await expect(stage).toHaveAttribute('data-render-state', 'error')
  await expect(stage.getByRole('img', { name: 'S8 皓月 产品图' })).toBeVisible()
  await expect(stage.getByText('3D 模型暂时无法加载，已保留产品图作为预览。')).toBeVisible()
  await expect(page.getByRole('group', { name: '产品展示方式' })).toHaveCount(0)
  await stage.getByRole('button', { name: '重新加载' }).click()
  await expect(stage).toHaveAttribute('data-render-state', 'ready', { timeout: 20_000 })
  await expect(page.locator('.toggle [aria-pressed=true]')).toHaveCount(1)
  await expect(page.locator('.toggle [aria-pressed=true]')).toHaveText('3D 效果')
})

test('all six product models render nonblank previews', async ({ page }) => {
  test.setTimeout(300_000)
  await page.setViewportSize({ width: 1120, height: 800 })
  await page.goto('/')

  for (const productName of ['S8 皓月', 'S8 Air', 'X9 曜石', 'X9 Edge', 'M6 霞陶', 'M6 Mini']) {
    const card = page.locator('.robot-lineup__card').filter({ hasText: productName })
    await card.scrollIntoViewIfNeeded()
    await card.click()
    const stage = page.getByRole('region', { name: `${productName} 3D 效果` })
    await expect(stage).toHaveAttribute('data-render-state', 'ready', { timeout: 20_000 })
    const detail = page.locator('[data-product-page]')
    await expect(detail.locator('.source-note')).toContainText('项目目录参考，待正式资料核实')
    await expect(detail).not.toContainText(/[¥￥㎡]|平方米|以官方渠道为准/)
    const pixelStats = await readWebglPixels(stage.locator('canvas'))
    expect(pixelStats.total, `${productName} should create a WebGL drawing buffer`).toBeGreaterThan(1_000)
    expect(pixelStats.colored / pixelStats.total, `${productName} should render visible model pixels`).toBeGreaterThan(0.015)
    expect(pixelStats.margin, productName + ' should not clip the brush').toBeGreaterThanOrEqual(8)
    await page.getByRole('button', { name: /返回产品展厅/ }).click()
    await expect(page.locator('[data-product-page]')).toHaveCount(0)
  }
})

test('recommendation returns to the same transcript, scroll and unsent draft', async ({ page }) => {
  const outbound: string[] = []
  await page.addInitScript(() => {
    // Keep this route test independent of the graphics driver.
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { value: () => null })
  })
  page.on('request', request => {
    if (request.method() === 'POST' && !request.url().includes('/me/usage-events')) outbound.push(request.url())
  })
  const session = { id: 'desk-1', title: '卧室清扫对比', last_message_at: user.created_at }
  const transcript = Array.from({ length: 24 }, (_, i) => ({
    id: String(i), session_id: session.id, role: 'assistant', status: 'completed',
    content: i === 8 ? '候选是 S8-AIR。' : '已确认清扫需求，第 ' + i + ' 条。',
    created_at: user.created_at, updated_at: user.created_at, citations: [],
    product_recommendations: i === 8 ? [{ product_id: 's8-air', image_key: 'robot-s8-air', price: 1999, highlights: ['支持自动上下水'], reason: '早鸟价1234元，覆盖220平方米' }] : [],
  }))
  await page.route('**/api/v1/sessions**', route => route.fulfill({ json: envelope({
    items: route.request().url().includes('/messages') ? transcript : [session],
    page: { has_more: false, next_cursor: null },
  }) }))
  await page.goto('/')
  await page.locator('.topbar-agent-entry').click()
  const draft = page.getByLabel('消息输入')
  await expect(page.locator('.crumb')).toContainText(session.title)
  await draft.fill('原来的草稿，不要覆盖')
  const entry = page.locator('.recommendation-card').first()
  await entry.scrollIntoViewIfNeeded()
  const stage = page.locator('#agent-desk')
  await expect(entry).toContainText('项目目录参考')
  await expect(entry).toContainText('轻薄机身 · 基础扫拖')
  await expect(entry).not.toContainText(/[¥￥㎡]|平方米|早鸟价|自动上下水/)
  // Browser auto-scroll can move a partly visible card to its final click
  // position. Capture the viewport at the user's click, not before the move.
  await entry.evaluate(button => {
    button.addEventListener('click', () => {
      const desk = document.getElementById('agent-desk')!
      desk.dataset.clickTop = String(desk.scrollTop)
      desk.dataset.endAtClick = String(desk.scrollHeight - desk.clientHeight)
    }, { once: true, capture: true })
  })
  await entry.click()
  const top = Number(await stage.getAttribute('data-click-top'))
  expect(top).toBeGreaterThan(0)
  expect(top).toBeLessThan(Number(await stage.getAttribute('data-end-at-click')))
  await expect(page).toHaveURL(/#\/products\/s8-air$/)
  await expect(page.locator('[data-product-page] h1')).toHaveText('S8 Air')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /返回对话/ })).toBeVisible()
  await page.getByRole('button', { name: '同系列对比 ↓' }).click()
  await expect(page.locator('#product-compare')).toBeInViewport()
  await page.goBack()
  await expect(entry).toBeVisible()
  await expect(draft).toHaveValue('原来的草稿，不要覆盖')
  await expect.poll(async () => stage.evaluate(el => el.scrollTop)).toBe(top)
  await expect(page.locator('.crumb')).toContainText(session.title)
  await page.goForward()
  await expect(page.locator('[data-product-page] h1')).toHaveText('S8 Air')
  await page.getByRole('button', { name: /咨询这款/ }).click()
  await expect(draft).toHaveValue('原来的草稿，不要覆盖')
  await page.setViewportSize({ width: 320, height: 680 })
  const insert = page.getByRole('button', { name: '插入型号 S8-AIR' })
  await expect(insert).toBeInViewport()
  await expect(draft).toBeInViewport()
  const modelBox = (await insert.boundingBox())!
  const inputBox = (await draft.boundingBox())!
  expect(modelBox.x + modelBox.width).toBeLessThanOrEqual(320)
  expect(modelBox.y + modelBox.height).toBeLessThanOrEqual(inputBox.y)
  await insert.click()
  await expect(draft).toHaveValue('关于 S8-AIR：原来的草稿，不要覆盖')
  await expect(page.locator('.crumb')).toContainText(session.title)
  expect(outbound).toEqual([])
})

test('deep link, refresh, whitelist, no WebGL and explicit consultation', async ({ page }) => {
  const outbound: string[] = []
  const models: string[] = []
  page.on('request', req => {
    if (req.method() === 'POST' && !req.url().includes('/me/usage-events')) outbound.push(req.url())
    if (req.url().endsWith('.glb')) models.push(req.url())
  })
  await page.addInitScript(() => {
    Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { value: () => null })
  })
  await page.setViewportSize({ width: 320, height: 680 })
  await page.goto('/#/products/not-in-catalog')
  await expect(page.locator('.robot-lineup__card')).toHaveCount(9)
  await expect(page.locator('[data-product-page]')).toHaveCount(0)
  await page.goto('/#/products/m6-mini')
  await expect(page.locator('h1#product-title')).toHaveText('M6 Mini')
  await page.reload()
  await expect(page.locator('h1#product-title')).toHaveText('M6 Mini')
  await expect(page.getByRole('img', { name: 'M6 Mini 产品图' })).toBeVisible()
  await expect(page.getByText(/当前浏览器不支持 3D/)).toBeVisible()
  await expect(page.locator('.product-3d .toolbar')).toHaveCount(0)
  await expect(page.getByRole('group', { name: '产品展示方式' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: '重新加载' })).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
  await page.getByRole('button', { name: /查看 M6 霞陶/ }).click()
  await expect(page).toHaveURL(/#\/products\/m6-terra$/)
  await page.getByRole('button', { name: /咨询这款/ }).click()
  await expect(page.getByLabel('消息输入')).toHaveValue('我想了解 M6-TERRA，')
  expect(models).toHaveLength(0)
  expect(outbound).toHaveLength(0)
})

test('anonymous direct links request sign-in without fetching any product GLB', async ({ page }) => {
  const models: string[] = []
  page.on('request', req => { if (req.url().endsWith('.glb')) models.push(req.url()) })
  await page.route('https://images.unsplash.com/**', route => route.fulfill({ status: 204 }))
  await page.route('**/api/v1/auth/me', route => route.fulfill({ status: 401, json: { code: 'UNAUTHORIZED', message: 'login' } }))
  await page.goto('/#/products/x9-edge')
  await expect(page.getByRole('dialog', { name: '登录账号' })).toBeVisible()
  await expect(page.locator('[data-product-page]')).toHaveCount(0)
  await page.getByRole('button', { name: '关闭登录窗口' }).click()
  await expect(page.locator('.robot-lineup__card')).toHaveCount(9)
  expect(models).toHaveLength(0)
})
