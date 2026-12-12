import { act, fireEvent, render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { apiJson, authFetch } from '../utils/api'
import History from './History'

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

function response(entries: ReturnType<typeof entry>[], page = 1, total = 2, active = false) {
  return Response.json({
    entries, pagination: { current_page: page, total_pages: total }, has_active_jobs: active,
  })
}

function show() {
  render(<I18nextProvider i18n={i18n}><History /></I18nextProvider>)
}

const fetchMock = vi.mocked(authFetch)
const first = '/api/history/convert?page=1&limit=20&sort=date&order=desc'
const second = first.replace('page=1', 'page=2')
beforeEach(async () => { await i18n.changeLanguage('en') })
afterEach(() => {
  vi.useRealTimers()
  fetchMock.mockReset()
  vi.mocked(apiJson).mockReset()
})

it('pages and sorts the active tab and selects only its visible outputs', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('z'), entry('waiting', 'queued')]))
    .mockResolvedValueOnce(response([entry('a')], 2))
    .mockResolvedValueOnce(response([entry('b')]))
    .mockResolvedValueOnce(response([entry('compressed')]))
  show()
  await screen.findByText('z.png')
  fireEvent.click(screen.getByRole('button', { name: 'Select all' }))
  expect(screen.getByRole('button', { name: 'Deselect all' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Next/ }))
  await screen.findByText('a.png')
  expect(screen.queryByRole('button', { name: /Download selected/i })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: /Filename/i }))
  await screen.findByText('b.png')
  fireEvent.click(screen.getByRole('tab', { name: /Compressions/i }))
  await screen.findByText('compressed.png')
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([
    first, second, first.replace('date&order=desc', 'filename&order=asc'),
    '/api/history/compress?page=1&limit=20&sort=filename&order=asc',
  ])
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

it('polls only the selected page while another page has active jobs', async () => {
  fetchMock.mockResolvedValueOnce(response([entry('first')]))
    .mockResolvedValueOnce(response([entry('last')], 2, 2, true))
    .mockResolvedValueOnce(response([entry('updated')], 2))
  show()
  await screen.findByText('first.png')
  vi.useFakeTimers()
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: /Next/ })) })
  await act(async () => { await vi.advanceTimersByTimeAsync(2500) })
  expect(screen.getByText('updated.png')).toBeInTheDocument()
  await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
  expect(fetchMock.mock.calls.map(([path]) => path)).toEqual([first, second, second])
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
