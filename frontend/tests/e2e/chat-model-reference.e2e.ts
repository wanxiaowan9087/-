import { expect, test } from '@playwright/test'

const catalog = [
  ['s8-echo', 'S8 回声', 'S8-ECHO 怎么开扫？'],
  ['x9-comb', 'X9 梳影', 'X9 梳影的滚刷在哪？'],
  ['m6-spot', 'M6 方糖', 'M6-SPOT 能点扫吗？'],
] as const
const at = '2026-12-16T02:00:00Z'
const user = { id: 'viewer', username: 'viewer', nickname: '验证用户', role: 'user', created_at: at }
const session = { id: 'reference-1', title: '三款图文验证', last_message_at: at }
const transcript = [
  ...catalog.map(([, , content]) => ({ content, role: 'user' })),
  { content: 'M6-SPOT 和 M6-MINI 怎么区分？', role: 'user' },
  { content: '用户又提到了 S8-AIR。', role: 'user' },
  { content: '这里不是购买推荐，不附上新机：S8-ECHO。', role: 'assistant' },
  { content: '另一款是 S8-AIR。', role: 'assistant' },
].map((item, i) => ({ ...item, id: String(i), session_id: session.id, status: 'completed', citations: [], created_at: at, updated_at: at }))
const envelope = (data: unknown) => ({ code: 'OK', message: 'success', data, request_id: 'model-reference' })

for (const width of [320, 1366]) {
  test('neutral model reference stays on its own user turn at ' + width, async ({ page }) => {
    await page.setViewportSize({ width, height: 820 })
    const writes: string[] = []
    await page.addInitScript(user => {
      localStorage.setItem('agent.access-token', 'catalog-check')
      localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 3600000))
      localStorage.setItem('agent.auth-user', JSON.stringify(user))
      Object.defineProperty(HTMLCanvasElement.prototype, 'getContext', { value: () => null })
    }, user)
    await page.route('**/api/v1/**', route => {
      const url = new URL(route.request().url())
      if (route.request().method() !== 'GET') writes.push(url.pathname)
      if (url.pathname.endsWith('/auth/me')) return route.fulfill({json: envelope(user)})
      return route.fulfill({json: envelope({
        items: url.pathname.endsWith('/messages') ? transcript : url.pathname.endsWith('/sessions') ? [session] : [],
        page: { has_more: false, next_cursor: null },
      })})
    })

    await page.goto('/')
    await page.locator('.topbar-agent-entry').click()
    await expect(page.locator('.crumb')).toContainText(session.title)
    await expect(page.locator('[data-model-reference]')).toHaveCount(3)
    await expect(page.locator('.agent [data-model-reference]')).toHaveCount(0)
    await expect(page.locator('.customer .recommendation-card')).toHaveCount(0)
    await expect(page.locator('.recommendation-card')).toHaveCount(1)
    await expect(page.locator('.recommendation-card')).toHaveAttribute('data-image-key', 'robot-s8-air')

    const draft = page.getByLabel('消息输入')
    await draft.fill('原来的草稿，不要发送')
    for (const [id, name, question] of catalog) {
      const card = page.locator('.customer').filter({ hasText: question })
        .getByRole('button', { name: '查看 ' + name + ' 的展厅资料' })
      await expect(card.locator('img')).toHaveAttribute('src', '/models/posters/' + id + '.png')
      await card.scrollIntoViewIfNeeded()
      await expect.poll(() => card.locator('img').evaluate((element: HTMLImageElement) => element.naturalWidth)).toBeGreaterThan(100)
      const cardBox = await card.boundingBox()
      expect(cardBox!.x).toBeGreaterThanOrEqual(0)
      expect(cardBox!.x + cardBox!.width).toBeLessThanOrEqual(width)
      await card.click()
      await expect(page).toHaveURL(new RegExp('/products/' + id + '$'))
      await expect(page.getByRole('heading', { level: 1, name, exact: true })).toBeVisible()
      await page.goBack()
      await expect(draft).toHaveValue('原来的草稿，不要发送')
      await expect(card).toBeFocused()
    }
    expect(writes).toEqual([])
  })
}

test('newly submitted model has a neutral card even when the answer has no evidence', async ({ page }) => {
  let release!: () => void
  const pending = new Promise<void>(resolve => { release = resolve })
  await page.addInitScript(user => {
    localStorage.setItem('agent.access-token', 'catalog-check')
    localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 3600000))
    localStorage.setItem('agent.auth-user', JSON.stringify(user))
  }, user)
  await page.route('**/api/v1/**', async route => {
    const p = new URL(route.request().url()).pathname
    if (p.endsWith('/auth/me')) return route.fulfill({ json: envelope(user) })
    if (p.endsWith('/chat/stream')) {
      await pending
      return route.fulfill({ contentType: 'text/event-stream', body: [
        { event_type: 'meta', payload: { user_message_id: 'submitted-1' } },
        { event_type: 'delta', payload: { content: '现有资料不足，无法确认。' } },
        { event_type: 'done', payload: { outcome: 'completed' } },
      ].map((event, i) => 'data: ' + JSON.stringify({ ...event, run_id: 'offline-1', sequence: i + 1 }) + '\n\n').join('') })
    }
    return route.fulfill({ json: envelope({
      items: p.endsWith('/sessions') ? [session] : [],
      page: { has_more: false, next_cursor: null },
    }) })
  })
  await page.goto('/')
  await page.locator('.topbar-agent-entry').click()
  await expect(page.locator('.crumb')).toContainText(session.title)
  await page.getByLabel('消息输入').fill('X9-COMB 的维护从哪里看？')
  await page.locator('form.composer .send').click()
  try {
    await expect(page.locator('.customer [data-model-reference]')).toHaveAttribute('data-model-reference', 'x9-comb')
    await expect(page.locator('.recommendation-card')).toHaveCount(0)
  } finally {
    release()
  }
  await expect(page.locator('.agent')).toContainText('现有资料不足，无法确认。')
  await expect(page.locator('.agent [data-model-reference]')).toHaveCount(0)
})
