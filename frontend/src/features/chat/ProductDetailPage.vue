<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, ref } from 'vue'
import { products, type RobotProduct } from './product-catalog'
import { productStory } from './product-story'

const Product3DViewer = defineAsyncComponent(() => import('./Product3DViewer.vue'))
const props = defineProps<{ product: RobotProduct; fromChat: boolean }>()
const emit = defineEmits<{ back: []; consult: []; select: [id: string]; viewModel: [id: string] }>()
const sku = computed(() => props.product.id.toUpperCase())
const series = computed(() => sku.value.split('-')[0])
const priceNumber = new Intl.NumberFormat('zh-CN')
const referencePrice = computed(() => priceNumber.format(props.product.referencePriceCny))
const story = computed(() => productStory(props.product))
const siblings = computed(() => [props.product, ...products.filter(item =>
  item.id !== props.product.id && item.id.startsWith(series.value.toLowerCase() + '-'))])
const view = ref<'3d' | 'top' | 'bottom'>('3d')
const views = [['3d', '3D 效果'], ['top', '俯视'], ['bottom', '机底']] as const
const still = ref<{ image: string; alt: string } | null>(null)
const fallback = ref(false)
let modelSeen = false

function scrollToSection(id: string) {
  const reduced = globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches
  globalThis.document.getElementById(id)?.scrollIntoView({ block: 'start', behavior: reduced ? 'instant' : 'smooth' })
}
function reportReady() {
  if (modelSeen) return
  modelSeen = true
  emit('viewModel', props.product.id)
}
function setView(next: typeof view.value) {
  still.value = null
  view.value = next
}
function showDetail(image: string, alt: string) {
  still.value = { image, alt }
  void nextTick(() => {
    globalThis.document.getElementById('product-overview')?.focus({ preventScroll: true })
    scrollToSection('product-overview')
  })
}
function showBottom() {
  if (fallback.value) return showDetail(story.value.bottom, '机底')
  setView('bottom')
  scrollToSection('product-overview')
}
</script>

