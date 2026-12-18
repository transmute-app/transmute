import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { apiJson, authFetch } from '../utils/api'
import { downloadBlob } from '../utils/download'
import History from './History'

vi.mock('../utils/download', () => ({ downloadBlob: vi.fn() }))

vi.mock('../utils/api', async importOriginal => ({
  ...await importOriginal<typeof import('../utils/api')>(),
  authFetch: vi.fn(),
  apiJson: vi.fn(),
  getUploadConfig: vi.fn().mockResolvedValue({ max_chunk_size: 0 }),
}))

function entry(id: string, status = 'completed') {
  return {
    id, status, original_filename: id, source_filename: id, media_type: 'png',
    extension: '.png', size_bytes: 1, source_size_bytes: 2, created_at: '2025-01-01',
  }
}

function response(entries: (ReturnType<typeof entry> | ReturnType<typeof batch>)[], page = 1, total = 2, active = false, completed = 2,
  activeCount = entries.filter(row => 'status' in row && (row.status === 'queued' || row.status === 'running')).length) {
  return Response.json({
    entries, completed_count: completed, active_count: activeCount, pagination: { current_page: page, total_pages: total }, has_active_jobs: active,
  })
}

function show() {
  return render(<I18nextProvider i18n={i18n}><History /></I18nextProvider>)
}

const fetchMock = vi.mocked(authFetch)
const first = '/api/history/convert?page=1&limit=20&sort=date&order=desc&grouped=true'
const outputIds = '/api/history/convert/output-ids'
const second = first.replace('page=1', 'page=2')
beforeEach(async () => { await i18n.changeLanguage('en') })
afterEach(() => {
  vi.useRealTimers()
  vi.mocked(downloadBlob).mockClear()
  fetchMock.mockReset()
  vi.mocked(apiJson).mockReset()
})

it('toggles selectable rows on each page, keeps selection on sort and resets it on tab change', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('z'), entry('waiting', 'queued')]))
    .mockResolvedValueOnce(response([entry('a')], 2))
    .mockResolvedValueOnce(Response.json(['z', 'a']))
    .mockResolvedValueOnce(response([entry('b')]))
    .mockResolvedValueOnce(Response.json(['z', 'b']))
    .mockResolvedValueOnce(response([entry('compressed')]))
  show()
  await screen.findByText('z.png')
  fireEvent.click(screen.getByRole('button', { name: 'Select this page' }))
  expect(screen.getByRole('button', { name: 'Deselect this page' })).toBeInTheDocument()
  expect(screen.getByText('Cancel 1 Job')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  await screen.findByText('a.png')
  expect(screen.queryByText('Cancel 1 Job')).toBeNull()
  expect(screen.getByText('Download 1 File')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Select this page' }))
  expect(screen.getByText('Download 2 Files')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Deselect this page' }))
  expect(screen.getByText('Download 1 File')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Filename/i }))
  await screen.findByText('b.png')
  expect(screen.getByText('Download 1 File')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('tab', { name: /Compressions/i }))
  await screen.findByText('compressed.png')
  expect(screen.queryByText('Download 1 File')).toBeNull()
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
    first, second, outputIds, first.replace('date&order=desc', 'filename&order=asc'), outputIds,
    '/api/history/compress?page=1&limit=20&sort=filename&order=asc&grouped=true',
  ])
})

it('keeps the current page visible and disables its actions until the next page arrives', async () => {
  let finish!: (r: Response) => void
  fetchMock.mockResolvedValueOnce(response([entry('first')]))
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  show()
  const filename = await screen.findByText('first.png')
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  expect(filename).toBeInTheDocument()
  expect(screen.getByText('Page 1 of 2')).toBeInTheDocument()
  expect(screen.getByTitle('Delete')).toBeDisabled()
  expect(screen.getByTitle('Download')).toBeDisabled()
  expect(screen.getByRole('button', { name: 'Select' })).toBeDisabled()
  await act(async () => finish(response([entry('second')], 2)))
  expect(screen.getByText('second.png')).toBeInTheDocument()
  expect(screen.getByTitle('Delete')).toBeEnabled()
})

