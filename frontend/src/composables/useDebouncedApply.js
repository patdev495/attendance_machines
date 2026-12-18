import { onUnmounted } from 'vue'

export function useDebouncedApply(apply) {
  let timer = null

  function cancel() {
    clearTimeout(timer)
    timer = null
  }

  function applyNow() {
    cancel()
    apply()
  }

  function schedule() {
    cancel()
    timer = setTimeout(applyNow, 400)
  }

  onUnmounted(cancel)
  return { applyNow, schedule, cancel }
}
