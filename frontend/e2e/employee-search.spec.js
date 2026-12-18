import { test, expect } from '@playwright/test'

test('Employees can apply an exact code with Enter and export that same search', async ({ page }) => {
  await page.clock.install()
  const requests = []
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname !== '/api/employees') return route.fulfill({ json: {} })
    if (url.searchParams.has('search')) requests.push(Object.fromEntries(url.searchParams))
    const items = url.searchParams.get('search_mode') === 'exact_id' && url.searchParams.get('search') === 'NY001'
      ? [{ employee_id: '001', emp_name: 'Matching Employee' }]
      : []
    return route.fulfill({ json: { items, total_count: items.length, total_pages: 1 } })
  })
  await page.goto('/employees')
  await page.getByRole('combobox', { name: 'Employee search mode' }).selectOption('exact_id', { timeout: 3000 })
  const input = page.getByRole('textbox', { name: 'Search employee' })
  await input.fill('NY001')
  await input.press('Enter')
  await expect(page.getByText('Matching Employee', { exact: true })).toBeVisible()
  await expect(page.locator('a[href*="/api/employees/export"]')).toHaveAttribute('href', /search=NY001&search_mode=exact_id/)
  await page.clock.runFor(500)
  expect(requests).toHaveLength(1)
  expect(requests[0]).toMatchObject({ search: 'NY001', search_mode: 'exact_id', page: '1' })
})

test('Raw Logs discards an older prefix search and restores the filter after Live Mode', async ({ page }) => {
  await page.routeWebSocket('**/api/logs/live/ws', () => {})
  const requests = []
  let releaseOld
  const waitForNew = new Promise(resolve => { releaseOld = resolve })
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/machines') return route.fulfill({ json: [] })
    if (url.pathname !== '/api/logs') return route.fulfill({ json: {} })
    const term = url.searchParams.get('employee_id')
    if (term) requests.push(Object.fromEntries(url.searchParams))
    if (term === 'OLD') await waitForNew
    const items = term ? [{ id: term, employee_id: term, emp_name: `Employee ${term}`,
      attendance_time: '2026-09-10T08:00:00', machine_ip: '192.0.2.1' }] : []
    await route.fulfill({ json: { items, total_count: items.length, total_pages: 1 } }).catch(error => {
      if (term !== 'OLD') throw error
    })
  })

  try {
    await page.goto('/logs')
    const mode = page.getByRole('combobox', { name: 'Employee search mode' })
    await mode.selectOption('id_prefix', { timeout: 3000 })
    const input = page.getByRole('textbox', { name: 'Search employee' })
    await input.fill('OLD')
    await input.press('Enter')
    await expect.poll(() => requests.map(req => req.employee_id)).toEqual(['OLD'])
    const canceled = page.waitForEvent('requestfailed', {
      predicate: req => new URL(req.url()).searchParams.get('employee_id') === 'OLD',
    })
    await input.fill('NEW')
    await input.press('Enter')
    await expect(page.getByText('Employee NEW')).toBeVisible()
    await canceled
    releaseOld()
    await expect(page.getByText('Employee OLD')).toHaveCount(0)
    expect(requests[1]).toMatchObject({ employee_id: 'NEW', search_mode: 'id_prefix', page: '1' })

    await page.getByRole('button', { name: 'LIVE MODE' }).click()
    await expect(mode).toHaveCount(0)
    await page.getByRole('button', { name: 'LIVE: ON' }).click()
    await expect(mode).toHaveValue('id_prefix')
    await expect(page.getByText('Employee NEW')).toBeVisible()
  } finally {
    releaseOld()
  }
})

test('Daily Summary waits for IME and opens details for the canonical Employee code', async ({ page }) => {
  await page.clock.install()
  const searches = []
  const details = []
  await page.route('**/api/**', route => {
    const url = new URL(route.request().url())
    if (url.pathname === '/api/daily-summary/unique-shifts') return route.fulfill({ json: [] })
    if (url.pathname === '/api/daily-summary/detail') {
      details.push(Object.fromEntries(url.searchParams))
      return route.fulfill({ json: [] })
    }
    if (url.pathname !== '/api/daily-summary') return route.fulfill({ json: {} })
    const term = url.searchParams.get('employee_id')
    if (term) searches.push(Object.fromEntries(url.searchParams))
    const items = term === '王' ? [{ employee_id: 'E012', emp_name: 'Matching Employee', attendance_date: '2026-09-10' }] : []
    return route.fulfill({ json: { items, total_count: items.length, total_pages: 1 } })
  })

  await page.goto('/summary')
  const input = page.getByRole('textbox', { name: 'Search employee' })
  await input.waitFor({ timeout: 3000 })
  await input.evaluate(element => {
    element.dispatchEvent(new CompositionEvent('compositionstart', { bubbles: true }))
    element.value = 'wang'
    element.dispatchEvent(new InputEvent('input', { bubbles: true, isComposing: true }))
    element.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, isComposing: true }))
  })
  await page.clock.runFor(500)
  expect(searches).toEqual([])
  await input.evaluate(element => {
    element.value = '王'
    element.dispatchEvent(new CompositionEvent('compositionend', { bubbles: true, data: '王' }))
  })
  await input.press('Enter')
  await expect(page.getByText('Matching Employee', { exact: true })).toBeVisible()
  await page.clock.runFor(500)
  expect(searches).toHaveLength(1)
  expect(searches[0]).toMatchObject({ employee_id: '王', search_mode: 'contains', page: '1' })

  await page.getByRole('row').filter({ hasText: 'Matching Employee' }).getByRole('button').click()
  await expect.poll(() => details).toEqual([{ employee_id: 'E012', work_date: '2026-09-10', exact_employee: 'true' }])
})
