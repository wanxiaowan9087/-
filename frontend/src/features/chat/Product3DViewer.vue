<script setup lang="ts">
/* global ResizeObserver, document, Event, KeyboardEvent, HTMLDivElement, HTMLElement */
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'

const props = defineProps<{
  modelUrl: string
  productName: string
  accent: string
  fallbackImage: string
  view?: '3d' | 'top' | 'bottom'
}>()

const emit = defineEmits<{ home: []; ready: []; fallback: [active: boolean] }>()
const canvasHost = ref<HTMLDivElement | null>(null)
const stage = ref<HTMLElement | null>(null)
const loading = ref(true)
const error = ref('')
const isFullscreen = ref(false)
const renderState = ref<'loading' | 'ready' | 'error'>('loading')

let renderer: THREE.WebGLRenderer | null = null
let scene: THREE.Scene | null = null
let camera: THREE.PerspectiveCamera | null = null
let controls: OrbitControls | null = null
let resizeObserver: ResizeObserver | null = null
let loadedRoot: THREE.Object3D | null = null
// Envelope of the swept horizontal circles, including narrow side brushes.
// Cache 64 conservative height bands instead of scanning the GLB on every drag.
const profile = Array.from({ length: 64 }, () => ({ r: 0, low: Infinity, high: -Infinity }))
const viewOffset = new THREE.Vector3()
let homeDistance = 0
let orbitDistance = 0
const defaultTarget = new THREE.Vector3()
let modelLoadTimer: ReturnType<typeof globalThis.setTimeout> | null = null
let canRetry = true
let modelLoadRequestId = 0

const supportsFullscreen = Boolean(document.fullscreenEnabled)

function setLoadingState() {
  loading.value = true
  error.value = ''
  renderState.value = 'loading'
  emit('fallback', false)
  if (modelLoadTimer) globalThis.clearTimeout(modelLoadTimer)
}

function setError(message: string, retry = true) {
  canRetry = retry
  modelLoadRequestId++
  loading.value = false
  error.value = message
  renderState.value = 'error'
  emit('fallback', true)
  if (modelLoadTimer) {
    globalThis.clearTimeout(modelLoadTimer)
    modelLoadTimer = null
  }
}

function disposeObject(object: THREE.Object3D) {
  object.traverse((child) => {
    const mesh = child as THREE.Mesh
    if (!mesh.isMesh) return
    mesh.geometry.dispose()
    const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material]
    materials.forEach((material) => {
      Object.values(material).forEach((value) => {
        if (value instanceof THREE.Texture) value.dispose()
      })
      material.dispose()
    })
  })
}

function clearLoadedModel() {
  if (!scene || !loadedRoot) return
  scene.remove(loadedRoot)
  disposeObject(loadedRoot)
  loadedRoot = null
  orbitDistance = homeDistance = 0
}

function frameModel(model: THREE.Object3D) {
  if (!camera || !controls) return
  const bounds = new THREE.Box3().setFromObject(model)
  const size = bounds.getSize(new THREE.Vector3())
  const center = bounds.getCenter(new THREE.Vector3())
  const maxSize = Math.max(size.x, size.y, size.z, .001)

  model.position.x -= center.x
  model.position.y -= bounds.min.y
  model.position.z -= center.z

  defaultTarget.set(0, size.y * .50, 0)
  camera.near = maxSize / 100
  camera.far = maxSize * 100
  camera.updateProjectionMatrix()
  controls.minDistance = maxSize * .78
  controls.maxDistance = maxSize * 5
  resetView()
}

