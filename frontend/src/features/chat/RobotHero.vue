<script setup lang="ts">
/* global WheelEvent, KeyboardEvent, HTMLElement, document, performance */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import homeImage from '../../assets/warm-home-hero.png'
import assistantImage from '../../assets/assistant-xiaozhi.png'
import assistantWaveImage from '../../assets/assistant-xiaozhi-wave.png'
import assistantPointImage from '../../assets/assistant-xiaozhi-point.png'
import { products, type RobotProduct } from './product-catalog'

const emit = defineEmits<{
  consult: []
  select: [productId: string]
}>()

const robots = products.filter((product) => product.featured)
const productSeries = [
  { id: 's8', name: 'S8 系列', tagline: '安静融入日常', description: '夜间清扫、轻量扫拖与单房间按键干扫。' },
  { id: 'x9', name: 'X9 系列', tagline: '复杂空间，从容应对', description: '全屋导航、边角强化与胶刷毛发维护。' },
  { id: 'm6', name: 'M6 系列', tagline: '木地板与瓷砖的日常清洁选型', description: '分区护理、定时扫拖与短程点扫。' },
].map((series) => ({
  ...series,
  products: products.filter((product) => product.id.startsWith(`${series.id}-`)),
}))
const activeIndex = ref(1)
const isAnimating = ref(false)
const assistantActing = ref(false)
const activeRobot = computed(() => robots[activeIndex.value])

let coverFrame = 0
let coverDirection: 'expand' | 'collapse' | null = null
function cancelCoverTransition() {
  globalThis.cancelAnimationFrame(coverFrame)
  coverFrame = 0
  coverDirection = null
}

function startCoverTransition(target: number) {
  cancelCoverTransition()
  const start = globalThis.scrollY
  if (globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    globalThis.scrollTo({ top: target, behavior: 'instant' })
    return
  }
  coverDirection = target > start ? 'expand' : 'collapse'
  const started = performance.now()
  function step(now: number) {
    const progress = Math.min((now - started) / 480, 1)
    // A small overshoot keeps the spring landing. Explicit instant writes
    // prevent html's smooth-scroll from restarting on every animation frame.
    const eased = 1 + 1.65 * (progress - 1) ** 3 + .65 * (progress - 1) ** 2
    globalThis.scrollTo({ top: start + (target - start) * eased, behavior: 'instant' })
    if (progress < 1) coverFrame = globalThis.requestAnimationFrame(step)
    else cancelCoverTransition()
  }
  coverFrame = globalThis.requestAnimationFrame(step)
}

function onCoverWheel(event: WheelEvent) {
  const insideDialog = event.target instanceof HTMLElement && event.target.closest('[role="dialog"]')
  if (event.ctrlKey || event.metaKey || event.shiftKey || insideDialog ||
      Math.abs(event.deltaX) > Math.abs(event.deltaY) ||
      globalThis.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    cancelCoverTransition()
    return
  }
  if (event.deltaY === 0) return
  const lineup = document.getElementById('robot-lineup')
  if (!lineup?.getClientRects().length) return
  const lineupTop = lineup.getBoundingClientRect().top + globalThis.scrollY
  const direction = event.deltaY > 0 ? 'expand' : 'collapse'
  if (coverDirection !== null) {
    event.preventDefault()
    // Reverse from the current position instead of waiting for the previous
    // landing. Repeated events in the same gesture do not restart the spring.
    if (direction !== coverDirection) startCoverTransition(direction === 'expand' ? lineupTop : 0)
    return
  }
  if (direction === 'collapse') {
    // Only pull the cover back at its entrance, not while reading products.
    const entranceEnd = lineupTop + Math.min(globalThis.innerHeight * .18, 160)
    if (globalThis.scrollY <= 0 || globalThis.scrollY > entranceEnd) return
  } else if (globalThis.scrollY > 80) return
  // Respond to the first gesture, including line/page-based mouse wheels;
  // there is no accumulated threshold that leaves the page feeling stuck.
  event.preventDefault()
  startCoverTransition(direction === 'expand' ? lineupTop : 0)
}

function onCoverKeydown(event: KeyboardEvent) {
  if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' '].includes(event.key)) {
    cancelCoverTransition()
  }
}

onMounted(() => {
  globalThis.addEventListener('wheel', onCoverWheel, { passive: false })
  globalThis.addEventListener('keydown', onCoverKeydown)
  globalThis.addEventListener('touchstart', cancelCoverTransition, { passive: true })
  globalThis.addEventListener('pointerdown', cancelCoverTransition, { passive: true })
})
onUnmounted(() => {
  globalThis.removeEventListener('wheel', onCoverWheel)
  globalThis.removeEventListener('keydown', onCoverKeydown)
  globalThis.removeEventListener('touchstart', cancelCoverTransition)
  globalThis.removeEventListener('pointerdown', cancelCoverTransition)
  cancelCoverTransition()
})

function navigate(direction: 'next' | 'previous') {
  if (isAnimating.value) return
  isAnimating.value = true
  activeIndex.value = direction === 'next'
    ? (activeIndex.value + 1) % robots.length
    : (activeIndex.value + robots.length - 1) % robots.length
  globalThis.setTimeout(() => { isAnimating.value = false }, 620)
}

function selectRobot(index: number) {
  if (index === activeIndex.value || isAnimating.value) return
  isAnimating.value = true
  activeIndex.value = index
  globalThis.setTimeout(() => { isAnimating.value = false }, 620)
}

function roleFor(index: number) {
  if (index === activeIndex.value) return 'center'
  return index === (activeIndex.value + robots.length - 1) % robots.length ? 'left' : 'right'
}

function openProduct(product: RobotProduct) {
  cancelCoverTransition()
  emit('select', product.id)
}