it('ignores a late page response after switching tabs', async () => {
  let finish!: (r: Response) => void
  fetchMock.mockResolvedValueOnce(response([entry('first')]))
    .mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    .mockResolvedValueOnce(response([entry('compressed')]))
  show()
  await screen.findByText('first.png')
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  fireEvent.click(screen.getByRole('tab', { name: /Compressions/i }))
  await screen.findByText('compressed.png')
  await act(async () => finish(response([entry('stale')], 2)))
  expect(screen.queryByText('stale.png')).toBeNull()
  expect(screen.getByText('compressed.png')).toBeInTheDocument()
})

it('refills the page after a deletion and returns to the last available page', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('first')]))
    .mockResolvedValueOnce(response([entry('last')], 2))
    .mockResolvedValueOnce(Response.json({}))
    .mockResolvedValueOnce(response([], 2, 1))
    .mockResolvedValueOnce(response([entry('first')], 1, 1))
  show()
  await screen.findByText('first.png')
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  await screen.findByText('last.png')
  fireEvent.click(screen.getByTitle('Delete'))
  await screen.findByText('first.png')
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
    first, second, '/api/conversions/last', second, first,
  ])
  expect(screen.queryByRole('button', { name: /Next/ })).toBeNull()
})

it('keeps valid off-page selections while polling the selected page', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('first')]))
    .mockResolvedValueOnce(response([entry('last')], 2, 2, true))
    .mockResolvedValueOnce(Response.json(['first', 'last']))
    .mockResolvedValueOnce(response([entry('updated')], 2))
    .mockResolvedValueOnce(Response.json(['first', 'updated']))
  show()
  await screen.findByText('first.png')
  fireEvent.click(screen.getByRole('button', { name: 'Select' }))
  vi.useFakeTimers()
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Next/ })) })
  await act(async () => { await vi.advanceTimersByTimeAsync(2500) })
  expect(screen.getByText('updated.png')).toBeInTheDocument()
  expect(screen.getByText('Download 1 File')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Select' })).toBeInTheDocument()
  await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([first, second, outputIds, second, outputIds])
})

it.each(['convert', 'compress'])('cancels a running %s job and offers retry', async mode => {
  if (mode === 'compress') fetchMock.mockResolvedValueOnce(response([]))
  fetchMock.mockResolvedValueOnce(response([entry('active', 'running')]))
    .mockResolvedValueOnce(response([entry('active', 'cancelled')]))
  show()
  if (mode === 'compress') fireEvent.click(await screen.findByRole('tab', { name: /Compressions/i }))
  fireEvent.click(await screen.findByTitle('Cancel'))
  expect(await screen.findByTitle('Retry')).toBeInTheDocument()
  expect(screen.queryByTitle('Cancel')).toBeNull()
  const route = mode === 'compress' ? 'compression-jobs' : 'jobs'
  expect(apiJson).toHaveBeenCalledWith(`/api/${route}/active/cancel`, { method: 'POST' })
})

it('downloads all 145 outputs as a single ZIP without fetching the other seven pages', async () => {
  const ids = Array.from({ length: 145 }, (_, i) => String(i))
  fetchMock.mockResolvedValueOnce(response([entry('queued', 'queued')], 1, 8, true, ids.length))
    .mockResolvedValueOnce(Response.json(ids))
    .mockResolvedValueOnce(new Response('zip'))
  show()
  fireEvent.click(await screen.findByText('Select all completed (145)'))
  fireEvent.click(await screen.findByText('Download 145 Files'))
  await screen.findByText('Download 145 Files')
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([first, '/api/history/convert/output-ids', '/api/files/batch'])
  expect(JSON.parse(String(fetchMock.mock.calls[2][1]?.body))).toEqual({ file_ids: ids })
  expect(downloadBlob).toHaveBeenCalledOnce()
  fireEvent.click(screen.getByText('Deselect all'))
  expect(screen.queryByText('Download 145 Files')).toBeNull()
})