function resetView() {
  if (!camera || !controls) return
  if (!loadedRoot) return
  // The catalog meshes were authored at different angles. Fit actual vertices
  // to the available perspective frustum, including asymmetric side brushes.
  const direction = props.view === 'top' || props.view === 'bottom'
    ? new THREE.Vector3(0, props.view === 'top' ? 1 : -1, .011)
    : /_robot$/i.test(loadedRoot.name)
    ? new THREE.Vector3(-.52, .55, .86)
    : props.modelUrl.includes('/s8-')
    ? new THREE.Vector3(.94, .57, -.45)
    : new THREE.Vector3(.59, .59, .89)
  direction.normalize()
  const right = new THREE.Vector3().crossVectors(camera.up, direction).normalize()
  const up = new THREE.Vector3().crossVectors(direction, right)
  const v = new THREE.Vector3()
  const halfFov = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))
  const width = halfFov * camera.aspect * .79
  const height = halfFov * (/_robot$/i.test(loadedRoot.name) ? .91 : .85)
  homeDistance = controls.minDistance
  orbitDistance = 0
  for (const band of profile) {
    band.r = 0
    band.low = Infinity
    band.high = -Infinity
  }
  loadedRoot.updateMatrixWorld(true)
  loadedRoot.traverse(child => {
    if (!(child instanceof THREE.Mesh)) return
    const positions = child.geometry.getAttribute('position')
    for (let i = 0; i < positions.count; i++) {
      v.fromBufferAttribute(positions, i).applyMatrix4(child.matrixWorld).sub(defaultTarget)
      const extent = Math.max(Math.abs(v.dot(right)) / width, Math.abs(v.dot(up)) / height)
      homeDistance = Math.max(homeDistance, v.dot(direction) + extent)
      const y = defaultTarget.y > 0 ? (v.y / defaultTarget.y + 1) / 2 : 0
      const band = profile[THREE.MathUtils.clamp(Math.floor(y * profile.length), 0, profile.length - 1)]
      band.r = Math.max(band.r, Math.sqrt(v.x * v.x + v.z * v.z))
      band.low = Math.min(band.low, v.y)
      band.high = Math.max(band.high, v.y)
    }
  })
  camera.position.copy(direction).multiplyScalar(homeDistance).add(defaultTarget)
  controls.maxDistance = Math.max(controls.maxDistance, homeDistance * 1.5)
  controls.target.copy(defaultTarget)
  controls.update()
  render()
}

function zoom(multiplier: number) {
  if (!camera || !controls) return
  const distance = THREE.MathUtils.clamp(camera.position.distanceTo(controls.target) * multiplier, controls.minDistance, controls.maxDistance)
  camera.position.sub(controls.target).setLength(distance).add(controls.target)
  controls.update()
}

function rotate(event: KeyboardEvent) {
  if (!camera || !controls) return
  const step = ({ ArrowLeft: -.22, ArrowRight: .22 } as Record<string, number>)[event.key]
  if (!step) return
  event.preventDefault()
  camera.position.sub(controls.target).applyAxisAngle(camera.up, step).add(controls.target)
  controls.update()
}

function loadModel() {
  if (!scene) return
  const requestId = ++modelLoadRequestId
  setLoadingState()
  clearLoadedModel()
  modelLoadTimer = globalThis.setTimeout(() => {
    if (requestId !== modelLoadRequestId) return
    setError('3D 模型加载超时，已保留产品图作为预览。')
  }, 20_000)
  const loader = new GLTFLoader()
  loader.load(
    props.modelUrl,
    (gltf) => {
      if (!scene || requestId !== modelLoadRequestId) {
        disposeObject(gltf.scene)
        return
      }
      // Keep the machine centred. Only detach the known separate dock;
      // single-mesh products and other assemblies retain their original scene.
      const [machine, dock] = gltf.scene.children
      if (gltf.scene.children.length === 2 && /_robot$/i.test(machine.name) && /_dock$/i.test(dock.name)) {
        loadedRoot = machine.removeFromParent()
        disposeObject(dock)
      } else {
        loadedRoot = gltf.scene
      }
      const bounds = new THREE.Box3().setFromObject(loadedRoot)
      const size = bounds.getSize(new THREE.Vector3())
      if (!Number.isFinite(size.x + size.y + size.z) || Math.max(size.x, size.y, size.z) < 0.001) {
        clearLoadedModel()
        setError('3D 模型内容为空，已保留产品图作为预览。')
        return
      }
      scene.add(loadedRoot)
      frameModel(loadedRoot)
      if (modelLoadTimer) {
        globalThis.clearTimeout(modelLoadTimer)
        modelLoadTimer = null
      }
      loading.value = false
      renderState.value = 'ready'
      emit('ready')
    },
    undefined,
    () => {
      if (requestId === modelLoadRequestId) setError('3D 模型暂时无法加载，已保留产品图作为预览。')
    },
  )
}

