import { nextTick, onBeforeUnmount, onMounted, shallowRef, watch } from 'vue'
import { products, type RobotProduct } from './product-catalog'

const prefix = '#/products/'

type RouteOptions = {
  authenticated: () => boolean
  restoring: () => boolean
  requestAccess: (id: string) => void
  onView: (id: string) => void
}

// Keep the conversation mounted. Only the product identifier belongs in the
// URL: no messages, session identifiers, drafts or personal data in history.
export function useProductRoute(options: RouteOptions) {
  const product = shallowRef<RobotProduct | null>(null)
  const browser = globalThis.window
  const { history, location, document } = browser
  let origin: {
    scroll: number
    chatTop: number | undefined
    focus: Element | null
    title: string
    restoration: ScrollRestoration
    pushed: boolean
  } | null = null
  let afterReturn: (() => void) | undefined

  function restore() {
    if (!origin) return
    const previous = origin
    origin = null
    product.value = null
    document.title = previous.title
    history.scrollRestoration = previous.restoration
    const complete = afterReturn
    afterReturn = undefined
    void nextTick(() => {
      if (product.value) return
      browser.scrollTo({ top: previous.scroll, behavior: 'instant' })
      const stage = document.querySelector<HTMLElement>('#agent-desk')
      if (stage && previous.chatTop !== undefined) stage.scrollTop = previous.chatTop
      if (previous.focus instanceof browser.HTMLElement && previous.focus.isConnected) {
        previous.focus.focus({ preventScroll: true })
      }
      complete?.()
    })
  }

  function show(target: RobotProduct, pushed: boolean) {
    if (product.value?.id === target.id) return
    origin ??= {
      scroll: browser.scrollY,
      chatTop: document.querySelector('#agent-desk')?.scrollTop,
      focus: document.activeElement,
      title: document.title,
      restoration: history.scrollRestoration,
      pushed,
    }
    history.scrollRestoration = 'manual'
    product.value = target
    document.title = target.name + ' | 智扫通'
    options.onView(target.id)
    void nextTick(() => {
      if (!product.value) return
      browser.scrollTo({ top: 0, behavior: 'instant' })
      document.querySelector<HTMLElement>('[data-product-page]')?.focus({ preventScroll: true })
    })
  }

  function clearRoute() {
    if (location.hash.startsWith(prefix)) history.replaceState(null, '', location.pathname + location.search)
    restore()
  }

  function sync() {
    if (options.restoring()) return
    if (!location.hash.startsWith(prefix)) return restore()
    const target = products.find(item => prefix + item.id === location.hash)
    if (!target || !options.authenticated()) {
      clearRoute()
      if (target) options.requestAccess(target.id)
      return
    }
    // A reload or a pasted link has no in-memory source to navigate back to.
    show(target, history.state?.catalogEntry === true && !initialLoad)
  }

  function open(id: string) {
    const target = products.find(item => item.id === id)
    if (!target || target.id === product.value?.id) return
    if (!options.authenticated()) return options.requestAccess(target.id)
    if (product.value) history.replaceState(history.state, '', prefix + id)
    else history.pushState({ catalogEntry: true }, '', prefix + id)
    show(target, true)
  }

  function close(complete?: () => void) {
    if (!origin) return
    afterReturn = complete
    if (origin.pushed && history.state?.catalogEntry === true) history.back()
    else clearRoute()
  }

  let initialLoad = true
  function restoreDeepLink() {
    if (options.restoring()) return
    sync()
    initialLoad = false
  }
  watch(options.restoring, restoreDeepLink)
  watch(options.authenticated, allowed => {
    if (!allowed && product.value) clearRoute()
  })
  onMounted(() => {
    restoreDeepLink()
    browser.addEventListener('hashchange', sync)
  })
  onBeforeUnmount(() => {
    browser.removeEventListener('hashchange', sync)
    if (origin) {
      history.scrollRestoration = origin.restoration
      document.title = origin.title
    }
  })
  return { product, open, close }
}
