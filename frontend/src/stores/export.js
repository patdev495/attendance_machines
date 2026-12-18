import { defineStore } from 'pinia'
import { computed, onScopeDispose, ref } from 'vue'
import { dailySummaryApi } from '@/features/daily_summary/api.js'
import { i18n } from '@/i18n'
import { useNotificationStore } from '@/stores/notification'

const STORAGE_KEY = 'daily-summary-export:v1'
const ACTIVE = new Set(['accepted', 'running', 'cancelling', 'downloading'])

export const useExportStore = defineStore('export', () => {
  const job = ref(null)
  const error = ref(null)
  const starting = ref(false)
  const transferring = ref(false)
  const reconnecting = ref(false)
  const requestingCancel = ref(false)
  const notify = useNotificationStore()
  const t = key => i18n.global.t(key)
  let timer = null
  let controller = null
  let generation = 0
  let attemptedDownload = false

  const isRunning = computed(() => starting.value || transferring.value || ACTIVE.has(job.value?.state))
  const progress = computed(() => job.value?.progress || 0)
  const canCancel = computed(() => !requestingCancel.value && ['accepted', 'running'].includes(job.value?.state))
  const currentStep = computed(() => {
    if (reconnecting.value) return t('export.lifecycle.reconnecting')
    if (!job.value) return t('export.lifecycle.checking')
    if (job.value.state === 'running') return t(`export.lifecycle.steps.${job.value.current_step}`)
    return t(`export.lifecycle.${job.value.state}`)
  })

  function remember() {
    try {
      if (job.value?.job_id) {
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ jobId: job.value.job_id }))
      } else {
        sessionStorage.removeItem(STORAGE_KEY)
      }
    } catch {
      // Export remains usable when the browser disables session storage.
    }
  }

  function stop() {
    clearTimeout(timer)
    timer = null
    controller?.abort()
    controller = null
    generation += 1
  }

  function schedule(jobId, run) {
    clearTimeout(timer)
    timer = setTimeout(() => poll(jobId, run), 1500)
  }

  async function handOff(jobId, run) {
    attemptedDownload = true
    remember()
    transferring.value = true
    try {
      const response = await dailySummaryApi.downloadExport(jobId)
      if (run !== generation) return
      const url = URL.createObjectURL(response.data)
      const link = document.createElement('a')
      link.href = url
      link.download = response.headers['content-disposition']?.match(/filename="?([^";]+)"?/)?.[1] || 'Attendance.xlsx'
      document.body.append(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      job.value = { ...job.value, state: 'consumed' }
    } catch (cause) {
      if (run !== generation) return
      if ([409, 410].includes(cause.response?.status)) {
        schedule(jobId, run)
      } else {
        error.value = t('export.lifecycle.download_failed')
      }
    } finally {
      if (run === generation) transferring.value = false
    }
  }

  async function poll(jobId, run) {
    controller = new AbortController()
    try {
      const { data } = await dailySummaryApi.getExportStatus(jobId, controller.signal)
      if (run !== generation || jobId !== job.value?.job_id) return
      job.value = data
      error.value = null
      reconnecting.value = false
      if (ACTIVE.has(data.state)) {
        schedule(jobId, run)
      } else if (data.state === 'ready' && !attemptedDownload) {
        await handOff(jobId, run)
      } else if (data.state === 'failed') {
        error.value = t('export.lifecycle.failed')
      }
    } catch (cause) {
      if (run !== generation) return
      if (cause.response?.status === 404) {
        job.value = null
        // Keep the ID until a new export replaces it so another reload still
        // explains the lost attempt instead of silently forgetting it.
        error.value = t('export.lifecycle.not_found')
      } else if (cause.code !== 'ERR_CANCELED') {
        reconnecting.value = true
        schedule(jobId, run)
      }
    } finally {
      if (run === generation) starting.value = false
    }
  }

  async function start(params) {
    if (isRunning.value) return
    stop()
    const run = generation
    starting.value = true
    error.value = null
    reconnecting.value = false
    try {
      const { data } = await dailySummaryApi.startExport(params)
      if (run !== generation) return
      job.value = data
      attemptedDownload = false
      remember()
      await poll(data.job_id, run)
    } catch (cause) {
      if (run !== generation) return
      if (cause.response?.status === 409) {
        notify.warn(t('export.busy'))
      } else {
        error.value = t('export.lifecycle.failed')
      }
    } finally {
      if (run === generation) starting.value = false
    }
  }

  async function cancel() {
    if (!canCancel.value) return
    const jobId = job.value.job_id
    stop()
    const run = generation
    requestingCancel.value = true
    try {
      const { data } = await dailySummaryApi.cancelExport(jobId)
      if (run !== generation) return
      job.value = data
      error.value = null
      schedule(jobId, run)
    } catch (cause) {
      if (run !== generation) return
      if (cause.response?.status !== 409) error.value = t('export.lifecycle.cancel_failed')
      await poll(jobId, run)
    } finally {
      if (run === generation) requestingCancel.value = false
    }
  }

  function restore() {
    try {
      const saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || 'null')
      if (!saved?.jobId || typeof saved.jobId !== 'string') return
      job.value = { job_id: saved.jobId, state: 'accepted' }
      // The server decides whether a result was claimed; a lost request may
      // never have reached it. Reload can still hand off an unclaimed result.
      attemptedDownload = false
      starting.value = true
      poll(saved.jobId, generation)
    } catch {
      remember()
    }
  }

  restore()
  onScopeDispose(stop)
  return { job, error, isRunning, progress, currentStep, canCancel, start, cancel }
})
