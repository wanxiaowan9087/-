import { describe, expect, it } from 'vitest'
import { resolveChatModelReference } from './chat-model-reference'

describe('neutral model reference from a user question', () => {
  it.each([
    ['介绍一下方糖', 'm6-spot'],
    ['请介绍一下梳影扫地机器人。', 'x9-comb'],
    ['S8-ECHO 的按键怎么用？', 's8-echo'],
    ['S8 回声如何回座？', 's8-echo'],
    ['x9‑comb 的刷端盖在哪？', 'x9-comb'],
    ['Ｘ９　梳影能扫长头发吗？', 'x9-comb'],
    ['M6-SPOT（方糖）能扫餐桌下吗？', 'm6-spot'],
    ['M6 方糖的方键和 M6-SPOT 是同一款吗？', 'm6-spot'],
  ])('pins the verified catalog image for %s', (text, id) => {
    expect(resolveChatModelReference(text)).toMatchObject({ id, image: '/models/posters/' + id + '.png' })
  })

  it.each([
    '', '这款呢？', '回声有点大', '买方糖', '介绍一下咖啡方糖', '介绍一下方糖和梳影', '看 X9 系列', 'M6-mini', 'S8-ECHO-PLUS',
    'xS8-ECHO', 'S8-ECHO85', '型号 X9梳影2', 'S8 回声 和 X9 梳影', 'S8-ECHO 对比 S8-LUNA',
    'M6-SPOT 和 X9-OBSIDIAN', 'M6-SPOT 或者 M6-Revo', 'M6-S P O T',
    'X9 梳影和 M6 Mini', 'M6 方糖和 M6 霞陶',
  ])('does not attach an ambiguous or unrelated model to %s', text => {
    expect(resolveChatModelReference(text)).toBeNull()
  })
})
