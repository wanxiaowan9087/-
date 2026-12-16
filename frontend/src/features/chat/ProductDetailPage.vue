<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'
import { featureGuide, products, type RobotProduct } from './product-catalog'

const Product3DViewer = defineAsyncComponent(() => import('./Product3DViewer.vue'))
const props = defineProps<{ product: RobotProduct; fromChat: boolean }>()
const emit = defineEmits<{ back: []; consult: []; select: [id: string]; viewModel: [id: string] }>()
const series = computed(() => props.product.id.split('-')[0].toUpperCase())
const siblings = computed(() => products.filter(item => item.id.startsWith(series.value.toLowerCase() + '-')))
const mode = ref<'3d' | 'image'>('3d')
const fallback = ref(false)
let modelSeen = false

// Buying questions only. Do not infer dimensions, compatibility or service
// promises that are missing from the approved catalog.
const checks: Record<string, [string, string]> = {
  's8-luna': ['夜间清洁', '如果在家人休息时使用，除了清扫声，也要确认集尘和烘干时的声音。'],
  's8-air': ['家具底部', '量一下沙发和床底最矮处的净高，再核对机身高度。薄机身不等于一定能进。'],
  'x9-obsidian': ['基站位置', '考虑使用自动上下水前，先确认预留位置附近的水源、排水和电源条件。'],
  'x9-edge': ['复杂边角', '留意桌椅腿间的最短距离、墙角和地垫边缘，选购时逐一核对通行条件。'],
  'm6-terra': ['混合地面', '先区分哪些房间能湿拖，再按地板养护要求考虑不同区域的用水量。'],
  'm6-mini': ['小空间', '想好常放充电座的位置，量一量附近的通道，再确认能否顺利进出。'],
}

function scrollToSection(id: string) {
  const reduced = globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches
  globalThis.document.getElementById(id)?.scrollIntoView({ block: 'start', behavior: reduced ? 'instant' : 'smooth' })
}
function reportReady() {
  if (modelSeen || mode.value !== '3d') return
  modelSeen = true
  emit('viewModel', props.product.id)
}
</script>