it('deletes across compression pages and retains only failed selections for retry', async () => {
  fetchMock.mockResolvedValueOnce(response([]))
    .mockResolvedValueOnce(response([entry('first')]))
    .mockResolvedValueOnce(response([entry('last')], 2))
    .mockResolvedValueOnce(Response.json(['first', 'last']))
    .mockResolvedValueOnce(new Response(null, { status: 500 }))
    .mockResolvedValueOnce(Response.json({}))
    .mockResolvedValueOnce(response([], 2, 1, false, 1))
    .mockResolvedValueOnce(response([entry('first')], 1, 1, false, 1))
  show()
  fireEvent.click(await screen.findByRole('tab', { name: 'Compressions' }))
  await screen.findByText('first.png')
  fireEvent.click(screen.getByRole('button', { name: 'Select' }))
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  await screen.findByText('last.png')
  fireEvent.click(screen.getByRole('button', { name: 'Select' }))
  fireEvent.click(screen.getByText('Delete 2 Files'))
  expect(screen.getByRole('alertdialog')).toHaveAccessibleName('Delete 2 Files')
  fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }))
  await screen.findByText('first.png')
  expect(fetchMock).toHaveBeenCalledWith('/api/compressions/first', { method: 'DELETE' })
  expect(fetchMock).toHaveBeenCalledWith('/api/compressions/last', { method: 'DELETE' })
  expect(screen.getByText('Delete failed')).toBeInTheDocument()
  expect(screen.getByText('Delete 1 File')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Deselect' })).toBeInTheDocument()
})

it('prunes expired selections during polling even when a new output keeps the count unchanged', async () => {
  const remaining = Array.from({ length: 21 }, (_, i) => String(i))
  const visible = remaining.slice(0, 20).map(id => entry(id))
  fetchMock.mockResolvedValueOnce(response(visible, 1, 2, true, 22))
    .mockResolvedValueOnce(Response.json([...remaining, 'expired']))
    .mockResolvedValueOnce(response(visible, 1, 2, false, 22))
    .mockResolvedValueOnce(Response.json([...remaining, 'new']))
    .mockResolvedValueOnce(new Response('zip'))
  vi.useFakeTimers()
  await act(async () => { show() })
  await act(async () => { fireEvent.click(screen.getByText('Select all completed (22)')) })
  expect(screen.getByText('Download 22 Files')).toBeInTheDocument()
  await act(async () => { await vi.advanceTimersByTimeAsync(2500) })
  await act(async () => { fireEvent.click(screen.getByText('Download 21 Files')) })
  expect(JSON.parse(String(fetchMock.mock.lastCall?.[1]?.body))).toEqual({ file_ids: remaining })
  expect(downloadBlob).toHaveBeenCalledOnce()
})

it('refreshes after a batch 404 so the remaining selection can be retried without polling', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('keep')], 1, 2, false, 3))
    .mockResolvedValueOnce(Response.json(['keep', 'expired', 'off-page']))
    .mockResolvedValueOnce(new Response(null, { status: 404 }))
    .mockResolvedValueOnce(response([entry('keep')]))
    .mockResolvedValueOnce(Response.json(['keep', 'off-page']))
    .mockResolvedValueOnce(new Response('zip'))
  show()
  fireEvent.click(await screen.findByText('Select all completed (3)'))
  fireEvent.click(await screen.findByText('Download 3 Files'))
  fireEvent.click(await screen.findByText('Download 2 Files'))
  await screen.findByText('Download 2 Files')
  expect(JSON.parse(String(fetchMock.mock.lastCall?.[1]?.body))).toEqual({ file_ids: ['keep', 'off-page'] })
  expect(downloadBlob).toHaveBeenCalledOnce()
})

it.each(['convert', 'compress'])('cancels active %s jobs across all pages while preserving output selections', async mode => {
  const ids = Array.from({ length: 145 }, (_, i) => String(i))
  const rows = [entry('result'), entry('failed', 'failed'), entry('cancelled', 'cancelled')]
  if (mode === 'compress') fetchMock.mockResolvedValueOnce(response([]))
  fetchMock.mockResolvedValueOnce(response(rows, 1, 8, true, 1, ids.length))
    .mockResolvedValueOnce(Response.json(ids))
    .mockResolvedValueOnce(response(rows, 1, 8, false, 1))
  let finish!: (cancelled: string[]) => void
  vi.mocked(apiJson).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
  show()
  if (mode === 'compress') fireEvent.click(await screen.findByRole('tab', { name: 'Compressions' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Select' }))
  fireEvent.click(screen.getByText('Select all active (145)'))
  fireEvent.click(await screen.findByText('Cancel 145 Jobs'))
  expect(screen.getByText('Cancelling…')).toBeDisabled()
  expect(screen.getByText('Delete 1 File')).toBeDisabled()
  expect(fetchMock.mock.lastCall?.[0]).toBe(`/api/history/${mode}/active-ids`)
  expect(apiJson).toHaveBeenCalledWith(`/api/${mode === 'compress' ? 'compression-jobs' : 'jobs'}/cancel`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ job_ids: ids }),
  })
  await act(async () => finish(ids))
  expect(screen.queryByText('Cancel 145 Jobs')).toBeNull()
  expect(screen.getByText('Download 1 File')).toBeEnabled()
  expect(screen.getByText('Delete 1 File')).toBeEnabled()
})

