import { expect, test, type Page } from '@playwright/test'
import type { ModelUsageDashboard } from '../../src/api/contracts'

function usageFixture(days: number): ModelUsageDashboard {
  return {
    days,
    since: new Date(Date.parse('2026-12-13T00:00:00Z') - days * 86_400_000).toISOString(),
    until: '2026-12-13T00:00:00Z',
    calls: 2, incomplete_calls: 1, input_tokens: 42, output_tokens: 0, total_tokens: 42,
    models: [
      { model: 'qwen-plus', calls: 1, incomplete_calls: 0, input_tokens: 42, output_tokens: 0, total_tokens: 42 },
      { model: 'qwen-turbo', calls: 1, incomplete_calls: 1, input_tokens: null, output_tokens: null, total_tokens: null },
    ],
  }
}

async function openDashboard(
  page: Page,
  report: (days: number) => ModelUsageDashboard | null | Promise<ModelUsageDashboard>,
) {
  await page.addInitScript(() => {
    localStorage.setItem('agent.access-token', 'demo-admin-for-test')
    localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 60_000))
    localStorage.setItem('agent.auth-user', JSON.stringify({ id: 'test', nickname: '测试管理员', role: 'admin' }))
  })
  await page.route('**/api/v1/**', async route => {
    const url = new URL(route.request().url())
    let data: unknown = { items: [], page: { has_more: false, next_cursor: null } }
    if (url.pathname.endsWith('/auth/me')) data = { id: 'test', nickname: '测试管理员', role: 'admin' }
    if (url.pathname.endsWith('/admin/model-usage')) {
      data = await report(Number(url.searchParams.get('days')))
      if (data === null) {
        await route.fulfill({ status: 503, json: { code: 'UNAVAILABLE', message: 'unavailable' } })
        return
      }
    }
    await route.fulfill({ json: { code: 'OK', message: 'success', data, request_id: 'mock-test' } })
  })
  await page.goto('/', { waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '管理台', exact: true }).click()
  await page.getByRole('button', { name: '模型用量 Token 统计' }).click()
  await expect(page.getByRole('heading', { name: '模型 Token 用量' })).toBeVisible()
}

test('admin model dashboard displays real zero, missing usage and date filters', async ({ page }) => {
  const calls: number[] = []
  await openDashboard(page, days => {
    calls.push(days)
    return usageFixture(days)
  })
  await expect(page.getByRole('row', { name: /qwen-plus/ }).getByRole('cell').nth(2)).toHaveText('0')
  await expect(page.getByRole('row', { name: /qwen-turbo/ }).getByRole('cell').nth(2)).toHaveText('—')
  const avatar = page.locator('button.avatar img').first()
  await expect.poll(() => avatar.evaluate((element: HTMLImageElement) => {
    const url = new URL(element.src)
    return element.naturalWidth > 0 && (url.origin === location.origin || url.protocol === 'data:')
  })).toBe(true)
  await expect(page.getByText('50%', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: '近 30 天' }).click()
  await expect.poll(() => calls).toEqual([7, 30])
  await expect(page.getByRole('row', { name: /qwen-plus/ })).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByRole('heading', { name: '模型 Token 用量' })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('a failed range clears stale totals and refresh can show an empty period', async ({ page }) => {
  const calls: number[] = []
  await openDashboard(page, days => {
    calls.push(days)
    if (days === 7) return usageFixture(days)
    if (calls.length === 2) return null
    return {
      ...usageFixture(days), calls: 0, incomplete_calls: 0, models: [],
      input_tokens: null, output_tokens: null, total_tokens: null,
    }
  })
  await expect(page.getByRole('row', { name: /qwen-plus/ })).toBeVisible()
  await page.getByRole('button', { name: '近 90 天' }).click()
  await expect(page.getByRole('alert')).toContainText('暂时无法读取模型用量')
  await expect(page.getByText('50%', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('row', { name: /qwen-plus/ })).toHaveCount(0)
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  await expect(page.getByText(/此时段暂无模型用量记录/)).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(calls).toEqual([7, 90, 90])
})

test('switching periods cancels an outstanding request', async ({ page }) => {
  let release!: (data: ModelUsageDashboard) => void
  const pending = new Promise<ModelUsageDashboard>(resolve => { release = resolve })
  const calls: number[] = []
  await openDashboard(page, days => {
    calls.push(days)
    return days === 7 ? pending : usageFixture(days)
  })
  await expect.poll(() => calls).toEqual([7])
  await expect(page.getByText('正在读取模型用量…')).toBeVisible()
  const cancelled = page.waitForEvent('requestfailed', request => request.url().endsWith('model-usage?days=7'))
  try {
    await page.getByRole('button', { name: '近 30 天' }).click()
    await cancelled
    await expect(page.getByRole('row', { name: /qwen-plus/ })).toBeVisible()
    expect(calls).toEqual([7, 30])
    await expect(page.getByRole('alert')).toHaveCount(0)
  } finally {
    release(usageFixture(7))
  }
})