<template>
  <main data-product-page tabindex="-1" class="product-page" aria-labelledby="product-title">
    <header>
      <div class="wrap bar">
        <button type="button" @click="emit('back')">← 返回{{ fromChat ? '对话' : '产品展厅' }}</button>
        <b>智扫通 <small>ZENMOP</small></b>
      </div>
    </header>
    <div class="wrap">
      <p class="path">扫地机器人 › {{ series }} 系列 › {{ product.id.toUpperCase() }}</p>
      <div id="product-overview" class="hero">
        <div class="gallery">
          <Product3DViewer
            v-if="mode === '3d'" :model-url="product.modelUrl" :product-name="product.name"
            :accent="product.accent" :fallback-image="product.image" @ready="reportReady" @fallback="fallback = $event"
          />
          <div v-else class="still"><img :src="product.image" :alt="product.name + ' 产品图'" /></div>
          <div v-if="!fallback" class="toggle" role="group" aria-label="产品展示方式">
            <button type="button" :aria-pressed="mode === '3d'" @click="mode = '3d'">3D 效果</button>
            <button type="button" :aria-pressed="mode === 'image'" @click="mode = 'image'">产品图</button>
          </div>
        </div>
        <article>
          <div class="code">{{ product.id.toUpperCase() }}</div>
          <h1 id="product-title">{{ product.name }}</h1>
          <h2>{{ product.subtitle }}</h2>
          <p>{{ product.description }}</p>
          <button class="learn" type="button" @click="scrollToSection('product-features')">了解每项功能怎么用 ↓</button>
          <div class="source-note">
            <strong>项目目录参考，待正式资料核实</strong>
            <span>功能与场景说明仅供选型参考，价格和适用面积尚未核实。</span>
          </div>
          <div class="actions">
            <button v-if="product.guide" type="button" class="primary" @click="scrollToSection('product-support')">使用说明 ↓</button>
            <button v-else type="button" class="primary" @click="emit('consult')">咨询这款 ↗</button>
            <button type="button" @click="scrollToSection('product-compare')">同系列对比 ↓</button>
          </div>
        </article>
      </div>
      <nav aria-label="商品详情章节">
        <button type="button" @click="scrollToSection('product-features')">功能解读</button>
        <button type="button" @click="scrollToSection('product-fit')">使用场景</button>
        <button type="button" @click="scrollToSection('product-compare')">机型对比</button>
        <button type="button" @click="scrollToSection('product-support')">{{ product.guide ? '使用与维护' : '耗材与售后' }}</button>
      </nav>
      <section id="product-features">
        <div class="code">01 / FEATURES</div><h2>这些功能能帮你做什么？</h2>
        <div class="features">
          <div v-for="(feature, i) in product.features" :key="feature" class="feature">
            <div class="code">0{{ i + 1 }}</div>
            <h3>{{ feature }}</h3>
            <p>{{ featureGuide[feature][0] }}</p>
            <p class="limit">{{ featureGuide[feature][1] }}</p>
          </div>
        </div>
      </section>
      <section id="product-fit">
        <div class="code">02 / AT HOME</div><h2>适合你家吗？</h2>
        <div class="fit">
          <dl>
            <div><dt>适用场景</dt><dd>{{ product.scene }}</dd></div>
            <div><dt>清扫区域</dt><dd>{{ product.floor }}</dd></div>
            <div><dt>清洁重点</dt><dd>{{ product.care }}</dd></div>
            <div><dt>选型参考</dt><dd>{{ product.stat }}</dd></div>
          </dl>
          <div v-if="product.guide" class="check">
            <h3>{{ product.guide.pick[0] }}</h3>
            <p>{{ product.guide.pick[1] }}</p>
          </div>
          <div v-else-if="checks[product.id]" class="check">
            <h3>选购前先看：{{ checks[product.id][0] }}</h3>
            <p>{{ checks[product.id][1] }}</p>
          </div>
        </div>
      </section>
      <section id="product-compare">
        <div class="code">03 / COMPARE</div><h2>同是 {{ series }}，怎么选？</h2>
        <div class="compare">
          <div v-for="item in siblings" :key="item.id" class="choice" :class="{ current: item.id === product.id }">
            <img :src="item.image" :alt="item.name" loading="lazy" />
            <div>
              <div class="code">{{ item.id.toUpperCase() }}</div><h3>{{ item.name }}</h3>
              <p>{{ item.subtitle }} · {{ item.stat }}</p>
              <p>{{ item.scene }}</p>
              <small v-if="item.id === product.id">当前机型</small>
              <button v-else type="button" @click="emit('select', item.id)">查看 {{ item.name }} →</button>
            </div>
          </div>
        </div>
      </section>
      <section id="product-support">
        <div class="code">04 / SUPPORT</div><h2>{{ product.guide ? '使用与维护' : '耗材与售后' }}</h2>
        <div v-if="product.guide" class="support guide-support">
          <div><h3>日常怎么用</h3><p>{{ product.guide.use }}</p></div>
          <div><h3>清洁与保养</h3><p>{{ product.guide.maintenance }}</p></div>
          <div><h3>出现安全异常时</h3><p>有焦味、异常发热、冒烟时先远离，不要触碰、拆卸或继续使用。若有烟雾或明火，离开现场并联系当地消防救援。</p></div>
        </div>
        <div v-else class="support">
          <div><h3>仅在安全时核对型号</h3><p>若有冒烟、焦味或异常过热，请先远离并停止使用，不要翻看机底，请转人工处理。安全时再核对包装或机底铭牌。</p></div>
          <div><h3>咨询时，带上这两条信息</h3><p>请说明设备的完整型号和需要确认的配件或故障现象。同系列的滤网或滚刷不一定通用。</p></div>
          <button type="button" @click="emit('consult')">去咨询 ↗</button>
        </div>
      </section>
      <footer><span>智扫通 / {{ product.id.toUpperCase() }}</span><button type="button" @click="scrollToSection('product-overview')">回到顶部 ↑</button></footer>
    </div>
  </main>
</template>

