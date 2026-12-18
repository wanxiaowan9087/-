import { products, recommendationProducts } from './product-catalog'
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

export function mergeProductRecommendations(
  structured: ProductRecommendationView[],
  assistantContent: string,
): ProductRecommendationView[] {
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
export function directAnswerProduct(question: string, answer: string) {
  if (/(?:对比|比较|区别|推荐|选哪|和哪|还是|换一款|其他)/.test(question)) return
  const candidates = products.filter(({ id }) =>
    new RegExp('(?<![a-z0-9])' + id.replace('-', '[\\s_-]*') + '(?![a-z0-9-])', 'i').test(question),
  )
  if (candidates.length !== 1) return
  const [product] = candidates
  const opening = new RegExp('^[\\s>*#]*' + product.id.replace('-', '[\\s_-]*') + '(?![a-z0-9-])', 'i')
  const firstSentence = answer.trim().split(/[。！？?!\n]/, 1)[0]
  if (!opening.test(firstSentence) || !/(?:是|采用|支持|适合|主要|属于|配备|可以|能|不)/.test(firstSentence)) return
  return product
}
