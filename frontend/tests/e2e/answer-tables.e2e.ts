import { expect, test } from '@playwright/test'

const content = 'X9-EDGE 使用说明：\n\n## 1. 型号定位\n\n| 项目 | 说明 |\n| --- | --- |\n| 型号 | X9-EDGE 曜石 Edge |\n| 参考价 | 3599 元 |\n| 适合场景 | 家具较多、墙角灰尘明显、养宠家庭 |\n\n地面杂物收纳仍是安全和清洁效果的前提。\n\n<img src=x onerror="window.untrustedExecuted=true">'

for (const width of [1440, 390]) {
  test(`manual reply renders a safe table at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const user = { id: 'table-user', username: 'table-user', nickname: '表格验证', avatar_url: '', role: 'user', created_at: '2026-11-27T00:00:00Z' }
    const envelope = (data: unknown) => ({ code: 'OK', message: 'success', data, request_id: 'table-render' })
    await page.addInitScript((authUser) => {
      localStorage.setItem('agent.access-token', 'table-render-token')
      localStorage.setItem('agent.access-token-expires-at', String(Date.now() + 3600000))
      localStorage.setItem('agent.auth-user', JSON.stringify(authUser))
    }, user)
    await page.route('**/api/v1/**', async route => {
      const path = new URL(route.request().url()).pathname
      let data: unknown = { items: [], page: { next_cursor: null, has_more: false } }
      if (path.endsWith('/auth/me')) data = user
      if (path.endsWith('/sessions')) data = { items: [{ id: 'table-session', title: '说明书表格', created_at: '2026-11-27T00:00:00Z', updated_at: '2026-11-27T00:00:00Z' }], page: { next_cursor: null, has_more: false } }
      if (path.endsWith('/messages')) data = { items: [{ id: 'table-answer', session_id: 'table-session', role: 'assistant', status: 'completed', content, reply_to_message_id: null, run_id: null, citations: [], created_at: '2026-11-27T00:00:00Z', updated_at: '2026-11-27T00:00:00Z' }], page: { next_cursor: null, has_more: false } }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(envelope(data)) })
    })
    await page.goto('/')
    await page.getByRole('button', { name: '向小智发起智能诊断' }).click()
    const answer = page.locator('.assistant-answer').first()
    await expect(answer.getByRole('heading', { name: '1. 型号定位' })).toBeVisible()
    await expect(answer.getByRole('table')).toBeVisible()
    await expect(answer.getByRole('columnheader')).toHaveCount(2)
    await expect(answer.getByRole('cell', { name: 'X9-EDGE 曜石 Edge' })).toBeVisible()
    await expect(answer).not.toContainText('##')
    await expect(answer).not.toContainText('| ---')
    await expect(answer.locator('img')).toHaveCount(0)
    expect(await page.evaluate(() => 'untrustedExecuted' in window)).toBe(false)
    expect(await answer.evaluate(element => element.scrollWidth <= element.clientWidth + 1)).toBe(true)
    await answer.screenshot({ path: test.info().outputPath(`说明书表格-${width}.png`) })
  })
}
