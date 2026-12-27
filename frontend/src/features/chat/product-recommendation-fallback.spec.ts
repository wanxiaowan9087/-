import { describe, expect, it } from 'vitest'
import { featureGuide, products } from './product-catalog'
import { robotModels } from './robotModels'
import { directAnswerProduct, catalogRecommendationCards, mergeProductRecommendations, productPresentations } from './product-recommendation-fallback'

describe('mergeProductRecommendations', () => {
  it('hydrates historical answers that named canonical model codes before cards were persisted', () => {
    const answer = '推荐 M6-MINI 小径、S8-AIR 轻羽、S8-LUNA 皓月和 M6-TERRA 霞陶。'

    expect(mergeProductRecommendations([], answer).map(item => [item.productId, item.imageKey])).toEqual([
      ['m6-mini', 'robot-m6-mini'],
      ['s8-air', 'robot-s8-air'],
      ['s8-luna', 'robot-s8-luna'],
      ['m6-terra', 'robot-m6-terra'],
    ])
  })

  it('keeps structured MCP cards authoritative and does not duplicate them', () => {
    const structured = [{
      productId: 's8-luna',
      imageKey: 'robot-s8-luna',
      imageUrl: null,
      name: 'S8 皓月',
      price: 2999,
      highlights: ['静音运行'],
      reason: '适合夜间清洁',
      score: 0.9,
    }]

    const merged = mergeProductRecommendations(structured, '推荐 S8-LUNA 皓月。')

    expect(merged).toEqual(structured)
  })

  it('does not infer a card from an ambiguous nickname without a model code', () => {
    expect(mergeProductRecommendations([], '我喜欢皓月这个名字。')).toEqual([])
  })
})

describe('product catalog consistency', () => {
  it('uses one canonical name, subtitle and dedicated GLB for each of the six models', () => {
    expect(products).toHaveLength(9)
    expect(new Set(products.map(p => p.modelUrl)).size).toBe(9)
    for (const product of products.filter(item => !item.guide)) {
      const { id, name, subtitle, modelUrl } = product
      expect(productPresentations[id]).toMatchObject({ name, subtitle, imageKey: 'robot-' + id })
      expect(product).not.toHaveProperty('price')
      expect([product.stat, product.description].join(' ')).not.toMatch(/[¥￥㎡]|平方米/)
      expect(modelUrl).toBe(robotModels[id])
      for (const feature of product.features) {
        const [use, limit] = featureGuide[feature]
        expect(use.length).toBeGreaterThan(4)
        expect(limit.length).toBeGreaterThan(4)
      }
      expect(modelUrl).toBe('/models/' + id + '.glb')
      expect(mergeProductRecommendations([], id.toUpperCase()).map(item => item.productId)).toEqual([id])
    }
    expect(Object.keys(productPresentations)).toHaveLength(6)
    for (const product of products.filter(item => item.guide)) {
      expect(productPresentations[product.id]).toBeUndefined()
      expect(product.image).toBe('/models/posters/' + product.id + '.png')
      expect(product.modelUrl).toBe('/models/' + product.id + '.glb')
      expect(product.guide?.use).toBeTruthy()
      expect(product.guide?.maintenance).toBeTruthy()
      expect(product.features.every(feature => featureGuide[feature])).toBe(true)
    }
    expect(productPresentations['m6-mini'].subtitle).toBe('公寓轻巧扫拖')
    expect(mergeProductRecommendations([], 'S8-ECHO X9-COMB M6-SPOT')).toEqual([])
  })
})

describe('catalogRecommendationCards', () => {
  const incoming = {
    productId: 'x9-edge', imageKey: 'robot-x9-edge', imageUrl: 'https://invalid.example/image.png',
    name: '切勿透传', price: 1234, highlights: ['毫米级避障', '支持自动上下水'],
    reason: '早鸟价1234元，覆盖220平方米', score: 0.98,
  }

  it('uses only the approved catalog presentation without mutating historical or SSE data', () => {
    const cards = catalogRecommendationCards([incoming, incoming])
    expect(cards).toEqual([{
      productId: 'x9-edge', imageKey: 'robot-x9-edge', name: 'X9 Edge',
      image: products.find(p => p.id === 'x9-edge')!.image, subtitle: '边角强化清洁',
      features: ['贴边清洁', '障碍物避让'],
    }])
    expect(incoming.reason).toBe('早鸟价1234元，覆盖220平方米')
  })

  it('drops wrong image keys, unknown and concept IDs but accepts a missing image key', () => {
    expect(catalogRecommendationCards([
      { ...incoming, imageKey: 'robot-m6-mini' },
      { ...incoming, productId: 'constructor', imageKey: null },
      ...['s8-echo', 'x9-comb', 'm6-spot'].map(productId => ({ ...incoming, productId, imageKey: 'robot-' + productId })),
    ])).toEqual([])
    expect(catalogRecommendationCards([{ ...incoming, imageKey: null }])).toHaveLength(1)
  })
})


