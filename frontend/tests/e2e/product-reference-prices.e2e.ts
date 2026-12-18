import { readFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

const productCode = readFileSync(new URL('../../src/features/chat/product-catalog.ts', import.meta.url), 'utf8')
const products = [...productCode.matchAll(/id: '([a-z0-9-]+)', referencePriceCny: (\d+)/g)]
  .map(match => ({ id: match[1], referencePriceCny: Number(match[2]) }))
const catalog = readFileSync(new URL('../../../data/catalog/zenmop_robot_catalog.md', import.meta.url), 'utf8')
const values = new Map([...catalog.matchAll(/产品 ID：([a-z0-9-]+)\s+- 价格：(\d+) 元/g)]
  .map(match => [match[1], Number(match[2])] as const))

test('all showroom reference prices match the catalog and guide', () => {
  expect(values.size).toBe(6)
  expect(products).toHaveLength(9)
  expect(new Set(products.map(item => item.id)).size).toBe(9)
  const originalValues = new Map(products.filter(item => values.has(item.id)).map(item => [item.id, item.referencePriceCny]))
  expect(originalValues).toEqual(values)
  expect(Object.fromEntries(products.filter(item => !values.has(item.id)).map(item => [item.id, item.referencePriceCny])))
    .toEqual({ 's8-echo': 699, 'x9-comb': 999, 'm6-spot': 399 })
})

for (const width of [320, 1440]) {
  test('all nine long detail pages show a labeled amount at ' + width + 'px', async ({ page }) => {
    test.setTimeout(90000)
    await page.setViewportSize({ width, height: 920 })
    const user = { id: 'price-check', username: 'price-check', nickname: '价格验证', role: 'user' }
    await page.route('**/api/v1/**', route => {
      const data = new URL(route.request().url()).pathname.endsWith('/auth/me')
        ? user : { items: [], page: { has_more: false, next_cursor: null } }
      return route.fulfill({ json: { code: 'OK', message: 'success', data, request_id: 'price-check' } })
    })
    await page.addInitScript(user => {
      localStorage.setItem('agent.access-token', 'price-check')
      localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 3_600_000))
      localStorage.setItem('agent.auth-user', JSON.stringify(user))
      const context = HTMLCanvasElement.prototype.getContext
      HTMLCanvasElement.prototype.getContext = function (...args: Parameters<typeof context>) {
        if (args[0] === 'webgl2') return null
        return Reflect.apply(context, this, args)
      } as typeof context
    }, user)
    for (const { id, referencePriceCny } of products) {
      await page.goto('/#/products/' + id)
      const price = page.locator('[data-product-page] [data-reference-price]')
      await expect(price).toHaveCount(1)
      await expect(price).toBeVisible()
      await expect(price.locator('strong')).toHaveText(referencePriceCny.toLocaleString('zh-CN') + ' 元')
      await expect(price).toContainText('建议参考价')
      await expect(price).toContainText('非实际售价')
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    }
  })
}