<template>
  <main data-product-page tabindex="-1" class="product-page" aria-labelledby="product-title">
    <header id="product-top">
      <div class="wrap bar">
        <b>
          <svg width="28" height="28" viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2.6" aria-hidden="true">
            <circle cx="16" cy="16" r="13"/><path d="M10 10H22L10 22H22" stroke-linejoin="round"/><circle cx="23" cy="7" r="3" fill="currentColor" stroke="none"/>
          </svg>
          智扫通 <small>ZENMOP</small>
        </b>
        <button type="button" @click="emit('back')">← 返回{{ fromChat ? '对话' : '产品展厅' }}</button>
      </div>
    </header>
    <div class="wrap">
      <p class="path">扫地机器人 <span>›</span> {{ series }} 系列 <span>›</span> {{ product.name.slice(3) }} {{ sku }}</p>
      <div id="product-overview" tabindex="-1" class="hero">
        <div class="gallery">
          <Product3DViewer v-show="!still" :model-url="product.modelUrl" :product-name="product.name"
            :accent="product.accent" :fallback-image="product.image" :view="view"
            @home="setView('3d')" @ready="reportReady" @fallback="fallback = $event" />
          <div v-if="still" class="still">
            <img :src="still.image" :alt="product.name + ' ' + still.alt" />
            <b>{{ still.alt }}</b>
          </div>
          <div v-if="!fallback || still" class="toggle" role="group" aria-label="产品展示方式">
            <template v-if="!fallback">
              <button v-for="[id, name] in views" :key="id" type="button" :aria-pressed="!still && id === view" @click="setView(id)">{{ name }}</button>
              <button v-if="product.guide" type="button" :aria-pressed="still?.image === story.cards[1].image" @click="still = story.cards[1]">{{ series === 'S8' ? '尘盒' : series === 'X9' ? '胶刷' : '握槽' }}</button>
              <button v-if="product.guide" type="button" :aria-pressed="still?.image === story.cards[2].image" @click="still = story.cards[2]">充电座</button>
              <button v-else type="button" :aria-pressed="still?.image === product.image" @click="still = { image: product.image, alt: '产品图' }">产品图</button>
            </template>
            <button v-else type="button" @click="still = null">返回产品图</button>
          </div>
        </div>
        <article>
          <div class="model"><b>{{ sku }}</b><h1 id="product-title"><span class="prefix">{{ series + ' ' }}</span>{{ product.name.slice(3) }}</h1></div>
          <p class="headline">{{ story.headline[0] }}<br />{{ story.headline[1] }}<span>。</span></p>
          <h2>{{ product.id === 's8-echo' ? '给硬质地面日常干扫的家用扫地机' : product.subtitle }}</h2>
          <p>{{ product.description }}</p>
          <div class="reference-price" data-reference-price>
            <span>建议参考价</span>
            <strong>{{ referencePrice }} <small>元</small></strong>
            <small class="price-note">项目定价参考，非实际售价</small>
          </div>
          <dl class="facts"><div v-for="[key,value] in story.facts" :key="key"><dt>{{ key }}</dt><dd>{{ value }}</dd></div></dl>
          <div class="actions">
            <button v-if="product.guide" type="button" class="primary" @click="scrollToSection('product-support')">使用说明 ↓</button>
            <button v-else type="button" class="primary" @click="emit('consult')">咨询这款 ↗</button>
            <button v-if="product.guide" type="button" @click="scrollToSection('product-features')">看功能与限制 ↓</button>
            <button v-else type="button" @click="scrollToSection('product-compare')">同系列对比 ↓</button>
          </div>
          <p class="source-note">项目目录参考，待正式资料核实。{{ story.limit }}</p>
        </article>
      </div>
      <nav aria-label="商品详情章节">
        <button type="button" @click="scrollToSection('product-features')">功能与限制</button>
        <button type="button" @click="scrollToSection('product-fit')">结构规格</button>
        <button type="button" @click="scrollToSection('product-compare')">机型对比</button>
        <button type="button" @click="scrollToSection('product-support')">{{ product.guide ? '使用与维护' : '耗材与售后' }}</button>
      </nav>
      <section id="product-features">
        <div class="code">01 / WHAT IT DOES</div><h2>{{ story.topic }}</h2>
        <div class="features">
          <div v-for="card in story.cards" :key="card.title" class="feature">
            <img :src="card.image" :alt="sku + ' ' + card.alt" loading="lazy" />
            <h3>{{ card.title }}</h3>
            <p>{{ card.text }}{{ card.limit }}</p>
            <button type="button" @click="showDetail(card.image, card.alt)">看{{ card.alt }} ↗</button>
          </div>
        </div>
        <div class="limits">
          <div><h3>能做什么</h3><p>{{ product.subtitle }}，适合{{ product.scene }}。</p></div>
          <div><h3>使用限制</h3><p>{{ story.limit }}</p></div>
          <div><h3>还要确认</h3><p>{{ story.check }}</p></div>
        </div>
      </section>
      <section id="product-fit">
        <div class="code">02 / DIMENSIONS</div><h2>看懂机底，也看放不放得下</h2>
        <div class="fit">
          <div class="check">
            <img :src="story.bottom" :alt="sku + ' 机底外观'" loading="lazy" />
            <h3>机底铭牌怎么看？</h3>
            <p>安全关机并停稳后，核对包装或机底铭牌上的完整型号 {{ sku }}。只看 {{ series }} 系列，容易把不同机型的配件混在一起。</p>
            <button type="button" @click="showBottom">{{ fallback ? '查看机底图' : '在 3D 中查看机底' }} ↗</button>
          </div>
          <div class="specs">
            <h3>{{ story.dimensions ? '参考尺寸与部件' : '选型与摆放参考' }}</h3>
            <dl v-if="story.dimensions">
              <div v-for="[key, value] in story.dimensions" :key="key"><dt>{{ key }}</dt><dd>{{ value }}</dd></div>
              <div><dt>续航、噪声</dt><dd>尚无实测数据</dd></div>
            </dl>
            <dl v-else>
              <div><dt>适用场景</dt><dd>{{ product.scene }}</dd></div>
              <div><dt>清扫区域</dt><dd>{{ product.floor }}</dd></div>
              <div><dt>清洁重点</dt><dd>{{ product.care }}</dd></div>
              <div><dt>主机尺寸</dt><dd>待核实，请勿按外观图估算</dd></div>
            </dl>
            <p v-if="story.dimensions">以上为设计目标，不是实测值。请另留转弯和开盖空间。</p>
          </div>
        </div>
      </section>
      <section id="product-compare">
        <div class="code">03 / COMPARISON</div>
        <h2>同是 {{ series }}，家里更需要哪一款？</h2>
        <div class="compare">
          <table>
            <thead><tr><th>完整型号</th><th>关注点</th><th>适合场景</th></tr></thead>
            <tbody>
              <tr v-for="item in siblings" :key="item.id" class="choice" :class="{ current: item.id === product.id }">
                <th scope="row">
                  <span v-if="item.id === product.id" aria-current="true">{{ item.id.toUpperCase() }} <span class="name">{{ item.name }}</span></span>
                  <button v-else type="button" :aria-label="'查看 ' + item.name" @click="emit('select', item.id)">{{ item.id.toUpperCase() }} <span class="name">{{ item.name }}</span> ↗</button>
                </th>
                <td>{{ item.stat }}</td><td>{{ item.scene }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
      <section id="product-support" class="support">
        <h2>{{ product.guide ? '使用与维护' : '耗材与售后' }}</h2>
        <template v-if="product.guide">
          <div><h3>日常怎么用</h3><p>{{ product.guide.use }}</p></div>
          <div><h3>清洁与保养</h3><p>{{ product.guide.maintenance }}</p></div>
          <p class="safety">出现焦味、异常发热或冒烟时，请先远离，不要触碰、拆卸或继续使用。若有烟雾或明火，离开现场并联系当地消防救援。</p>
        </template>
        <template v-else>
          <div><h3>仅在安全时核对型号</h3><p>若有冒烟、焦味或异常过热，请先远离并停止使用，不要翻看机底，请转人工处理。</p></div>
          <div><h3>咨询时，带上这两条信息</h3><p>说明完整型号和需要确认的配件或故障现象。同系列的滤网或滚刷不一定通用。</p><button type="button" @click="emit('consult')">去咨询 ↗</button></div>
        </template>
      </section>
      <footer><span>智扫通 · {{ sku }} 外观与操作示意</span><button type="button" @click="scrollToSection('product-top')">回到顶部 ↑</button></footer>
    </div>
  </main>
</template>
<style scoped>
.product-page { min-height:100svh; background:#eee2d1; color:#38291e; font:15px/1.6 "PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif; outline:none; }
.wrap { width:min(1160px,91%); margin:auto; }
header,.support { background:#5a3d2a; color:#fff8ec; }
.bar,.bar b,footer,.model,.actions,nav,.toggle { display:flex; align-items:center; gap:10px; }
.bar,footer { justify-content:space-between; font-size:13px; }
.bar { height:65px; }
.bar b { font-size:20px; letter-spacing:.06em; }
.bar small { color:#f0d5b3; font:bold 12px Arial; letter-spacing:.17em; }
button { border:0; background:none; color:inherit; padding:8px 0; cursor:pointer; font:inherit; }
button:hover { text-decoration:underline; text-underline-offset:4px; }
button:focus-visible { outline:2px solid currentColor; outline-offset:3px; }
h1,h2,h3,p,dl,dd { margin:0; }
.path { font-size:13px; padding:18px 0; color:#6b5543; }
.path span { padding:0 10px; }
.hero,.feature,.specs,.compare,nav { background:#fffaf0; border-radius:18px; border:1px solid #dfc7a9; }
.hero,.features,.limits,.fit,.support { display:grid; gap:16px; }
.hero { grid-template-columns:58% 42%; overflow:hidden; gap:0; scroll-margin:75px; border-radius:24px; outline:none; }
.gallery { position:relative; display:grid; isolation:isolate; background:radial-gradient(ellipse 110% 115% at 32% -7%,#fff9ec,#f4eadb 39%,#eadac4 75%,#dfc7a9); }
.still { min-height:455px; position:relative; }
.still img { position:absolute; inset:5% 4% 16%; width:92%; height:79%; object-fit:contain; }
.still b { position:absolute; bottom:13%; width:100%; text-align:center; font-size:12px; }
.toggle { position:absolute; inset:auto 0 13px; justify-content:center; z-index:2; gap:6px; }
.toggle button { background:#fffaf0db; border-radius:30px; padding:8px 15px; font-size:13px; white-space:nowrap; }
.toggle [aria-pressed=true],.actions .primary { color:#fff8ec; background:#5a3d2a; }
article { padding:clamp(21px,2.75vw,36px); align-self:center; }
.model { color:#795434; font-size:16px; letter-spacing:.035em; }
h1 { font-size:inherit; }
.prefix { position:absolute; clip-path:inset(50%); }
.headline { font-size:clamp(32px,4.3vw,57px); line-height:1.08; font-weight:800; letter-spacing:-.062em; margin:14px 0; color:#38291e; }
.headline span { color:#ab683c; }
h2 { font-size:clamp(23px,2.35vw,29px); line-height:1.35; margin:8px 0 18px; letter-spacing:-.025em; }
article h2 { font-size:18px; margin:0 0 9px; }
article p,.feature p,.limits p,.check p,.specs p { color:#6b5543; font-size:14px; line-height:1.7; }
dl > div { display:grid; grid-template-columns:30% 1fr; gap:8px; padding:10px 0; border-bottom:1px solid #eadac4; font-size:14px; }
dt { font-weight:650; }
.reference-price { display:flex; flex-wrap:wrap; align-items:baseline; gap:2px 9px; margin:12px 0 0; color:#795434; }
.reference-price > span { font-size:12px; font-weight:650; }
.reference-price strong { color:#754724; font-size:clamp(21px,2.45vw,28px); line-height:1.2; font-variant-numeric:tabular-nums; }
.reference-price small { font-size:12px; }
.price-note { color:#6b5543; }
.facts { margin:13px 0 15px; border-top:1px solid #eadac4; }
.facts > div { grid-template-columns:65px 1fr; padding:6px 0; font-size:13px; }
.actions { flex-wrap:wrap; }
.actions button { padding:11px 18px; background:#f4eadb; color:#503929; font-weight:600; border-radius:11px; font-size:14px; }
.source-note,.specs p { font-size:12px; margin-top:12px; }
nav { margin-top:18px; position:sticky; top:0; z-index:5; justify-content:space-around; font-weight:650; font-size:14px; padding:6px; border-radius:12px; }
.wrap > section { margin-top:40px; scroll-margin:74px; }
.code { font:700 11px Arial; color:#785534; letter-spacing:.17em; }
.features { grid-template-columns:repeat(auto-fit,minmax(min(235px,100%),1fr)); }
.feature { display:flex; flex-direction:column; overflow:hidden; }
.feature img { width:100%; aspect-ratio:2/1; object-fit:cover; background:#ebdbc3; }
h3 { font-size:17px; }
.feature h3 { margin:18px 19px 6px; }
.feature p { margin:0 19px 5px; }
.feature button,.check button,.choice button,.support button { color:#764523; font-weight:650; font-size:14px; text-align:left; }
.feature button { margin:auto 19px 13px; align-self:flex-start; }
.limits,.check { background:#f7eee1; border-radius:16px; }
.limits { margin-top:13px; padding:16px 20px; grid-template-columns:repeat(3,minmax(0,1fr)); gap:22px; }
.limits h3 { font-size:14px; margin-bottom:3px; }
.limits p { font-size:13px; }
.fit { grid-template-columns:46% 1fr; }
.check,.specs,.support { padding:22px; }
.check img { display:block; width:100%; height:124px; object-fit:contain; margin-bottom:12px; }
.check p,.support p { margin-top:6px; }
.check button { padding-bottom:0; }
.compare { padding:16px 25px; }
table { width:100%; border-collapse:collapse; text-align:left; font-size:14px; }
thead th { font-weight:500; color:#775d45; }
th,td { padding:10px 6px; }
th:first-child { width:31%; }
th:nth-child(2) { width:22%; }
tbody tr { border-top:1px solid #eadac4; }
.choice button { padding:0; }
.support { grid-template-columns:.8fr 1fr 1.1fr; align-items:start; gap:20px; padding:28px; border-radius:20px; }
.support h2 { margin:0; }
.support button { color:inherit; padding-bottom:0; }
.support p { color:#f7eee1; font-size:14px; }
.support .safety { grid-column:1/-1; border-top:1px solid #fff4df40; padding-top:13px; font-size:13px; margin:0; }
footer { padding:14px 0 22px; color:#6b5543; }
@media (max-width:1000px) {
  .hero { grid-template-columns:53% 47%; }
  article { padding:23px 18px; }
  .actions button { padding:10px 12px; }
  .facts > div { font-size:12px; grid-template-columns:52px 1fr; }
  .features { gap:11px; }
}
@media (max-width:750px) {
  .wrap { width:92%; }
  .bar { height:54px; }
  .bar b { font-size:16px; gap:6px; }
  .bar small { font-size:10px; }
  .bar svg { width:22px; }
  .path { padding:13px 0; font-size:12px; }
  .path span { padding:0 5px; }
  .hero,.fit,.support,.limits { grid-template-columns:minmax(0,1fr); }
  .still { min-height:clamp(286px,87vw,430px); }
  .toggle { bottom:8px; gap:4px; }
  .toggle button { padding:7px clamp(7px,2.55vw,14px); font-size:12px; }
  .still b { bottom:15%; }
  article { padding:19px 16px; }
  .model { font-size:14px; }
  .headline { font-size:clamp(28px,8.6vw,42px); margin:10px 0; }
  article p,.feature p,.check p { font-size:13px; }
  article h2 { font-size:16px; }
  .actions button { font-size:13px; }
  nav { gap:2px; font-size:12px; padding:6px 2px; margin-top:12px; }
  .wrap > section { margin-top:28px; }
  h2 { font-size:clamp(19px,5.65vw,22px); margin-bottom:12px; }
  .feature h3 { margin:15px 16px 5px; }
  .feature p { margin:0 16px; }
  .feature button { margin:auto 16px 8px; }
  .limits,.fit,.support { gap:12px; }
  .limits,.check,.specs,.support { padding:17px; }
  .compare { padding:10px 7px; }
  th,td { padding:9px 4px; }
  th:first-child { width:36%; overflow-wrap:anywhere; }
  .choice .name { display:block; }
  table,.choice button { font-size:12px; }
  footer { font-size:11px; }
}
</style>