<style scoped>
.product-page { min-height: 100svh; background: #eee2d1; color: #38291e; font: 15px/1.6 var(--font-ui); outline: none; }
.wrap { width: min(1160px, 91%); margin: auto; }
header { background: #fbf4e9; color: #503929; }
.bar, footer, .actions, nav, .toggle { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.bar { height: 66px; }
.bar b { font-size: 20px; }
.bar small { color: #735740; font: bold 12px Arial; letter-spacing: .14em; }
button { border: 0; background: none; color: inherit; padding: 9px 0; white-space: nowrap; }
button:hover { text-decoration: underline; text-underline-offset: 4px; }
button:focus-visible { outline: 2px solid #795434; outline-offset: 3px; }
h1, h2, h3, p, dl, dd { margin: 0; }
.path { font-size: 13px; padding: 20px 0; color: #6b5543; }
.hero, .choice, dl, nav { background: #fffaf0; border-radius: 22px; border: 1px solid #dfc7a9; }
.hero, .fit, .compare, .support { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
.hero { grid-template-columns: 58% 42%; overflow: hidden; gap: 0; scroll-margin: 80px; }
.gallery { position: relative; display: grid; isolation: isolate; background: radial-gradient(ellipse at 50% 72%, #dfc7a9 0, #eadac4 38%, #f4eadb 78%); }
.still { position: relative; min-height: 440px; }
.still img { position: absolute; inset: 5% 8% 18%; width: 84%; height: 77%; object-fit: contain; filter: drop-shadow(0 28px 16px #432d1c52); }
.toggle { position: absolute; bottom: 18px; left: 50%; transform: translateX(-50%); gap: 4px; z-index: 2; padding: 4px; border-radius: 30px; background: #fffaf0d9; }
.toggle button { border-radius: 30px; padding: 8px 19px; font-size: 13px; }
.toggle [aria-pressed=true], .actions .primary { color: #fff8ec; background: #5a3d2a; }
article { padding: 44px 38px; align-self: center; }
.code { font: 700 12px Arial; color: #74543c; letter-spacing: .11em; }
h1 { font-size: clamp(40px, 4.8vw, 61px); line-height: 1.13; letter-spacing: -.04em; margin: 17px 0; }
h2 { font-size: 27px; margin: 5px 0 17px; }
article h2 { font-size: 21px; margin: 0 0 8px; }
article p, .choice p, .check p { color: #6b5543; line-height: 1.75; }
.learn { font-weight: 600; font-size: 14px; color: #684630; padding-top: 14px; }
.features { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(235px, 100%), 1fr)); gap: 12px; }
.feature { display: flex; flex-direction: column; padding: 20px; border-radius: 17px; border: 1px solid #dfc7a9; background: #fffaf0; }
.feature h3 { margin: 5px 0 7px; }
.feature p { color: #533d2a; font-size: 14px; line-height: 1.7; padding-bottom: 13px; }
.feature .limit { border-top: 1px solid #eadac4; margin-top: auto; padding: 11px 0 0; color: #765d49; font-size: 13px; }
.source-note { display: grid; gap: 4px; font-size: 13px; color: #684630; background: #f7eee1; padding: 12px 14px; margin: 13px 0 18px; border-left: 3px solid #9b7455; border-radius: 0 10px 10px 0; }
.source-note span { font-size: 12px; line-height: 1.6; color: #6b5543; }
.choice small { color: #765d49; font: 12px var(--font-ui); }
.actions { justify-content: flex-start; flex-wrap: wrap; margin-bottom: 10px; }
.actions button, .support button { padding: 12px 18px; background: #f4eadb; color: #503929; font-weight: 600; border-radius: 11px; font-size: 14px; }
nav { margin-top: 18px; position: sticky; top: 0; z-index: 5; justify-content: space-around; font-size: 14px; padding: 6px; border-radius: 12px; }
.wrap > section { margin-top: 34px; scroll-margin: 78px; }
dl, .check, .choice, .support { padding: 25px; border-radius: 17px; }
dl > div { display: flex; gap: 32px; padding: 9px 0; border-bottom: 1px solid #eadac4; }
dl > div:last-child { border: 0; }
dt { flex: none; color: #765d49; }
dd { font-weight: 600; }
.check { display: grid; align-content: center; background: #f7eee1; }
.check p, .support p { margin-top: 8px; }
.choice { display: flex; align-items: center; gap: 6%; }
.choice img { width: 36%; filter: drop-shadow(0 14px 10px #432d1c2c); }
.choice h3 { margin: 6px 0; }
.choice p, .choice button { font-size: 14px; }
.choice button { color: #684630; font-weight: bold; }
.choice.current { border-color: #9b7455; }
.support { grid-template-columns: 1fr 1fr auto; align-items: center; gap: 26px; background: #5a3d2a; color: #fff8ec; }
.support p { color: #f7eee1; font-size: 14px; }
@media (min-width: 1080px) {
  .compare, .guide-support { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (max-width: 1079px) {
  .guide-support { grid-template-columns: minmax(0, 1fr); }
}
footer { padding: 17px 0 26px; font-size: 13px; color: #6b5543; }
@media (max-width: 960px) {
  .hero { grid-template-columns: 53% 47%; }
  article { padding: 30px 20px; }
  .actions button { padding: 12px; }
  .choice { padding: 13px; }
}
@media (max-width: 750px) {
  .wrap { width: 92%; }
  .hero, .fit, .compare, .support { grid-template-columns: minmax(0, 1fr); }
  .fit, .compare, .support { gap: 11px; }
  .bar { height: 54px; font-size: 13px; }
  .bar b { font-size: 17px; }
  .path { padding: 14px 0; font-size: 12px; }
  .still { min-height: clamp(286px, 87vw, 430px); }
  .toggle { bottom: 9px; }
  .toggle button { padding: 7px 13px; font-size: 12px; }
  article { padding: 22px 18px; }
  article p { font-size: 14px; }
  article h2 { font-size: 18px; }
  h1 { font-size: 37px; margin: 9px 0; }
  h2 { font-size: 22px; margin-bottom: 11px; }
  .source-note { margin: 6px 0 12px; padding: 9px 11px; }
  .feature { padding: 16px; }
  .feature h3 { margin: 0 0 6px; }
  .feature .code { display: none; }
  .feature p { padding-bottom: 7px; }
  .feature .limit { padding: 7px 0 0; }
  nav { gap: 3px; padding: 3px; font-size: 12px; }
  .actions button { font-size: 13px; padding: 10px; }
  dl, .check, .choice, .support { padding: 17px; font-size: 14px; }
  .check, .support { gap: 14px; }
  .support button { justify-self: start; }
  footer { font-size: 11px; }
}
</style>
