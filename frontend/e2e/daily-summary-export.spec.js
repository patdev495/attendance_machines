import { test as base, expect } from '@playwright/test'
import { spawn } from 'node:child_process'
import { writeFile, rm, mkdir } from 'node:fs/promises'
import { basename, join, resolve } from 'node:path'

const runtime = process.env.ATTENDANCE_E2E_DIR
const holdFile = join(runtime, 'hold-save')

const test = base.extend({
  backend: [async ({ playwright }, use) => {
    let child
    let exited
    let output = ''
    const http = await playwright.request.newContext()
    const start = async () => {
      const interpreter = process.platform === 'win32' ? '../.venv/Scripts/python.exe' : '../.venv/bin/python'
      child = spawn(resolve(interpreter), ['-u', 'backend/tests/export_e2e_server.py'], {
        cwd: resolve('..'), env: { ...process.env, PYTHONIOENCODING: 'utf-8' }, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'],
      })
      output = `pid=${child.pid}; cwd=${process.cwd()}; runtime=${runtime}\n`
      exited = new Promise(resolve => child.on('exit', resolve))
      child.stdout.on('data', data => { output += data })
      child.stderr.on('data', data => { output += data })
      await expect.poll(async () => {
        if (child.exitCode !== null) throw new Error(output)
        return http.get('http://127.0.0.1:8019/openapi.json', { timeout: 1000 }).then(r =>
          r.headers()['x-attendance-test-run'] === basename(runtime) ? r.status() : 0,
        ).catch(error => {
          output += `${error.message}\n`
          return 0
        })
      }, { timeout: 20000 }).toBe(200).catch(error => {
        throw new Error(`${output}\n${error.message}`)
      })
    }
    const stop = async () => {
      await rm(holdFile, { force: true })
      child.stdin.write('stop\n')
      await exited
    }
    await mkdir(runtime, { recursive: true })
    try {
      await start()
      await use({ start, stop })
    } finally {
      await stop()
      await http.dispose()
    }
  }, { scope: 'worker', auto: true }],
})

async function openSummary(page) {
  await page.goto('/summary')
  await page.locator('#startDateInput').fill('2026-11-25')
  await page.locator('#startDateInput').dispatchEvent('change')
  await page.locator('#endDateInput').fill('2026-11-25')
  await page.locator('#endDateInput').dispatchEvent('change')
}

test.afterEach(async () => {
  await rm(holdFile, { force: true })
})

test('a busy tab does not adopt or download another tab’s export', async ({ page, context }) => {
  await writeFile(holdFile, 'hold')
  await openSummary(page)
  const started = page.waitForResponse(r => r.url().endsWith('view_mode=both') && r.request().method() === 'POST')
  await page.locator('.export-btn').click()
  await started
  const other = await context.newPage()
  await openSummary(other)
  await other.locator('.export-btn').click()
  await expect(other.getByText('Another export is running. Please try again later.', { exact: true })).toBeVisible()
  await expect(other.locator('.export-btn')).toBeEnabled()
  await other.close()
})

test('reloading a tab resumes its own export and downloads its result', async ({ page }) => {
  await writeFile(holdFile, 'hold')
  await openSummary(page)
  const started = page.waitForResponse(r => r.url().includes('/api/daily-summary/export?') && r.request().method() === 'POST')
  await page.locator('.export-btn').click()
  const job = await (await started).json()
  await page.reload()
  await expect(page.locator('.export-btn')).toBeDisabled()
  const download = page.waitForEvent('download')
  const transfer = page.waitForResponse(r => r.url().includes('/export/download?') && new URL(r.url()).searchParams.get('job_id') === job.job_id)
  await rm(holdFile, { force: true })
  expect((await transfer).status()).toBe(200)
  expect((await download).suggestedFilename()).toMatch(/\.xlsx$/)
  await expect(page.locator('.export-btn')).toBeEnabled()
})

test('reloading after handoff does not download the result again', async ({ page }) => {
  await openSummary(page)
  const downloads = []
  page.on('download', download => downloads.push(download))
  const download = page.waitForEvent('download')
  await page.locator('.export-btn').click()
  await download
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Export file handed off.')
  await page.reload()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Export file handed off.')
  expect(downloads).toHaveLength(1)
})

test('cancelling an export waits for the worker to stop before enabling export', async ({ page }) => {
  await writeFile(holdFile, 'hold')
  await openSummary(page)
  await page.locator('.export-btn').click()
  await expect(page.getByRole('button', { name: 'Cancel export', exact: true })).toBeVisible()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Saving the Excel workbook')
  await page.getByRole('button', { name: 'Cancel export', exact: true }).click()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Cancelling export')
  await expect(page.locator('.export-btn')).toBeDisabled()
  await rm(holdFile, { force: true })
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Export cancelled.')
  await expect(page.locator('.export-btn')).toBeEnabled()
})

test('a server restart reports the lost attempt and allows a new export', async ({ page, backend }) => {
  await writeFile(holdFile, 'hold')
  await openSummary(page)
  await page.locator('.export-btn').click()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Saving the Excel workbook')
  await backend.stop()
  await backend.start()
  await page.reload()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('This export is no longer available. Please export again.')
  await page.reload()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('This export is no longer available. Please export again.')
  await expect(page.locator('.export-btn')).toBeEnabled()
  const download = page.waitForEvent('download')
  await page.locator('.export-btn').click()
  await download
})

test('a temporary status connection failure does not complete the export', async ({ page }) => {
  await writeFile(holdFile, 'hold')
  await openSummary(page)
  await page.route('**/api/daily-summary/export/status?*', route => route.abort('failed'))
  await page.locator('.export-btn').click()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Connection lost. Reconnecting')
  await expect(page.locator('.export-btn')).toBeDisabled()
  const download = page.waitForEvent('download')
  await page.unroute('**/api/daily-summary/export/status?*')
  await rm(holdFile, { force: true })
  await download
})

test('tabs sharing a copied session can only hand off one file', async ({ page }) => {
  await writeFile(holdFile, 'hold')
  await openSummary(page)
  await page.locator('.export-btn').click()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Saving the Excel workbook')
  const opened = page.waitForEvent('popup')
  await page.evaluate(() => window.open('/summary', '_blank'))
  const other = await opened
  await expect(other.locator('.export-btn')).toBeDisabled()
  const downloads = []
  page.on('download', download => downloads.push(download))
  other.on('download', download => downloads.push(download))
  await rm(holdFile, { force: true })
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Export file handed off.')
  await expect(other.locator('.daily-summary-feature [role=status]')).toContainText('Export file handed off.')
  expect(downloads).toHaveLength(1)
  await other.close()
})

test('reload hands off a ready result when the previous download request never reached the server', async ({ page }) => {
  await openSummary(page)
  await page.route('**/api/daily-summary/export/download?*', route => route.abort('failed'))
  await page.locator('.export-btn').click()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('The download was interrupted.')
  await page.unroute('**/api/daily-summary/export/download?*')
  const downloads = []
  page.on('download', download => downloads.push(download))
  await page.reload()
  await expect(page.locator('.daily-summary-feature [role=status]')).toContainText('Export file handed off.')
  expect(downloads).toHaveLength(1)
})
