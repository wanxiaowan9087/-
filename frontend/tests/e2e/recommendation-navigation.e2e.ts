import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

const catalog = readFileSync(new URL('../../../data/catalog/zenmop_robot_catalog.md', import.meta.url), 'utf8')
const prices = new Map(Array.from(catalog.matchAll(/产品 ID：([a-z0-9-]+)\s+- 价格：(\d+) 元/g),
  match => [match[1], Number(match[2])] as const))

const products = [
  ['x9-edge', 'X9 Edge'], ['s8-luna', 'S8 皓月'], ['s8-air', 'S8 Air'],
  ['x9-obsidian', 'X9 曜石'], ['m6-terra', 'M6 霞陶'], ['m6-mini', 'M6 Mini'],
] as const

for (const width of [1440, 390]) {
  test(`answer cards open the corresponding product, including repeat clicks at ${width}px`, async ({ page }) => {
    test.setTimeout(60000)
    await page.setViewportSize({ width, height: 900 })
    const user = { id: 'navigation-user', username: 'navigation-user', nickname: '跳转验证', avatar_url: '', role: 'user', created_at: '2026-11-27T00:00:00Z' }
    const envelope = (data: unknown) => ({ code: 'OK', message: 'success', data, request_id: 'navigation-e2e' })
    const pagination = { next_cursor: null, has_more: false }
    const viewedProducts: string[] = []
    await page.addInitScript(authUser => {
      localStorage.setItem('agent.access-token', 'navigation-token')
      localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 3600000))
      localStorage.setItem('agent.auth-user', JSON.stringify(authUser))
    }, user)
    await page.route('**/api/v1/**', async route => {
      const path = new URL(route.request().url()).pathname
      let data: unknown = { items: [], page: pagination }
      if (path.endsWith('/auth/me')) data = user
      if (path.endsWith('/sessions')) data = { items: [{ id: 'navigation-session', title: '商品跳转验证', created_at: '2026-11-27T00:00:00Z', updated_at: '2026-11-27T00:00:00Z' }], page: pagination }
      if (path.endsWith('/messages')) data = { items: [{
        id: 'navigation-answer', session_id: 'navigation-session', role: 'assistant', status: 'completed',
        content: '可参考 X9-EDGE、S8-LUNA、S8-AIR、X9-OBSIDIAN、M6-TERRA 和 M6-MINI。',
        product_recommendations: [{ product_id: 'x9-edge', image_key: 'robot-x9-edge', name: 'X9 Edge', price: 3599, highlights: [] }],
        reply_to_message_id: null, run_id: null, citations: [], created_at: '2026-11-27T00:00:00Z', updated_at: '2026-11-27T00:00:00Z',
      }], page: pagination }
      if (path.endsWith('/me/usage-events')) viewedProducts.push(route.request().postDataJSON().product_id)
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(envelope(data)) })
    })
    await page.goto('/')
    await page.getByRole('button', { name: '向小智发起智能诊断' }).click()
    for (const [id, name] of [...products, products[0], products[0]]) {
      const recommendation = page.locator('.recommendation-card').filter({ has: page.getByText(name, { exact: true }) })
      await recommendation.click()
      const dialog = page.getByRole('dialog', { name, exact: true })
      await expect(dialog).toBeVisible()
      expect(prices.size).toBe(products.length)
      await expect(dialog.locator('.robot-dialog__price')).toHaveText('¥ ' + prices.get(id)?.toLocaleString('zh-CN'))
      await expect(dialog.locator('img')).toHaveAttribute('alt', name)
      await expect.poll(() => viewedProducts.at(-1)).toBe(id)
      await dialog.getByRole('button', { name: '让小智帮我选' }).click()
      await expect(page.getByRole('textbox', { name: '消息输入' })).toBeVisible()
    }
    if (width < 768) await page.getByRole('button', { name: '打开会话列表' }).click()
    await page.getByRole('button', { name: '返回产品展厅' }).click()
    await expect(page.locator('.robot-hero')).toBeVisible()
    await expect(page.locator('.robot-dialog')).toHaveCount(0)
  })
}
