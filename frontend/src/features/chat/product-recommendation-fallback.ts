import { products, recommendationProducts } from './product-catalog'
import { resolveChatModelReference } from './chat-model-reference'
import type { ProductRecommendationView } from '../../stores/chat'

export interface ProductPresentation {
  name: string
  subtitle: string
  imageKey: string
  modelPattern: RegExp
}

// Keep names and shopping copy consistent between the recommendation,
// showroom, comparison table and product page. Only catalog IDs are accepted.
export const productPresentations: Record<string, ProductPresentation> = Object.fromEntries(
  recommendationProducts.map(({ id, name, subtitle }) => [id, {
    name,
    subtitle,
    imageKey: 'robot-' + id,
    modelPattern: new RegExp(id.replace('-', '[\\s_-]*') + '(?![a-z0-9])', 'i'),
  }]),
)

// Historical payloads may predate a catalog correction. They can suggest
// which ID to show, but must not supply product claims, prices or media.
export function catalogRecommendationCards(recommendations: ProductRecommendationView[]) {
  const seen = new Set<string>()
  return recommendations.flatMap(({ productId, imageKey }) => {
    const item = recommendationProducts.find(product => product.id === productId)
    if (!item || seen.has(productId)) return []
    const expected = productPresentations[productId].imageKey
    if (imageKey !== null && imageKey !== expected) return []
    seen.add(productId)
    return [{
      productId,
      imageKey: expected,
      image: item.image,
      name: item.name,
      subtitle: item.subtitle,
      features: item.features.slice(0, 2),
    }]
  })
}

const isComparisonOrSelection = (question: string) =>
  /对比|比较|区别|推荐|选哪|和哪|还是|换一款|其他/.test(question)

function knownSkuIds(text: string) {
  const normalized = text.normalize('NFKC').replace(/[‐‑‒–−]/gu, '-')
  return products.filter(({ id }) =>
    new RegExp('(?<![a-z0-9])' + id.replace('-', '[\\s_-]*') + '(?![a-z0-9-])', 'i').test(normalized),
  )
}

export function mergeProductRecommendations(
  structured: ProductRecommendationView[],
  assistantContent: string,
  question = '',
): ProductRecommendationView[] {
  // The deterministic design-list response carries no purchase recommendation.
  // Match its exact heading before model names stream, and on historical reload.
  if (/^(?:智扫通|(?:S8|X9|M6) 系列)展厅设计目录共有 [0-9]+ 款扫地机器人：/u.test(assistantContent.trimStart())) return []
  // A failed scoped introduction cannot become an unrelated recommendation.
  if (!isComparisonOrSelection(question) && resolveChatModelReference(question)) return []
  const merged = [...structured]
  const seen = new Set(structured.map(item => item.productId))
  const inferred = Object.entries(productPresentations)
    .flatMap(([productId, presentation]) => {
      const match = presentation.modelPattern.exec(assistantContent)
      return match && !seen.has(productId)
        ? [{ productId, presentation, index: match.index }]
        : []
    })
    .sort((left, right) => left.index - right.index)

  for (const { productId, presentation } of inferred) {
    merged.push({
      productId,
      imageKey: presentation.imageKey,
      imageUrl: null,
      name: presentation.name,
      price: null,
      highlights: [],
      reason: null,
      score: null,
    })
  }
  return merged
}


// A direct answer card is presentation, not a recommendation. Reject an
// incidental reference in a follow-up question and keep comparison turns separate.
export function directAnswerProduct(question: string, answer: string, citationTitles: readonly string[] = []) {
  if (isComparisonOrSelection(question)) return
  const candidates = knownSkuIds(question)
  if (candidates.length > 1) return
  const product = candidates[0] ?? resolveChatModelReference(question)
  if (!product) return
  const skuTitles = citationTitles.map(knownSkuIds).filter(identities => identities.length > 0)
  // A generic reference does not identify another SKU. If model-specific
  // references exist, at least one must uniquely name this answer's model.
  if (skuTitles.length && !skuTitles.some(ids => ids.length === 1 && ids[0].id === product.id)) return
  const model = product.id.replace('-', '[\\s_-]*')
  const nickname = product.guide ? product.name.split(/\s+/).at(-1) : undefined
  const opening = new RegExp('^[\\s>*#]*(?:' + model + (nickname ? '|' + nickname : '') + ')(?![a-z0-9-])', 'i')
  const firstSentence = answer.normalize('NFKC').replace(/[‐‑‒–−]/gu, '-').trim().split(/[。！？?!\n]/, 1)[0]
  // If the answer itself uses only a nickname, require robot-specific
  // wording; ordinary objects such as edible sugar cubes are not products.
  const canonicalOpening = new RegExp('^[\\s>*#]*' + model + '(?![a-z0-9-])', 'i')
  if (!canonicalOpening.test(firstSentence) && !/机器人|扫地|干扫|点扫|清扫|滚刷|充电|回座|机身|尘盒/u.test(firstSentence)) return
  if (!opening.test(firstSentence) || !/(?:是|采用|支持|适合|主要|属于|配备|可以|能|不)/.test(firstSentence)
    || /(?:资料不足|无法确认|没有可靠|不能确认)/.test(firstSentence)) return
  return product
}