function resize() {
  if (!canvasHost.value || !renderer || !camera) return
  const { clientWidth, clientHeight } = canvasHost.value
  if (!clientWidth || !clientHeight) return
  renderer.setPixelRatio(Math.min(globalThis.devicePixelRatio || 1, 2))
  renderer.setSize(clientWidth, clientHeight, false)
  const aspect = clientWidth / clientHeight
  const reframed = Math.abs(aspect - camera.aspect) > .04
  camera.aspect = aspect
  camera.updateProjectionMatrix()
  if (reframed && loadedRoot) resetView()
  else render()
}

// For each height band, project every horizontal angle analytically. The
// horizontal extreme is the tangent to its circle; the vertical extrema lie
// at its nearest and farthest points. Refitting only as pitch/aspect changes
// keeps a constant scale around a turn and preserves the user's zoom ratio.
function fitOrbit() {
  if (!camera || !controls || !homeDistance) return
  viewOffset.subVectors(camera.position, controls.target)
  const distance = viewOffset.length()
  if (!distance) return
  const s = THREE.MathUtils.clamp(viewOffset.y / distance, -1, 1)
  const c = Math.sqrt(1 - s * s)
  const halfFov = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))
  const horizontal = Math.hypot(c, 1 / (halfFov * camera.aspect * .91))
  const height = halfFov * (loadedRoot && /_robot$/i.test(loadedRoot.name) ? .935 : .90)
  let fit = homeDistance
  for (const { r, low, high } of profile) {
    if (low > high) continue
    for (const y of [low, high]) {
      fit = Math.max(fit,
        s * y + r * horizontal,
        s * y + c * r + Math.abs(c * y - s * r) / height,
        s * y - c * r + Math.abs(c * y + s * r) / height,
      )
    }
  }
  if (Math.abs(orbitDistance - fit) < 1e-7) return
  const zoomRatio = orbitDistance ? distance / orbitDistance : 1
  orbitDistance = fit
  controls.maxDistance = Math.max(controls.maxDistance, fit * 1.5)
  const adjusted = THREE.MathUtils.clamp(fit * zoomRatio, controls.minDistance, controls.maxDistance)
  camera.position.copy(controls.target).add(viewOffset.setLength(adjusted))
}

function render() {
  if (!renderer || !scene || !camera) return
  fitOrbit()
  renderer.render(scene, camera)
}

function toggleFullscreen() {
  if (!stage.value || !supportsFullscreen) return
  if (document.fullscreenElement) {
    void document.exitFullscreen()
  } else {
    void stage.value.requestFullscreen().catch(() => syncFullscreen())
  }
}

function syncFullscreen() {
  isFullscreen.value = document.fullscreenElement === stage.value
  globalThis.setTimeout(resize, 40)
}

function handleContextLost(event: Event) {
  event.preventDefault()
  setError('图形连接已中断，已切换为产品图。刷新页面后可重试。', false)
}