function activateAssistant() {
  if (assistantActing.value) return
  assistantActing.value = true
  globalThis.setTimeout(() => emit('consult'), 460)
}

</script>

<template>
  <section id="top" class="robot-hero" :style="{ '--home-image': `url(${homeImage})`, '--accent': activeRobot.accent }" aria-label="智扫通扫地机器人系列">
    <div class="robot-hero__grain" aria-hidden="true"></div>
    <div class="robot-hero__wash" aria-hidden="true"></div>
    <p class="robot-hero__ghost" aria-hidden="true">CLEAN / HOME</p>
    <header class="robot-hero__header"><span class="robot-hero__brand">智扫通 · ZENMOP</span><span>HOME INTELLIGENCE / 2026</span></header>

    <div class="robot-hero__carousel" aria-label="机器人型号轮播">
      <button v-for="(robot, index) in robots" :key="robot.id" class="robot-hero__robot" :class="[`is-${roleFor(index)}`, { 'is-active': index === activeIndex }]" type="button" :aria-label="`查看 ${robot.name}`" @mouseenter="selectRobot(index)" @focus="selectRobot(index)" @click="index === activeIndex ? openProduct(robot) : selectRobot(index)">
        <img :src="robot.image" :alt="`${robot.name} 扫地机器人`" draggable="false" />
        <span class="robot-hero__model">{{ robot.name }} · 查看详情</span>
      </button>
    </div>

    <h1 class="robot-hero__headline">让家的每一处<br />都恰到好处。</h1>
    <div class="robot-hero__copy" aria-live="polite">
      <p class="robot-hero__eyebrow">{{ activeRobot.subtitle }}</p>
      <p>{{ activeRobot.description }}</p>
      <div class="robot-hero__meter"><span>项目目录参考</span><i></i><b>{{ activeRobot.stat }}</b></div>
      <button class="robot-hero__consult" type="button" @click="openProduct(activeRobot)">查看 {{ activeRobot.name }} 详情 <span>→</span></button>
    </div>

    <div class="robot-hero__navigation">
      <button type="button" aria-label="上一款机器人" @click="navigate('previous')">←</button><button type="button" aria-label="下一款机器人" @click="navigate('next')">→</button>
    </div>
    <button class="robot-hero__assistant" :class="{ 'is-activating': assistantActing }" type="button" aria-label="向小智发起智能诊断" @click="activateAssistant">
      <span class="robot-hero__assistant-character" aria-hidden="true">
        <img class="assistant-frame assistant-frame--idle" :src="assistantImage" alt="" />
        <img class="assistant-frame assistant-frame--wave" :src="assistantWaveImage" alt="" />
        <img class="assistant-frame assistant-frame--point" :src="assistantPointImage" alt="" />
      </span>
      <span class="robot-hero__assistant-copy"><b>小智</b><small>智能诊断</small></span>
      <i aria-hidden="true">✦</i>
    </button>
    <a class="robot-hero__discover" href="#robot-lineup">探索全系 <span>↓</span></a>
  </section>

  <section id="robot-lineup" class="robot-lineup" aria-labelledby="robot-lineup-title">
    <div class="robot-lineup__intro"><p class="eyebrow">THREE SERIES · NINE ROBOTS</p><h2 id="robot-lineup-title">每一种居住方式，<br />都有一台恰好的机器人。</h2><p>从安静的日常清扫，到复杂空间与地面护理。探索三个系列、九款产品。以下为项目目录参考，待正式资料核实。</p></div>
    <div class="robot-lineup__series-list">
      <section v-for="(series, seriesIndex) in productSeries" :id="`series-${series.id}`" :key="series.id" class="robot-lineup__series" :aria-labelledby="`series-${series.id}-title`">
        <div class="robot-lineup__series-heading"><span>0{{ seriesIndex + 1 }} / 03</span><div><h3 :id="`series-${series.id}-title`">{{ series.name }}</h3><p>{{ series.tagline }} · {{ series.description }}</p></div></div>
        <div class="robot-lineup__catalog">
          <button v-for="robot in series.products" :key="robot.id" class="robot-lineup__card" :style="{ '--card-accent': robot.accent }" type="button" @mouseenter="selectRobot(robot.heroIndex)" @focus="selectRobot(robot.heroIndex)" @click="openProduct(robot)">
            <div class="robot-lineup__image" :class="`robot-lineup__image--shape-${robot.heroIndex}`"><img :src="robot.image" :alt="`${robot.name} 机身细节`" /><span class="robot-lineup__focus-frame" aria-hidden="true"><b>{{ robot.name }}</b></span></div>
            <div class="robot-lineup__details"><div class="robot-lineup__head"><p>{{ series.name }} / ZENMOP</p><h4>{{ robot.name }}</h4><b>{{ robot.subtitle }}</b></div><div class="robot-lineup__foot"><span>{{ robot.description }}</span><ul><li v-for="feature in robot.features" :key="feature">{{ feature }}</li></ul><small>适用：{{ robot.scene }}</small><i>查看功能与详情 <strong>→</strong></i></div></div>
          </button>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.robot-hero { min-height: calc(100vh - 64px); position: relative; isolation: isolate; overflow: hidden; color: #fff8ec; background: #3b2d23 var(--home-image) center/cover no-repeat; }
.robot-hero::after { content: ''; position: absolute; inset: 0; z-index: -1; background: linear-gradient(90deg, rgba(37, 27, 20, .74), rgba(54, 40, 29, .16) 51%, rgba(38, 28, 20, .25)), linear-gradient(0deg, rgba(33, 25, 18, .5), transparent 38%); }
.robot-hero__wash { position: absolute; z-index: -1; inset: 0; background: radial-gradient(circle at 53% 46%, rgba(255, 239, 198, .24), transparent 25%), radial-gradient(circle at 73% 55%, rgba(120, 203, 219, .13), transparent 23%); pointer-events: none; }
.robot-hero__grain { position: absolute; inset: 0; z-index: 5; pointer-events: none; opacity: .14; background-image: url("data:image/svg+xml,%3Csvg viewBox='0 0 180 180' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='.88' numOctaves='3' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='.35'/%3E%3C/svg%3E"); }
.robot-hero__ghost { margin: 0; position: absolute; z-index: 0; left: 49%; top: 13%; transform: translateX(-50%); color: rgba(255, 247, 229, .42); font: 700 clamp(65px, 14vw, 240px)/.86 Impact, "Arial Narrow", sans-serif; letter-spacing: -.055em; white-space: nowrap; user-select: none; }
.robot-hero__header { padding: 25px clamp(22px, 4vw, 68px); position: relative; z-index: 7; display: flex; justify-content: space-between; color: rgba(255, 248, 235, .82); font: 10px "Cascadia Mono", monospace; letter-spacing: .12em; }
.robot-hero__brand { color: #fff9ef; font: 700 13px "STSong", "Noto Serif CJK SC", serif; letter-spacing: .16em; }
.robot-hero__carousel { position: absolute; z-index: 2; inset: 0; }
.robot-hero__robot { width: clamp(210px, 34vw, 500px); height: clamp(210px, 34vw, 500px); padding: 0; position: absolute; bottom: clamp(7%, 7vw, 14%); border: 0; background: transparent; cursor: pointer; transition: left .62s cubic-bezier(.4,0,.2,1), transform .62s cubic-bezier(.4,0,.2,1), filter .62s ease, opacity .62s ease; }
.robot-hero__robot img { width: 100%; height: 100%; display: block; object-fit: contain; filter: drop-shadow(0 32px 24px rgba(43, 25, 11, .34)); transition: transform .4s ease, filter .4s ease; }
.robot-hero__robot.is-center { left: 50%; z-index: 3; opacity: 1; transform: translateX(-50%) scale(1.16); }.robot-hero__robot.is-left { left: 30%; z-index: 2; opacity: .68; filter: blur(1.6px); transform: translateX(-50%) scale(.64); }.robot-hero__robot.is-right { left: 73%; z-index: 1; opacity: .62; filter: blur(2.2px); transform: translateX(-50%) scale(.58); }
.robot-hero__robot.is-center:hover img { transform: translateY(-10px) rotate(-1deg); filter: drop-shadow(0 42px 28px rgba(37, 22, 10, .44)); }.robot-hero__model { position: absolute; right: 7%; bottom: -7%; color: rgba(255, 248, 235, .8); font: 10px "Cascadia Mono", monospace; letter-spacing: .1em; opacity: 0; transition: opacity .25s ease; }.robot-hero__robot.is-center .robot-hero__model { opacity: 1; }
.robot-hero__copy { width: min(364px, 34vw); position: absolute; z-index: 6; left: clamp(22px, 8vw, 132px); bottom: clamp(48px, 10vh, 110px); }.robot-hero__eyebrow { margin: 0 0 13px; color: var(--accent); font: 10px "Cascadia Mono", monospace; letter-spacing: .14em; text-transform: uppercase; }.robot-hero__copy h1 { margin: 0; color: #fff9ef; font: 600 clamp(34px, 3.4vw, 57px)/1.13 "STSong", "Noto Serif CJK SC", serif; letter-spacing: .025em; animation: reveal-title .52s ease both; }.robot-hero__copy > p:not(.robot-hero__eyebrow) { margin: 16px 0 0; color: rgba(255, 244, 226, .8); font-size: 13px; line-height: 1.8; }.robot-hero__meter { margin-top: 23px; display: grid; grid-template-columns: auto 1fr auto; align-items: center; gap: 10px; color: #efdcc6; font: 10px "Cascadia Mono", monospace; }.robot-hero__meter i { height: 1px; background: linear-gradient(90deg, var(--accent), rgba(255,255,255,.15)); }.robot-hero__meter b { color: #fff9ed; font-weight: 500; }.robot-hero__consult { margin-top: 25px; padding: 0 0 7px; border: 0; border-bottom: 1px solid rgba(255, 247, 232, .55); background: none; color: #fff9ed; font: 600 12px "Microsoft YaHei UI", sans-serif; letter-spacing: .04em; }.robot-hero__consult span { margin-left: 10px; color: var(--accent); font-size: 18px; }.robot-hero__consult:hover { border-color: var(--accent); }
.robot-hero__navigation { position: absolute; z-index: 6; left: clamp(22px, 8vw, 132px); bottom: 28px; display: flex; gap: 7px; }.robot-hero__navigation button { width: 43px; height: 43px; border: 1px solid rgba(255, 247, 232, .64); border-radius: 50%; background: rgba(42, 30, 20, .1); color: #fff8ed; font-size: 20px; transition: transform .18s ease, background .18s ease; }.robot-hero__navigation button:hover { transform: scale(1.08); background: rgba(255, 247, 232, .17); }.robot-hero__discover { position: absolute; z-index: 6; right: clamp(22px, 4vw, 68px); bottom: 31px; color: #fff8ed; font: 600 clamp(14px, 1.8vw, 22px) "STSong", "Noto Serif CJK SC", serif; letter-spacing: .08em; text-decoration: none; }.robot-hero__discover span { margin-left: 9px; color: var(--accent); }
.robot-hero__assistant { width: 142px; padding: 5px 13px 5px 5px; position: absolute; z-index: 7; right: clamp(22px, 4vw, 68px); top: 72px; display: flex; align-items: center; gap: 8px; border: 1px solid rgba(255, 248, 233, .58); border-radius: 99px; background: rgba(54, 35, 23, .43); color: #fff9ed; text-align: left; box-shadow: 0 11px 22px rgba(29, 16, 9, .16); backdrop-filter: blur(10px); transition: transform .2s ease, background .2s ease; }.robot-hero__assistant:hover { transform: translateY(-3px); background: rgba(61, 41, 27, .7); }.robot-hero__assistant img { width: 39px; height: 39px; border: 1px solid rgba(255, 243, 223, .7); border-radius: 50%; object-fit: cover; object-position: center 25%; }.robot-hero__assistant span { display: grid; gap: 2px; color: #ecd9c2; font-size: 9px; }.robot-hero__assistant b { color: #fffaf1; font: 600 12px "STSong", "Noto Serif CJK SC", serif; letter-spacing: .08em; }
.robot-lineup { padding: clamp(66px, 10vw, 146px) clamp(22px, 6vw, 100px); position: relative; display: grid; grid-template-columns: minmax(250px, .62fr) minmax(0, 1.38fr); align-items: start; gap: clamp(28px, 5vw, 78px); background: #f2e9da; color: #2b241d; }.robot-lineup__intro { padding: 12px 0 18px; }.robot-lineup__intro .eyebrow { color: #8b6548; }.robot-lineup__intro h2 { margin: 12px 0 18px; font: 600 clamp(27px, 2.6vw, 42px)/1.25 "STSong", "Noto Serif CJK SC", serif; letter-spacing: .035em; }.robot-lineup__intro > p:not(.eyebrow) { color: #755f51; font-size: 13px; line-height: 1.85; }.robot-lineup__catalog { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.robot-lineup__card { min-height: 386px; padding: 17px; position: relative; overflow: hidden; display: flex; flex-direction: column; border: 1px solid rgba(99, 72, 50, .15); background: rgba(255, 250, 241, .72); color: inherit; text-align: left; cursor: pointer; outline: none; transition: transform .35s cubic-bezier(.22,.8,.3,1), box-shadow .35s ease, background .35s ease; }.robot-lineup__card:hover, .robot-lineup__card:focus-visible { transform: translateY(-11px); background: #fffaf1; box-shadow: 0 21px 38px rgba(91, 57, 28, .17); }.robot-lineup__image { height: 192px; margin: -17px -17px 17px; overflow: hidden; background: radial-gradient(circle at 50% 44%, #fffaf0, #e8d6ba 72%); }.robot-lineup__image img { width: 100%; height: 100%; display: block; object-fit: contain; transition: transform .48s cubic-bezier(.22,.8,.3,1); }.robot-lineup__card:hover img, .robot-lineup__card:focus-visible img { transform: scale(1.1) rotate(-1deg); }.robot-lineup__card > p { margin: 0; color: #9e7c60; font: 9px "Cascadia Mono", monospace; letter-spacing: .1em; }.robot-lineup__card h3 { margin: 8px 0 3px; font: 600 25px "STSong", "Noto Serif CJK SC", serif; }.robot-lineup__card > b { color: var(--card-accent); font-size: 11px; }.robot-lineup__card > span { margin-top: 12px; color: #765f50; font-size: 12px; line-height: 1.65; }.robot-lineup__card > i { margin-top: auto; padding-top: 16px; color: #47392e; font: 11px "Cascadia Mono", monospace; font-style: normal; }.robot-lineup__target { width: 46px; height: 46px; position: absolute; z-index: 8; margin: -23px 0 0 -23px; pointer-events: none; opacity: 0; transition: opacity .15s ease; }.robot-lineup__target.visible { opacity: 1; }.robot-lineup__target::before, .robot-lineup__target::after, .robot-lineup__target i, .robot-lineup__target span { content: ''; position: absolute; width: 11px; height: 11px; border-color: #2c6c7d; border-style: solid; }.robot-lineup__target::before { left: 0; top: 0; border-width: 1px 0 0 1px; }.robot-lineup__target::after { right: 0; top: 0; border-width: 1px 1px 0 0; }.robot-lineup__target i { left: 0; bottom: 0; border-width: 0 0 1px 1px; }.robot-lineup__target span { right: 0; bottom: 0; border-width: 0 1px 1px 0; }.robot-lineup__target { border: 1px solid rgba(44, 108, 125, .5); border-radius: 50%; animation: target-spin 2.8s linear infinite; }
.robot-hero__header, .robot-hero__eyebrow, .robot-hero__meter, .robot-hero__model { font-family: var(--font-mono); }
.robot-hero__brand, .robot-hero__copy h1, .robot-hero__discover { font-family: var(--font-display); }
.robot-hero__copy > p:not(.robot-hero__eyebrow) { font-family: var(--font-ui); font-size: 15px; }
.robot-hero__consult, .robot-hero__assistant, .robot-hero__assistant b { font-family: var(--font-ui); }

.robot-lineup__catalog { gap: 18px; }
.robot-lineup__card { min-height: 480px; padding: 0; border-color: rgba(99, 72, 50, .18); }
.robot-lineup__card.is-targeted { border-color: var(--card-accent); box-shadow: 0 18px 42px color-mix(in srgb, var(--card-accent) 24%, transparent); }
.robot-lineup__head { min-height: 115px; padding: 21px 20px 15px; position: relative; z-index: 1; background: #fffaf1; }
.robot-lineup__head > p { margin: 0; color: #99775a; font: 11px var(--font-mono); letter-spacing: .11em; }
.robot-lineup__head h3 { margin: 7px 0 4px; color: #31251d; font: 600 27px/1 var(--font-display); }
.robot-lineup__head b { color: var(--card-accent); font: 600 13px var(--font-ui); }
.robot-lineup__image { height: 194px; margin: 0; background: radial-gradient(circle at 50% 47%, #fffdf7 0, #ead8bc 74%); }
.robot-lineup__image img { padding: 7px 14px; }
.robot-lineup__foot { min-height: 171px; padding: 16px 20px 17px; display: flex; flex-direction: column; background: #fffaf1; }
.robot-lineup__foot small { margin-bottom: 8px; color: #936b4f; font: 10px var(--font-mono); letter-spacing: .035em; }
.robot-lineup__foot > span { color: #6f5949; font: 14px/1.7 var(--font-ui); }
.robot-lineup__foot i { margin-top: auto; color: #294f50; font: 12px var(--font-ui); font-style: normal; }
.robot-lineup__foot i strong { margin-left: 7px; color: var(--card-accent); font-size: 16px; }
.robot-lineup__target { width: 88px; height: 88px; margin: -44px 0 0 -44px; display: grid; place-items: center; border: 1px solid rgba(20, 99, 107, .75); border-radius: 50%; background: rgba(245, 255, 253, .12); box-shadow: 0 0 0 7px rgba(60, 167, 170, .09), 0 12px 26px rgba(13, 63, 66, .18); mix-blend-mode: multiply; animation: target-breathe 1.35s ease-in-out infinite; }
.robot-lineup__target::before, .robot-lineup__target::after, .robot-lineup__target i, .robot-lineup__target b, .robot-lineup__target em { width: 16px; height: 16px; position: absolute; border-color: #17666d; border-style: solid; content: ''; }
.robot-lineup__target::before { left: -3px; top: -3px; border-width: 2px 0 0 2px; }.robot-lineup__target::after { right: -3px; top: -3px; border-width: 2px 2px 0 0; }
.robot-lineup__target b { left: -3px; bottom: -3px; border-width: 0 0 2px 2px; }.robot-lineup__target em { right: -3px; bottom: -3px; border-width: 0 2px 2px 0; }
.robot-lineup__target i { width: 8px; height: 8px; border: 0; border-radius: 50%; background: #d99b60; box-shadow: 0 0 0 5px rgba(217, 155, 96, .2); }
.robot-lineup__target span { width: auto; height: auto; position: absolute; top: calc(100% + 10px); right: auto; bottom: auto; left: 50%; transform: translateX(-50%); border: 0; color: #17484d; font: 700 10px var(--font-mono); letter-spacing: .06em; white-space: nowrap; }

.robot-lineup { display: block; }.robot-lineup__intro { max-width: 720px; padding: 0; }.robot-lineup__intro h2 { max-width: 650px; }.robot-lineup__catalog { margin-top: 42px; grid-template-columns: repeat(3, minmax(0, 1fr)); }
.robot-lineup__target { top: 0; left: 0; margin: 0; border-color: rgba(29, 94, 93, .75); border-radius: 0; background: rgba(255, 249, 238, .08); box-shadow: 0 0 0 1px rgba(233, 189, 123, .65), 0 10px 30px rgba(65, 44, 27, .12); animation: none; transition: width .2s cubic-bezier(.2,.8,.2,1), height .2s cubic-bezier(.2,.8,.2,1), border-radius .2s ease, opacity .15s ease; }.robot-lineup__target:not(.is-locked) { border-radius: 2px; }.robot-lineup__target.is-locked { border-radius: 0; background: rgba(245, 255, 252, .04); box-shadow: 0 0 0 2px rgba(58, 132, 129, .2), 0 12px 28px rgba(26, 78, 75, .18); }.robot-lineup__target::before, .robot-lineup__target::after, .robot-lineup__target i, .robot-lineup__target b, .robot-lineup__target em { border-color: #2a7876; }.robot-lineup__target i { width: 6px; height: 6px; background: #d59a60; box-shadow: 0 0 0 4px rgba(213, 154, 96, .16); }.robot-lineup__target.is-locked i { opacity: 0; }.robot-lineup__target span { top: -25px; padding: 4px 7px; background: #234f4e; color: #fff7e9; font-size: 10px; opacity: 0; transition: opacity .15s ease; }.robot-lineup__target.is-locked span { opacity: 1; }

.robot-hero__assistant { overflow: visible; }.robot-hero__assistant img { transform-origin: 50% 82%; animation: assistant-idle 4.8s cubic-bezier(.45,0,.25,1) infinite; transition: transform .18s ease, filter .18s ease; }.robot-hero__assistant:hover img { animation-play-state: paused; transform: translateY(-2px) rotate(-4deg) scale(1.08); filter: saturate(1.08) brightness(1.05); }.robot-hero__assistant > i { width: 17px; height: 17px; position: absolute; top: -6px; left: 31px; display: grid; place-items: center; border-radius: 50%; background: #e5b46e; color: #2e241b; font-size: 10px; font-style: normal; box-shadow: 0 0 0 4px rgba(229,180,110,.18); animation: assistant-spark 3.6s ease-in-out infinite; }.robot-hero__assistant:active { transform: translateY(-1px) scale(.98); }
.robot-lineup__image { position: relative; }.robot-lineup__focus-zone { position: absolute; z-index: 2; left: 50%; top: 52%; transform: translate(-50%, -50%); pointer-events: none; }.robot-lineup__image--shape-0 .robot-lineup__focus-zone { width: 58%; height: 48%; }.robot-lineup__image--shape-1 .robot-lineup__focus-zone { width: 53%; height: 62%; top: 54%; }.robot-lineup__image--shape-2 .robot-lineup__focus-zone { width: 56%; height: 68%; top: 54%; }
.robot-lineup__focus-frame { position: absolute; z-index: 2; inset: 10px 12px; display: block; border: 1px solid color-mix(in srgb, var(--card-accent) 72%, #245c65); box-shadow: inset 0 0 0 1px rgba(255, 250, 238, .46), 0 8px 20px rgba(39, 62, 58, .08); opacity: 0; pointer-events: none; transition: opacity .2s ease, inset .2s ease; }
.robot-lineup__focus-frame::before, .robot-lineup__focus-frame::after { content: ''; position: absolute; width: 16px; height: 16px; border-color: #245c65; border-style: solid; }
.robot-lineup__focus-frame::before { left: -2px; top: -2px; border-width: 2px 0 0 2px; }.robot-lineup__focus-frame::after { right: -2px; bottom: -2px; border-width: 0 2px 2px 0; }
.robot-lineup__focus-frame b { position: absolute; left: 11px; top: 0; padding: 6px 9px 5px; background: #234f4e; color: #fff7e9; font: 700 10px var(--font-mono); letter-spacing: .06em; white-space: nowrap; }
.robot-lineup__card:hover .robot-lineup__focus-frame, .robot-lineup__card:focus-visible .robot-lineup__focus-frame { opacity: 1; inset: 7px 9px; }
.robot-lineup__card { border: 0; box-shadow: 0 0 0 1px rgba(105,76,48,.1), 0 8px 24px rgba(90,60,32,.055); }.robot-lineup__card.is-targeted { border-color: transparent; box-shadow: 0 13px 35px color-mix(in srgb, var(--card-accent) 17%, transparent); }.robot-lineup__card:hover, .robot-lineup__card:focus-visible { transform: translateY(-6px); }.robot-lineup__card:active { transform: translateY(-3px) scale(.985); transition-duration: 120ms; }.robot-lineup__foot i strong { display: inline-block; transition: transform 180ms ease; }.robot-lineup__card:hover .robot-lineup__foot i strong { transform: translateX(6px); }
.robot-hero__consult:active, .topbar-agent-entry:active { transform: scale(.98); transition-duration: 120ms; }

.robot-hero__assistant { width: 190px; min-height: 72px; padding: 6px 15px 6px 6px; gap: 10px; border-radius: 20px; }
.robot-hero__assistant .robot-hero__assistant-character { width: 60px; height: 60px; position: relative; flex: 0 0 60px; display: block; overflow: hidden; border: 1px solid rgba(255, 243, 223, .72); border-radius: 17px; background: #eee3d0; box-shadow: inset 0 0 0 1px rgba(255,255,255,.24); }
.robot-hero__assistant .assistant-frame { width: 100%; height: 100%; position: absolute; inset: 0; border: 0; border-radius: 0; object-fit: cover; object-position: center; opacity: 0; transform: none; filter: none; transition: none; }
.robot-hero__assistant .assistant-frame--idle { opacity: 1; animation: assistant-frame-idle 9s linear infinite; }
.robot-hero__assistant .assistant-frame--wave { animation: assistant-frame-wave 9s ease-in-out infinite; }
.robot-hero__assistant .assistant-frame--point { animation: assistant-frame-point 9s ease-in-out infinite; }
.robot-hero__assistant .robot-hero__assistant-copy { display: grid; gap: 3px; color: #ecd9c2; font-size: 10px; }
.robot-hero__assistant .robot-hero__assistant-copy b { font-size: 13px; }
.robot-hero__assistant .robot-hero__assistant-copy small { color: #ecd9c2; font: 10px var(--font-ui); letter-spacing: .04em; white-space: nowrap; }
.robot-hero__assistant:hover .assistant-frame--idle { animation: none; opacity: 0; }
.robot-hero__assistant:hover .assistant-frame--wave { opacity: 1; animation: assistant-wave-greeting .7s cubic-bezier(.2,.7,.2,1) both; }
.robot-hero__assistant:hover .assistant-frame--point { animation: none; opacity: 0; }
.robot-hero__assistant.is-activating { pointer-events: none; background: rgba(61, 41, 27, .82); }
.robot-hero__assistant.is-activating .assistant-frame--idle,
.robot-hero__assistant.is-activating .assistant-frame--wave { animation: none; opacity: 0; }
.robot-hero__assistant.is-activating .assistant-frame--point { opacity: 1; animation: assistant-point-confirm .44s cubic-bezier(.18,.8,.25,1) both; }
.robot-hero__assistant.is-activating .robot-hero__assistant-copy small { color: #fff4df; }
.robot-hero__assistant > i { left: 51px; }
@keyframes assistant-frame-idle { 0%, 48%, 64%, 76%, 91%, 100% { opacity: 1; } 51%, 61%, 79%, 88% { opacity: 0; } }
@keyframes assistant-frame-wave { 0%, 49%, 63%, 100% { opacity: 0; transform: scale(.985) rotate(0); } 51%, 60% { opacity: 1; } 54% { transform: scale(1.025) rotate(-1.5deg); } 58% { transform: scale(1.01) rotate(1deg); } }
@keyframes assistant-frame-point { 0%, 76%, 91%, 100% { opacity: 0; transform: translateX(-2px) scale(.98); } 79%, 88% { opacity: 1; transform: translateX(0) scale(1.02); } }
@keyframes assistant-wave-greeting { 0% { opacity: 0; transform: scale(.96) rotate(0); } 18% { opacity: 1; transform: scale(1.04) rotate(-2deg); } 46% { transform: scale(1.015) rotate(1.5deg); } 72%, 100% { opacity: 1; transform: scale(1.03) rotate(0); } }
@keyframes assistant-point-confirm { 0% { opacity: 0; transform: translateX(-5px) scale(.94); } 34% { opacity: 1; transform: translateX(1px) scale(1.04); } 72%, 100% { opacity: 1; transform: translateX(0) scale(1); } }
@keyframes assistant-idle { 0%, 72%, 100% { transform: translateY(0) rotate(0); } 78% { transform: translateY(-3px) rotate(-3deg); } 84% { transform: translateY(-1px) rotate(3deg); } 90% { transform: translateY(-2px) rotate(-1deg); } } @keyframes assistant-spark { 0%, 68%, 100% { opacity: .45; transform: scale(.78) rotate(0); } 76% { opacity: 1; transform: scale(1.14) rotate(18deg); } 86% { opacity: .7; transform: scale(.94) rotate(-8deg); } } @keyframes reveal-title { from { opacity: .18; transform: translateY(10px); } to { opacity: 1; transform: translateY(0); } } @keyframes target-spin { to { rotate: 360deg; } } @keyframes target-breathe { 50% { opacity: .72; box-shadow: 0 0 0 11px rgba(60, 167, 170, .05), 0 15px 32px rgba(13, 63, 66, .24); } } @keyframes product-float { 50% { transform: translateY(-9px) rotate(-1deg); } } @keyframes dialog-in { from { opacity: 0; transform: translateY(12px) scale(.985); } to { opacity: 1; transform: translateY(0) scale(1); } }
@media (max-width: 1080px) { .robot-lineup { grid-template-columns: 1fr; }.robot-lineup__intro { max-width: 570px; }.robot-lineup__catalog { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 900px) { .robot-hero__copy { width: min(315px, 44vw); }.robot-hero__robot.is-left { left: 23%; }.robot-hero__robot.is-right { left: 77%; }.robot-lineup__catalog { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 640px) { .robot-hero { min-height: 700px; }.robot-hero__header { padding: 20px; }.robot-hero__header > span:last-child { display: none; }.robot-hero__ghost { top: 22%; font-size: 24vw; }.robot-hero__robot { width: 260px; height: 260px; bottom: 30%; }.robot-hero__robot.is-center { transform: translateX(-50%) scale(1.22); }.robot-hero__robot.is-left { left: 18%; transform: translateX(-50%) scale(.46); }.robot-hero__robot.is-right { left: 82%; transform: translateX(-50%) scale(.46); }.robot-hero__copy { width: auto; right: 24px; left: 24px; bottom: 93px; }.robot-hero__copy h1 { font-size: 35px; }.robot-hero__copy > p:not(.robot-hero__eyebrow) { max-width: 330px; }.robot-hero__navigation { left: 24px; bottom: 24px; }.robot-hero__assistant { top: 64px; right: 18px; transform: scale(.88); transform-origin: top right; }.robot-hero__discover { right: 24px; bottom: 35px; }.robot-lineup { padding: 64px 20px; }.robot-lineup__catalog { grid-template-columns: 1fr; }.robot-lineup__card { min-height: 366px; }.robot-lineup__target { display: none; } }
/* Keep each catalog variant visible in every presentation surface. */
.robot-hero__robot img,
.robot-lineup__image img { filter: drop-shadow(0 24px 18px rgba(43, 25, 11, .24)); }

/* The full-height opening scene stays in place while the collection covers it. */
.robot-hero { min-height: 100svh; position: sticky; top: 0; z-index: 0; background: #e9d7bc var(--home-image) center/cover no-repeat; color: #493326; }
.robot-hero::after { background: linear-gradient(90deg, rgba(255, 247, 231, .72), rgba(255, 247, 231, .38) 27%, transparent 53%); pointer-events: none; }
.robot-hero__wash { display: none; }
.robot-hero__grain { opacity: .035; }
.robot-hero__ghost, .robot-hero__header { display: none; }
.robot-hero__headline { position: absolute; z-index: 6; top: clamp(112px, 14vh, 176px); left: clamp(24px, 5vw, 88px); margin: 0; color: #183d36; font: 650 clamp(42px, 4.3vw, 76px)/1.22 var(--font-display); letter-spacing: .035em; text-shadow: none; }
.robot-hero__copy { width: min(390px, 32vw); left: clamp(24px, 5vw, 88px); bottom: clamp(96px, 12vh, 140px); }
.robot-hero__eyebrow { color: #21473d; font: 700 15px/1.4 var(--font-ui); letter-spacing: .12em; text-shadow: none; }
.robot-hero__copy > p:not(.robot-hero__eyebrow) { color: #203b32; font-size: clamp(17px, 1.25vw, 20px); font-weight: 550; line-height: 1.8; text-shadow: none; }
.robot-hero__meter, .robot-hero__meter b { color: #294a3e; font-size: 13px; font-weight: 650; text-shadow: none; }
.robot-hero__meter i { background: linear-gradient(90deg, #8d6a4d, rgba(92, 64, 41, .2)); }
.robot-hero__consult { color: #183d36; border: 0; font-size: 17px; font-weight: 700; text-shadow: none; }
.robot-hero__consult span, .robot-hero__discover span { color: #294a3e; }
.robot-hero__navigation button { border-color: rgba(83, 58, 36, .54); background: rgba(255, 248, 234, .56); color: #4e3525; }
.robot-hero__discover { color: #183d36; font-weight: 700; text-shadow: none; }
.robot-hero__assistant { top: 105px; border-color: rgba(116, 83, 55, .35); background: rgba(255, 249, 237, .85); color: #533d2a; }
.robot-hero__assistant:hover { background: #fffaf0; }
.robot-hero__assistant .robot-hero__assistant-copy, .robot-hero__assistant .robot-hero__assistant-copy b, .robot-hero__assistant .robot-hero__assistant-copy small { color: #533d2a; }
.robot-hero__model { color: #513928; }
.robot-lineup { z-index: 1; margin-top: 0; padding: clamp(72px, 9vw, 128px) clamp(24px, 6vw, 104px) 130px; position: relative; display: block; background: #eee2d1; color: #33271e; border-radius: 0; box-shadow: 0 -14px 36px rgba(66, 45, 28, .12); scroll-margin-top: 86px; }
.robot-lineup::before { display: none; }
.robot-lineup__intro { max-width: 750px; }
.robot-lineup__intro .eyebrow { color: #88674e; }
.robot-lineup__intro h2 { color: #38291e; }
.robot-lineup__intro > p:not(.eyebrow) { color: #765d49; }
.robot-lineup__series-list { max-width: 1180px; margin: clamp(56px, 7vw, 94px) auto 0; display: grid; gap: clamp(58px, 8vw, 106px); }
.robot-lineup__series { padding-top: 22px; display: block; border-top: 1px solid rgba(104, 73, 48, .22); scroll-margin-top: 108px; }
.robot-lineup__series-heading { margin-bottom: 26px; display: flex; align-items: baseline; gap: 24px; }
.robot-lineup__series-heading > span { color: #9b7455; font: 11px var(--font-mono); letter-spacing: .14em; }
.robot-lineup__series-heading h3 { margin: 0 0 6px; color: #38291e; font: 600 clamp(28px, 2.6vw, 38px)/1.2 var(--font-display); }
.robot-lineup__series-heading p { margin: 0; color: #806854; font: 13px/1.65 var(--font-ui); }
.robot-lineup__catalog { max-width: none; margin: 0; display: grid; grid-template-columns: 1fr; gap: 18px; }
.robot-lineup__card { min-width: 0; min-height: 250px; padding: 0; display: grid; grid-template-columns: minmax(220px, 34%) 1fr; align-items: stretch; overflow: hidden; border: 1px solid rgba(109, 80, 53, .12); border-radius: 24px; background: #f7eee1; box-shadow: 0 10px 27px rgba(87, 61, 39, .07); }
.robot-lineup__card:hover, .robot-lineup__card:focus-visible { transform: translateY(-5px); background: #fbf4e9; box-shadow: 0 20px 40px rgba(87, 61, 39, .14); }
.robot-lineup__image { height: 100%; min-height: 250px; margin: 0; position: relative; overflow: visible; background: radial-gradient(ellipse at 50% 72%, #dfc7a9 0, #eadac4 38%, #f4eadb 78%); }
.robot-lineup__image::after { content: ''; position: absolute; right: 18%; bottom: 10%; left: 18%; height: 20px; border-radius: 50%; background: rgba(78, 54, 35, .18); filter: blur(13px); }
.robot-lineup__image img { width: 68.9%; height: 100%; margin: 0 auto; padding: 16px 0; position: relative; z-index: 1; object-fit: contain; transform: translateY(-5px) scale(.9); filter: drop-shadow(0 17px 14px rgba(67, 45, 28, .19)); animation: none; }
.robot-lineup__card:hover .robot-lineup__image img, .robot-lineup__card:focus-visible .robot-lineup__image img { transform: translateY(-10px) scale(.96); }
.robot-lineup__focus-frame { inset: 18px; border-radius: 16px; }
.robot-lineup__card:hover .robot-lineup__focus-frame, .robot-lineup__card:focus-visible .robot-lineup__focus-frame { inset: 14px; }
.robot-lineup__details { min-width: 0; padding: clamp(27px, 3.5vw, 50px); display: flex; flex-direction: column; justify-content: center; }
.robot-lineup__head { min-height: 0; padding: 0; background: transparent; }
.robot-lineup__head h4 { margin: 8px 0 5px; color: #38291e; font: 600 clamp(30px, 3.5vw, 46px)/1.12 var(--font-display); }
.robot-lineup__head b { color: #8b6244; }
.robot-lineup__foot { min-height: 0; padding: 0; background: transparent; }
.robot-lineup__foot > span { margin-top: 17px; color: #6b5543; font-size: 14px; line-height: 1.75; }
.robot-lineup__foot ul { margin: 16px 0 0; padding: 0; display: flex; flex-wrap: wrap; gap: 8px; list-style: none; }
.robot-lineup__foot li { padding: 6px 10px; border: 1px solid rgba(126, 89, 59, .2); border-radius: 999px; color: #74543c; font-size: 11px; }
.robot-lineup__foot small { margin-top: 15px; color: #8b725d; }
.robot-lineup__foot i { margin-top: 20px; color: #684630; }
@media (max-width: 900px) {
  .robot-hero__copy { width: min(310px, 40vw); }
  .robot-lineup__card { grid-template-columns: minmax(210px, 34%) 1fr; }
}
@media (max-width: 640px) {
  .robot-hero { min-height: 100svh; }
  .robot-hero__headline { top: 125px; left: 22px; font-size: clamp(31px, 8.5vw, 42px); }
  .robot-hero__copy { width: auto; right: 22px; bottom: 90px; left: 22px; }
  .robot-hero__assistant { top: 226px; }
  .robot-hero__model { display: none; }
  .robot-hero__robot { bottom: 31%; }
  .robot-lineup { padding: 68px 20px 90px; }
  .robot-lineup__series { scroll-margin-top: 120px; }
  .robot-lineup__series-heading { gap: 12px; }
  .robot-lineup__card { grid-template-columns: 1fr; }
  .robot-lineup__image { height: 205px; min-height: 205px; }
  .robot-lineup__details { padding: 24px 25px 28px; }
}
@media (prefers-reduced-motion: reduce) {
  .robot-lineup__card, .robot-lineup__image img, .robot-lineup__focus-frame { transition-duration: .01ms; }
}
</style>