it('keeps cancellation separate from download and drops jobs that finished off-page', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('first', 'queued'), entry('finished', 'running'), entry('output')], 1, 2, true))
    .mockResolvedValueOnce(new Response('zip'))
    .mockResolvedValueOnce(response([entry('second', 'running')], 2, 2, true, 2, 2))
    .mockResolvedValueOnce(Response.json(['first', 'second']))
    .mockResolvedValueOnce(Response.json(['output', 'new']))
    .mockResolvedValueOnce(response([entry('second', 'cancelled')], 2))
    .mockResolvedValueOnce(Response.json(['output', 'new']))
  vi.mocked(apiJson).mockResolvedValueOnce(['first', 'second'])
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Select this page' }))
  fireEvent.click(screen.getByText('Download 1 File'))
  await screen.findByText('Download 1 File')
  expect(JSON.parse(String(fetchMock.mock.lastCall?.[1]?.body))).toEqual({ file_ids: ['output'] })
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  await screen.findByText('second.png')
  await screen.findByText('Cancel 1 Job')
  fireEvent.click(screen.getByRole('button', { name: 'Select' }))
  fireEvent.click(screen.getByText('Cancel 2 Jobs'))
  await screen.findByTitle('Retry')
  expect(JSON.parse(String(vi.mocked(apiJson).mock.lastCall?.[1]?.body))).toEqual({ job_ids: ['first', 'second'] })
  expect(screen.getByText('Download 1 File')).toBeEnabled()
})

it('keeps remaining active jobs selected after a cancellation error', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('first', 'queued'), entry('second', 'running')], 1, 1, true))
    .mockResolvedValueOnce(response([entry('first', 'running'), entry('second', 'cancelled')], 1, 1, true))
  vi.mocked(apiJson).mockRejectedValueOnce(new Error('Network error'))
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Select all' }))
  fireEvent.click(screen.getByText('Cancel 2 Jobs'))
  await screen.findByText('Could not cancel all jobs. Please try again.')
  expect(await screen.findByText('Cancel 1 Job')).toBeEnabled()
  expect(screen.queryByText('Failed', { selector: 'tbody *' })).toBeNull()
})

function batch(id: string, outputs: string[], active: string[] = []) {
  return {
    batch_id: id, submitted_at: '2026-12-15 12:30:00', source_filename: `${id}.jpg`,
    file_count: outputs.length + active.length, output_ids: outputs, active_ids: active,
    failed_count: 0, running_count: active.length, cancelled_count: 0,
  }
}

it('downloads just one batch and selects its active jobs separately from completed files', async () => {
  const outputs = Array.from({ length: 145 }, (_, i) => `output-${i}`)
  const entries = [batch('cove', outputs, ['running']), batch('winter', ['other'])]
  fetchMock.mockResolvedValueOnce(response(entries, 1, 1, false, 146, 1))
    .mockResolvedValueOnce(new Response('zip'))
  show()
  const summary = await screen.findByRole('button', { name: /cove.jpg/, expanded: false })
  expect(summary).toHaveAttribute('aria-expanded', 'false')
  expect(summary).toHaveTextContent('Batch of 146 files')
  expect(summary.closest('tr')).toHaveTextContent('145/146')
  fireEvent.click(screen.getByTitle('Download 145 Files'))
  await waitFor(() => expect(downloadBlob).toHaveBeenCalledOnce())
  expect(JSON.parse(String(fetchMock.mock.lastCall?.[1]?.body))).toEqual({ file_ids: outputs })
  fireEvent.click(screen.getAllByTitle('Select batch')[0])
  expect(screen.getByText('Cancel 1 Job')).toBeEnabled()
  expect(screen.getByText('Delete 145 Files')).toBeEnabled()
  fireEvent.click(screen.getByTitle('Deselect batch'))
  expect(screen.queryByText('Delete 145 Files')).toBeNull()
  expect(screen.queryByText('Cancel 1 Job')).toBeNull()
})

