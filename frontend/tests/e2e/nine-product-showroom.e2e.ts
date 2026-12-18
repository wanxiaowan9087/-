import { expect, test } from '@playwright/test'

const models = [
  ['s8', 's8-echo', 'S8 回声', '凸面启停键', '半月座仅充电'],
  ['x9', 'x9-comb', 'X9 梳影', '分段胶刷', '启盖和取刷须先确认对应版本的操作说明'],
  ['m6', 'm6-spot', 'M6 方糖', '方形点扫键', '底部没有主滚刷'],
] as const
const user = { id: 'showroom', username: 'showroom', nickname: '功能验证', role: 'user', avatar_url: 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22/%3E' }
const v7 = [
  ['s8-luna','S8 皓月'], ['s8-air','S8 Air'], ['x9-obsidian','X9 曜石'],
  ['x9-edge','X9 Edge'], ['m6-terra','M6 霞陶'], ['m6-mini','M6 Mini'],
] as const
const envelope = (data: unknown) => ({ code: 'OK', message: 'success', data, request_id: 'nine-showroom' })

test('all nine models share their actual series; new showcase routes do not contact support', async ({ page }) => {
  await page.addInitScript(user => {
    localStorage.setItem('agent.access-token', 'showroom-check')
    localStorage.setItem('agent.access-token-expires-at', String(Date.now()+60*60*1000))
    localStorage.setItem('agent.auth-user', JSON.stringify(user))
    const context = HTMLCanvasElement.prototype.getContext
    HTMLCanvasElement.prototype.getContext = function (...args: Parameters<typeof context>) {
      if (args[0] === 'webgl2') return null
      return Reflect.apply(context, this, args)
    } as typeof context
  }, user)
  const requests: string[] = []
  await page.route('**/api/v1/**', route => {
    const { pathname } = new URL(route.request().url())
    if (route.request().method() !== 'GET') requests.push(pathname)
    return route.fulfill({
      json: envelope(pathname.endsWith('/auth/me') ? user : { items: [], page: { has_more: false, next_cursor: null } }),
    })
  })
  await page.goto('/')
  const cards = page.locator('.robot-lineup__card')
  await expect(cards).toHaveCount(9)
  const allCodes = await cards.evaluateAll(els => els.map(el => el.textContent).join(' '))
  for (const [, name] of v7) expect(allCodes).toContain(name)

  for (const [series, sku, name, feature, maintenance] of models) {
    const group = page.locator('#series-' + series)
    await expect(group.locator('.robot-lineup__card')).toHaveCount(3)
    const card = group.getByRole('button').filter({ hasText: name })
    await card.scrollIntoViewIfNeeded()
    await card.click()
    await expect(page).toHaveURL(new RegExp('/products/' + sku + '$'))
    const details = page.locator('[data-product-page]')
    await expect(details.getByRole('heading', { name, exact: true, level: 1 })).toBeVisible()
    await expect(details).not.toContainText(/概念样机|未上市|[¥￥㎡]|平方米|保修/)
    await expect(details).toContainText('项目目录参考')
    await expect(details.getByRole('heading', { name: feature })).toBeVisible()
    await expect(details.locator('.facts > div')).toHaveCount(3)
    await expect(details.locator('.feature img')).toHaveCount(3)
    await expect(details.locator('.specs')).toContainText('设计目标')
    const photos = details.locator('.feature img, .check img')
    for (const photo of await photos.all()) {
      expect(await photo.evaluate(async (img: HTMLImageElement) => {
        img.loading = 'eager'
        await img.decode()
        return img.currentSrc
      })).toContain('/models/details/' + sku + '-')
    }
    await details.locator('.feature button').first().click()
    await expect(details.locator('.still img')).toHaveAttribute('src', (await photos.first().getAttribute('src'))!)
    await details.getByRole('button', { name: '返回产品图' }).click()
    const standIn = details.getByRole('img', { name: name + ' 产品图' })
    await expect(standIn).toHaveAttribute('src', '/models/posters/' + sku + '.png')
    expect(await standIn.evaluate((img: HTMLImageElement) => img.decode().then(() => img.naturalWidth))).toBeGreaterThan(150)
    await expect(details.locator('#product-compare .choice')).toHaveCount(3)
    await expect(details.locator('#product-compare .choice.current')).toContainText(name)
    await expect(details.getByRole('button', { name: /咨询这款|去咨询/ })).toHaveCount(0)
    await details.getByRole('button', { name: '使用说明 ↓' }).click()
    await expect(details.getByRole('heading', { name: '使用与维护' })).toBeInViewport()
    await expect(details.locator('#product-support')).toContainText(maintenance)
    const sibling = details.locator('#product-compare .choice button').first()
    await sibling.click()
    await expect(details.getByRole('button', { name: '咨询这款 ↗' })).toBeVisible()
    await expect(details.locator('#product-compare .choice')).toHaveCount(3)
    await details.getByRole('button', { name: /返回产品展厅/ }).click()
    await expect(cards).toHaveCount(9)
  }
  // The three prior models selected in comparison are measured as before.
  const legacyUsageRequests = requests.filter(path => path.endsWith('/me/usage-events'))
  expect(requests).toEqual(legacyUsageRequests)
  expect(legacyUsageRequests).toHaveLength(3)
})