function initScene() {
  if (!canvasHost.value) return
  try {
    scene = new THREE.Scene()
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('webgl2', { antialias: true, alpha: true, preserveDrawingBuffer: true })
    if (!context) {
      setError('当前浏览器不支持 3D 预览，已显示产品图。', false)
      return
    }
    camera = new THREE.PerspectiveCamera(33, 1, 0.1, 1000)
    renderer = new THREE.WebGLRenderer({ canvas, context, alpha: true })
    renderer.outputColorSpace = THREE.SRGBColorSpace
    renderer.toneMapping = THREE.ACESFilmicToneMapping
    renderer.toneMappingExposure = 1.06
    renderer.domElement.style.width = '100%'
    renderer.domElement.style.height = '100%'
    renderer.domElement.style.display = 'block'
    renderer.domElement.addEventListener('webglcontextlost', handleContextLost, false)
    canvasHost.value.appendChild(renderer.domElement)

    const ambient = new THREE.HemisphereLight('#fffaf2', '#86796e', 2.2)
    scene.add(ambient)
    const key = new THREE.DirectionalLight('#fff7e7', 3.2)
    key.position.set(4, 7, 5)
    scene.add(key)
    const fill = new THREE.DirectionalLight(new THREE.Color(props.accent), 1.4)
    fill.position.set(-5, 3, -4)
    scene.add(fill)

    // A product long page must remain scrollable even above the canvas.
    // Use buttons/pinch for zoom, and keep ordinary wheel/vertical swipes for reading.
    renderer.domElement.addEventListener('wheel', event => {
      if (!event.ctrlKey) event.stopImmediatePropagation()
    }, { capture: true, passive: true })
    controls = new OrbitControls(camera, renderer.domElement)
    renderer.domElement.style.touchAction = 'pan-y'
    controls.addEventListener('change', render)
    controls.enableDamping = false
    controls.enableRotate = true
    controls.enablePan = false
    // Keep a small pole offset so users can inspect the model from every side
    // without OrbitControls becoming unstable when the camera is exactly vertical.
    controls.minPolarAngle = 0.01
    controls.maxPolarAngle = Math.PI - 0.01
    controls.minAzimuthAngle = -Infinity
    controls.maxAzimuthAngle = Infinity
    controls.rotateSpeed = 0.44
    resizeObserver = new ResizeObserver(resize)
    resizeObserver.observe(canvasHost.value)
    document.addEventListener('fullscreenchange', syncFullscreen)
    resize()
    loadModel()
  } catch {
    setError('当前浏览器不支持 3D 预览，已保留产品图作为预览。', false)
  }
}

onMounted(initScene)
watch(() => props.modelUrl, loadModel)
watch(() => props.view, resetView)
onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  document.removeEventListener('fullscreenchange', syncFullscreen)
  if (modelLoadTimer) globalThis.clearTimeout(modelLoadTimer)
  modelLoadRequestId += 1
  clearLoadedModel()
  controls?.removeEventListener('change', render)
  controls?.dispose()
  renderer?.domElement.removeEventListener('webglcontextlost', handleContextLost)
  renderer?.dispose()
  renderer?.domElement.remove()
  controls = null
  renderer = null
  camera = null
  scene = null
})
</script>

<template>
  <section ref="stage" class="product-3d" :data-render-state="renderState" :aria-label="`${productName} 3D 效果`" :aria-busy="loading">
    <div v-if="!error && !loading" class="product-3d__shadow" aria-hidden="true"></div>
    <svg v-if="!error && !loading" class="orbit" viewBox="0 0 560 180" fill="none" stroke="#477e6588" stroke-width="1.3" aria-hidden="true">
      <path d="M153 148 C-95 108 29 28 277 28 C541 28 673 117 375 152" stroke-dasharray="5 6" />
      <path d="M145 140L155 148L142 154M383 144L373 152L385 157" stroke-width="2" stroke-linecap="round" />
    </svg>
    <div
      ref="canvasHost" class="product-3d__canvas" :tabindex="renderState === 'ready' ? 0 : -1"
      :aria-label="`${productName}：拖动或按左右方向键旋转`" @keydown="rotate"
    ></div>
    <div v-if="loading || error" class="state" role="status">
      <img :src="fallbackImage" :alt="productName + ' 产品图'" />
      <div>{{ error || '正在加载 3D 模型…' }} <button v-if="error && canRetry" type="button" @click="loadModel">重新加载</button></div>
    </div>
    <template v-else>
      <div class="toolbar">
        <b><svg width="18" height="18" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linejoin="round" aria-hidden="true"><path d="M12 2L21 7V17L12 22L3 17V7ZM3 7L12 12L21 7M12 12V22"/></svg>360° 互动体验</b>
        <div class="tools">
          <button type="button" aria-label="缩小" @click="zoom(1.22)">−</button>
          <button type="button" aria-label="放大" @click="zoom(.82)">+</button>
          <button type="button" aria-label="重置 3D 视角" @click="emit('home'); resetView()">↺</button>
          <button v-if="supportsFullscreen" type="button" :aria-label="isFullscreen ? '退出全屏' : '全屏查看'" @click="toggleFullscreen">{{ isFullscreen ? '×' : '⛶' }}</button>
        </div>
      </div>
      <p class="hint"><span class="hint-desktop">拖动旋转 · 用 ＋ / － 缩放</span><span class="hint-touch">拖动旋转 · 双指缩放</span></p>
    </template>
  </section>