it('pages expanded files independently and keeps their selection when collapsed', async () => {
  const outputs = Array.from({ length: 21 }, (_, i) => String(i))
  fetchMock.mockResolvedValueOnce(response([batch('cove', outputs)], 1, 1, false, 21))
    .mockResolvedValueOnce(response(outputs.slice(0, 20).map(id => entry(id)), 1, 2, false, 21))
    .mockResolvedValueOnce(response([entry('20')], 2, 2, false, 21))
  show()
  const summary = await screen.findByRole('button', { name: /cove.jpg/, expanded: false })
  fireEvent.click(summary)
  fireEvent.click(await screen.findByRole('button', { name: 'Select this page' }))
  expect(screen.getByTitle('Select batch')).toHaveAttribute('aria-pressed', 'mixed')
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  await screen.findByText('20.png')
  expect(fetchMock.mock.lastCall?.[0]).toBe('/api/history/convert?limit=20&sort=date&order=desc&batch_id=cove&page=2')
  fireEvent.click(screen.getByRole('button', { name: 'Select' }))
  fireEvent.click(summary)
  expect(screen.queryByText('20.png')).toBeNull()
  expect(screen.getByTitle('Deselect batch')).toHaveAttribute('aria-pressed', 'true')
  expect(screen.getByText('Delete 21 Files')).toBeEnabled()
})

it('scopes select-all and expanded results to the filters and clears hidden selections', async () => {
  const matches = [batch('cove', ['one'])]
  fetchMock.mockResolvedValueOnce(response([entry('unrelated')]))
    .mockResolvedValueOnce(response(matches))
    .mockResolvedValueOnce(response(matches))
    .mockResolvedValueOnce(Response.json(['one', 'two']))
    .mockResolvedValueOnce(response([entry('one')], 1, 1))
    .mockResolvedValueOnce(response([entry('unrelated')]))
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Select' }))
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'cove & sun' } })
  await screen.findByText('cove.jpg')
  expect(screen.queryByText('Delete 1 File')).toBeNull()
  fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'completed' } })
  fireEvent.click(await screen.findByText('Select all completed (2)'))
  await screen.findByText('Delete 2 Files')
  const query = 'search=cove+%26+sun&status=completed'
  expect(fetchMock.mock.lastCall?.[0]).toBe(`${outputIds}?${query}`)
  fireEvent.click(screen.getByText('cove.jpg'))
  await screen.findByText('one.png')
  expect(fetchMock.mock.lastCall?.[0]).toContain(`&${query}&batch_id=cove&page=1`)
  fireEvent.click(screen.getByText('Clear'))
  await screen.findByText('unrelated.png')
  expect(screen.queryByText('Delete 2 Files')).toBeNull()
  expect(fetchMock.mock.lastCall?.[0]).toBe(first)
})

it('sorts expanded files without moving the batch to another history page', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('single')]))
    .mockResolvedValueOnce(response([batch('winter', ['a', 'b'])], 2))
    .mockResolvedValueOnce(response([entry('b'), entry('a')], 1, 1))
    .mockResolvedValueOnce(response([entry('a'), entry('b')], 1, 1))
  show()
  fireEvent.click(await screen.findByRole('button', { name: /Next/ }))
  fireEvent.click(await screen.findByText('winter.jpg'))
  await screen.findByText('b.png')
  fireEvent.click(screen.getByRole('button', { name: /Format/ }))
  await waitFor(() => expect(screen.getAllByTitle('Download')[0]).toBeEnabled())
  expect(fetchMock.mock.lastCall?.[0]).toBe('/api/history/convert?limit=20&sort=type&order=asc&batch_id=winter&page=1')
  expect(screen.getByText('Page 2 of 2')).toBeInTheDocument()
})

it('refreshes expanded files when a different job enters the running filter', async () => {
  fetchMock.mockResolvedValueOnce(response([]))
    .mockResolvedValueOnce(response([batch('cove', [], ['a'])], 1, 1, true, 0, 1))
    .mockResolvedValueOnce(response([entry('a', 'running')], 1, 1, true, 0))
    .mockResolvedValueOnce(response([batch('cove', [], ['b'])], 1, 1, true, 0, 1))
    .mockResolvedValueOnce(response([entry('b', 'running')], 1, 1, true, 0))
  vi.useFakeTimers()
  await act(async () => { show() })
  await act(async () => { fireEvent.change(screen.getByRole('combobox'), { target: { value: 'running' } }) })
  await act(async () => { fireEvent.click(screen.getByText('cove.jpg')) })
  fireEvent.click(screen.getByTitle('Select batch'))
  expect(screen.getByText('a.png')).toBeInTheDocument()
  await act(async () => { await vi.advanceTimersByTimeAsync(2500) })
  expect(screen.getByText('b.png')).toBeInTheDocument()
  expect(screen.queryByText('Cancel 1 Job')).toBeNull()
})