describe('directAnswerProduct', () => {
  it('maps a bare or series-prefixed Fangtang intro to the model answered', () => {
    for (const question of ['介绍一下方糖', '介绍一下m6方糖']) {
      expect(directAnswerProduct(question, '**M6-SPOT（方糖）** 是一款局部干扫机器人。'))
        .toMatchObject({ id: 'm6-spot', image: '/models/posters/m6-spot.png' })
      expect(directAnswerProduct(question, '方糖主要用于局部干扫。')).toMatchObject({ id: 'm6-spot' })
      expect(directAnswerProduct(question, 'M6-SPOT 的资料不足，无法确认。')).toBeUndefined()
      expect(directAnswerProduct(question, 'X9-COMB 是一款干扫机器人。')).toBeUndefined()
      expect(directAnswerProduct(question, '方糖主要由白砂糖制成。')).toBeUndefined()
    }
  })

  it('anchors a direct COMB answer to its own trusted asset instead of a compare offer', () => {
    expect(directAnswerProduct('X9-COMB呢', 'X9-COMB（梳影）是一款干扫机器人。还是想对比它和 X9-EDGE 吗？'))
      .toMatchObject({ id: 'x9-comb', image: '/models/posters/x9-comb.png', modelUrl: '/models/x9-comb.glb' })
  })

  it('does not turn comparison, recommendation or an unrelated answer into a direct card', () => {
    const answer = 'X9-COMB（梳影）是一款干扫机器人。'
    expect(directAnswerProduct('对比 X9-COMB 和 X9-EDGE', answer)).toBeUndefined()
    expect(directAnswerProduct('推荐 X9-COMB 还是别的？', answer)).toBeUndefined()
    expect(directAnswerProduct('X9-COMB 呢', '想了解 X9-COMB 吗？')).toBeUndefined()
  })
})


describe('scoped card evidence consistency', () => {
  const question = '介绍一下梳影'
  const answer = 'X9-COMB 是一款干扫机器人。'

  it.each([
    [[], true],
    [['通用维护说明'], true],
    [['X9-COMB 使用说明'], true],
    [['X9-EDGE 使用说明', 'X9-COMB 使用说明'], true],
    [['X9-EDGE 使用说明', '通用维护说明'], false],
    [['X9-COMB 和 X9-EDGE 对比'], false],
  ] as const)('validates citation model identities for %j', (titles, shown) => {
    expect(Boolean(directAnswerProduct(question, answer, titles))).toBe(shown)
  })

  it('prevents a wrong legacy fallback but preserves comparison intent', () => {
    const other = 'X9-EDGE 是一款扫地机器人。'
    expect(mergeProductRecommendations([], other, question)).toEqual([])
    expect(mergeProductRecommendations([], other, '对比 X9-COMB 和 X9-EDGE').map(item => item.productId)).toEqual(['x9-edge'])
    expect(mergeProductRecommendations([], other, '推荐一款扫地机器人').map(item => item.productId)).toEqual(['x9-edge'])
  })
})


describe('display inventory is not a purchase recommendation', () => {
  it('suppresses both inferred and historical purchase cards for a deterministic design list', () => {
    const answer = '智扫通展厅设计目录共有 9 款扫地机器人：\n1. S8-LUNA'
    const selected = mergeProductRecommendations([], 'S8-LUNA', '推荐一款扫地机器人')
    expect(selected).toHaveLength(1)
    expect(mergeProductRecommendations(selected, answer, '你们家有多少产品？')).toEqual([])
    expect(mergeProductRecommendations([], 'X9 系列展厅设计目录共有 3 款扫地机器人：\n1. X9-EDGE')).toEqual([])
    expect(mergeProductRecommendations(selected, '我根据需求推荐 S8-LUNA', '推荐一款扫地机器人')).toEqual(selected)
  })
})