</template>

<style scoped>
.product-3d { min-height: 455px; position: relative; align-self: stretch; overflow: hidden; isolation: isolate; color: #493326; }
.product-3d:fullscreen { width: 100vw; height: 100vh; min-height: 100vh; background: radial-gradient(ellipse at 50% 72%, #dfc7a9 0, #eadac4 38%, #f4eadb 78%); }
.product-3d__shadow { position: absolute; bottom: 17%; left: 15%; width: 70%; height: 16%; background: radial-gradient(ellipse, #4e362365, #432d1c38 43%, transparent 71%); filter: blur(6px); transform: rotate(-3deg); }
.orbit { stroke: #8b624488; position: absolute; left: 6%; width: 88%; bottom: 16%; height: 41%; pointer-events: none; }
.product-3d__canvas { position: absolute; inset: 7% 0 18%; z-index: 1; cursor: grab; min-height: 0; }
.product-3d__canvas:active { cursor: grabbing; }
.product-3d:not([data-render-state=ready]) .product-3d__canvas { visibility: hidden; }
.toolbar, .tools, .toolbar b { display: flex; align-items: center; gap: 6px; }
.toolbar { position: absolute; left: 19px; right: 19px; top: 15px; justify-content: space-between; z-index: 2; font-size: 12px; letter-spacing: .04em; }
.tools button, .state button { color: inherit; border: 0; border-radius: 32px; background: #fffaf0d9; font-size: 19px; width: 37px; height: 37px; }
.tools button:hover { background: #fffaf0; }
.hint { position: absolute; left: 0; right: 0; bottom: 15%; font-size: 12px; margin: 0; text-align: center; pointer-events: none; }
.hint-touch { display: none; }
@media (hover: none) and (pointer: coarse) {
  .hint-desktop { display: none; }
  .hint-touch { display: inline; }
}
.state { display: grid; position: absolute; inset: 4% 4% 17%; grid-template-rows: minmax(0, 1fr) auto; justify-items: center; text-align: center; font-size: 12px; }
.product-3d[data-render-state=error] .state { inset: 6% 5% 8%; row-gap: 12px; }
.product-3d[data-render-state=error] .state > div { display: grid; justify-items: center; gap: 10px; }
.state img { width: 90%; height: 100%; object-fit: contain; filter: drop-shadow(0 21px 14px #432d1c45); }
.state button { width: auto; padding: 0 13px; font-size: 12px; }
.product-3d:fullscreen .product-3d__canvas { inset: 4% 0 7%; }
.product-3d:fullscreen .hint { bottom: 3%; }
.product-3d:fullscreen .orbit, .product-3d:fullscreen .product-3d__shadow { display: none; }
@media (prefers-reduced-motion: no-preference) {
  .product-3d:not(:fullscreen) .product-3d__canvas:not(:focus-within) { animation: lift 4s ease-in-out infinite alternate; }
  @keyframes lift { from { transform: translateY(-4px); } to { transform: translateY(4px); } }
}
@media (max-width: 750px) {
  .product-3d { min-height: clamp(286px, 87vw, 430px); }
  .tools { gap: 4px; }
  .tools button { width: 32px; height: 32px; }
  .toolbar { inset: 11px 11px auto; font-size: 11px; }
  .hint, .state { font-size: 11px; }
  .hint { bottom: 16%; }
}
</style>