it('restores both grouping choices on the first request after reopening Jobs', async () => {
  fetchMock.mockImplementation(async () => response([entry('one')], 1, 1))
  const toggle = () => screen.getByRole('button', { name: 'Group by batch' })
  let view = show()
  await screen.findByText('one.png')
  for (const grouped of [false, true]) {
    fireEvent.click(toggle())
    view.unmount()
    fetchMock.mockClear()
    view = show()
    await screen.findByText('one.png')
    expect(toggle()).toHaveAttribute('aria-pressed', String(grouped))
    expect(fetchMock.mock.calls[0][0]).toBe(first.replace('grouped=true', `grouped=${grouped}`))
  }
})

it('can still toggle grouping when the browser blocks storage', async () => {
  const read = vi.spyOn(localStorage, 'getItem').mockImplementation(() => { throw new Error('blocked') })
  const write = vi.spyOn(localStorage, 'setItem').mockImplementation(() => { throw new Error('blocked') })
  try {
    fetchMock.mockResolvedValueOnce(response([batch('winter', ['one', 'two'])], 1, 1))
      .mockResolvedValueOnce(response([entry('one'), entry('two')], 1, 1))
    show()
    await screen.findByTitle('Select batch')
    const toggle = screen.getByRole('button', { name: 'Group by batch' })
    fireEvent.click(toggle)
    await screen.findByText('one.png')
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
  } finally {
    read.mockRestore()
    write.mockRestore()
  }
})

it('keeps the same selected outputs when switching between batches and individual files', async () => {
  const summary = batch('winter', ['one', 'two'])
  fetchMock.mockResolvedValueOnce(response([summary], 1, 1))
    .mockResolvedValueOnce(response([entry('one'), entry('two')], 1, 1))
    .mockResolvedValueOnce(response([summary], 1, 1))
  show()
  fireEvent.click(await screen.findByTitle('Select batch'))
  const grouping = screen.getByRole('button', { name: 'Group by batch' })
  expect(grouping).toHaveAttribute('aria-pressed', 'true')
  fireEvent.click(grouping)
  await screen.findByText('one.png')
  expect(fetchMock.mock.lastCall?.[0]).toBe(first.replace('grouped=true', 'grouped=false'))
  expect(grouping).toHaveAttribute('aria-pressed', 'false')
  expect(screen.getByText('Download 2 Files')).toBeEnabled()
  fireEvent.click(screen.getAllByRole('button', { name: 'Deselect' })[0])
  fireEvent.click(grouping)
  expect(await screen.findByTitle('Select batch')).toHaveAttribute('aria-pressed', 'mixed')
  expect(screen.getByText('Download 1 File')).toBeEnabled()
})

it('dismisses bulk deletion without changing the selection or deleting any files', async () => {
  fetchMock.mockResolvedValueOnce(response([batch('winter', ['one', 'two'])], 1, 1))
  show()
  fireEvent.click(await screen.findByTitle('Select batch'))
  fireEvent.click(screen.getByText('Delete 2 Files'))
  const dialog = screen.getByRole('alertdialog')
  expect(dialog).toHaveAccessibleName('Delete 2 Files')
  fireEvent.keyDown(dialog, { key: 'Escape' })
  expect(screen.queryByRole('alertdialog')).toBeNull()
  expect(screen.getByText('Download 2 Files')).toBeEnabled()
  expect(fetchMock).toHaveBeenCalledOnce()
})

it('lets users retry an expanded batch in place after a network failure', async () => {
  fetchMock.mockResolvedValueOnce(response([batch('winter', ['one'])], 1, 1, false, 1))
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(response([entry('one')], 1, 1, false, 1))
  show()
  fireEvent.click(await screen.findByText('winter.jpg'))
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  expect(await screen.findByText('one.png')).toBeInTheDocument()
  expect(fetchMock.mock.calls[1][0]).toBe(fetchMock.mock.calls[2][0])
})
