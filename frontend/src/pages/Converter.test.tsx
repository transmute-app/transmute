import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import Converter from './Converter'
import * as api from '../utils/api'

function renderConverter() {
  return render(
    <I18nextProvider i18n={i18n}>
      <MemoryRouter>
        <Converter />
      </MemoryRouter>
    </I18nextProvider>,
  )
}

function urlFromFetchInput(input: RequestInfo | URL) {
  if (typeof input === 'string') return input
  if (input instanceof URL) return input.toString()
  return input.url
}

function urlMatchesPath(input: RequestInfo | URL, path: string) {
  const url = urlFromFetchInput(input)
  return url === path || url.endsWith(path)
}

function createDataTransfer(files: File[] = [], text = '', opts: { populateItemsFromFiles?: boolean; itemsOnly?: boolean } = {}) {
  const fileList = opts.itemsOnly ? [] : [...files]
  const items: { kind: string; type: string; file?: File; getAsFile?: () => File | null }[] = []
  const itemsList: { add(file: File): null; length: number; [Symbol.iterator](): Iterator<typeof items[number]> } = {
    add(file: File) {
      fileList.push(file)
      items.push({ kind: 'file', type: file.type, file, getAsFile: () => file })
      return null
    },
    get length() { return items.length },
    [Symbol.iterator]() { return items[Symbol.iterator]() },
  }
  const dt = {
    files: Object.assign(fileList, {
      length: fileList.length,
      item(i: number) { return fileList[i] ?? null },
    }) as unknown as FileList,
    items: itemsList as unknown as DataTransferItemList,
    getData(type: string) { return type === 'text/plain' ? text : '' },
    setData(type: string, value: string) { if (type === 'text/plain') text = value },
  }

  if (opts.populateItemsFromFiles) {
    for (const file of files) {
      items.push({ kind: 'file', type: file.type, file, getAsFile: () => file })
    }
  }
  return dt as unknown as DataTransfer
}

function dispatchPaste(dt: DataTransfer) {
  const event = new Event('paste', { bubbles: true })
  Object.defineProperty(event, 'clipboardData', { value: dt })
  fireEvent(document.body, event)
}

function dispatchDrop(dropZone: HTMLElement, dt: DataTransfer) {
  const event = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'dataTransfer', { value: dt })
  fireEvent(dropZone, event)
}

const pasteFiles = (files: File[]) => dispatchPaste(createDataTransfer(files))
const pasteItems = (files: File[]) =>
  dispatchPaste(createDataTransfer(files, '', { populateItemsFromFiles: true, itemsOnly: true }))
const pasteText = (text: string) => dispatchPaste(createDataTransfer([], text))
const dropFiles = (dropZone: HTMLElement, files: File[]) => dispatchDrop(dropZone, createDataTransfer(files))

function selectFilesViaInput(input: HTMLInputElement, files: File[]) {
  Object.defineProperty(input, 'files', { value: files, configurable: true })
  Object.defineProperty(input, 'value', {
    value: files.length > 0 ? `C:\\fakepath\\${files[0].name}` : '',
    configurable: true,
    writable: true,
  })
  fireEvent.change(input)
}

const findDropZone = () => document.querySelector('input[type="file"]')!.closest('label')!
const findFileInput = () => document.querySelector('input[type="file"]') as HTMLInputElement

function makeUploadResponse(filename: string, id: string) {
  return {
    metadata: {
      id,
      original_filename: filename,
      media_type: 'text',
      extension: '.txt',
      size_bytes: 12,
      created_at: '2026-07-25T00:00:00Z',
      compatible_formats: { txt: ['md'] },
    },
  }
}

function defaultFetchResponse(url: string): Response | undefined {
  if (url === '/api/settings') return new Response(JSON.stringify({ auto_download: false }), { status: 200 })
  if (url === '/api/default-formats') return new Response(JSON.stringify({ defaults: [], aliases: {} }), { status: 200 })
  if (url === '/api/default-qualities') return new Response(JSON.stringify({ defaults: [] }), { status: 200 })
  if (url === '/api/compressors') return new Response(JSON.stringify({ compressors: [] }), { status: 200 })
  if (url === '/api/default-compression-levels') return new Response(JSON.stringify({ defaults: [] }), { status: 200 })
  if (url === '/api/files/url') return new Response(JSON.stringify({ files: [] }), { status: 200 })
  return undefined
}

describe('Converter drop-zone interactions', () => {
  let fetchSpy: ReturnType<typeof vi.spyOn>

  beforeEach(async () => {
    await i18n.changeLanguage('en')
    fetchSpy = vi.spyOn(window, 'fetch').mockImplementation(async (input) => {
      const url = urlFromFetchInput(input)
      const defaultResponse = defaultFetchResponse(url)
      if (defaultResponse) return defaultResponse
      if (urlMatchesPath(input, '/api/files')) {
        return new Response(JSON.stringify(makeUploadResponse('pasted.txt', 'file-1')), { status: 200 })
      }
      return new Response(null, { status: 404 })
    })
  })

  afterEach(() => { vi.restoreAllMocks() })

  const fileUploadCount = () =>
    fetchSpy.mock.calls.filter(([input]: [RequestInfo | URL]) => urlMatchesPath(input, '/api/files')).length

  function stallFileUpload() {
    let resolveUpload!: (value: Response) => void
    const uploadPromise = new Promise<Response>((resolve) => { resolveUpload = resolve })
    fetchSpy.mockImplementation(async (input: RequestInfo | URL) => {
      const url = urlFromFetchInput(input)
      if (urlMatchesPath(input, '/api/files')) return uploadPromise
      const r = defaultFetchResponse(url)
      if (r) return r
      return new Response(null, { status: 404 })
    })
    return () => resolveUpload(new Response(JSON.stringify(makeUploadResponse('first.txt', 'file-1')), { status: 200 }))
  }

  it('imports files once after saved defaults arrive in Strict Mode', async () => {
    let finish!: (response: Response) => void
    const request = new Promise<Response>(resolve => { finish = resolve })
    fetchSpy.mockImplementation(async (input: RequestInfo | URL) => {
      const url = urlFromFetchInput(input)
      if (url === '/api/default-formats') return request
      return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
    })
    const file = {
      ...makeUploadResponse('photo.heic', 'photo-1').metadata,
      extension: '.heic',
      media_type: 'heic',
      compatible_formats: { jpeg: [], apng: [] },
    }
    render(
      <StrictMode>
        <I18nextProvider i18n={i18n}>
          <MemoryRouter initialEntries={[{ pathname: '/', state: { files: [file] } }]}>
            <Converter />
          </MemoryRouter>
        </I18nextProvider>
      </StrictMode>,
    )
    expect(screen.queryByTitle('heic → apng')).toBeNull()
    finish(Response.json({ defaults: [{ input_format: 'heic', output_format: 'jpeg' }], aliases: {} }))
    await screen.findByTitle('heic → jpeg')
    expect(screen.getAllByTitle('heic → jpeg')).toHaveLength(1)
    expect(fileUploadCount()).toBe(0)
  })

  it.each([
    ['jpeg', 'jpeg'],
    ['pdf', 'apng'],
    [null, 'apng'],
  ])('preselects a compatible output when the saved default is %s', async (preferred, expected) => {
    let finishDefaults!: (response: Response) => void
    const defaultsRequest = new Promise<Response>(resolve => { finishDefaults = resolve })
    fetchSpy.mockImplementation(async (input: RequestInfo | URL) => {
      const url = urlFromFetchInput(input)
      if (url === '/api/default-formats') return defaultsRequest
      if (url === '/api/files') {
        const { metadata } = makeUploadResponse('photo.heic', 'photo-1')
        return Response.json({ metadata: {
          ...metadata, extension: '.heic', media_type: 'heic', compatible_formats: { jpeg: [], apng: [] },
        } })
      }
      return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
    })

    renderConverter()
    pasteFiles([new File(['photo'], 'photo.heic')])
    await waitFor(() => expect(fileUploadCount()).toBe(1))
    finishDefaults(Response.json({
      defaults: preferred ? [{ input_format: 'heic', output_format: preferred }] : [],
      aliases: {},
    }))

    const selection = await screen.findByTitle(`heic → ${expected}`)
    fireEvent.click(selection)
    const alternative = expected === 'jpeg' ? 'apng' : 'jpeg'
    fireEvent.click(screen.getByRole('button', { name: alternative }))
    expect(screen.getByTitle(`heic → ${alternative}`)).toBeTruthy()
  })

  it('applies the webvideo default per playlist item and allows individual overrides', async () => {
    fetchSpy.mockImplementation(async (input: RequestInfo | URL) => {
      const url = urlFromFetchInput(input)
      if (url === '/api/default-formats') return Response.json({
        defaults: [
          { input_format: 'webvideo', output_format: 'mp3' },
          { input_format: 'mp4', output_format: 'webm' },
        ],
        aliases: {},
      })
      if (url === '/api/files/url') return Response.json({
        files: ['first', 'second', 'silent'].map(id => ({
          ...makeUploadResponse(`${id}.mp4`, id).metadata,
          media_type: 'webvideo', extension: 'mp4',
          compatible_formats: id === 'silent' ? { mp4: [], webm: [] } : { mp3: [], mp4: [], webm: [] },
        })),
      })
      return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
    })

    renderConverter()
    fireEvent.change(screen.getByPlaceholderText('URL for Transmute to grab'), {
      target: { value: 'https://example.com/playlist' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    const selections = await screen.findAllByTitle('webvideo → mp3')
    expect(selections).toHaveLength(2)
    expect(screen.getByTitle('webvideo → webm')).toBeTruthy()
    fireEvent.click(selections[0])
    fireEvent.click(screen.getByRole('button', { name: 'mp4' }))
    expect(screen.getByTitle('webvideo → mp4')).toBeTruthy()
    expect(screen.getByTitle('webvideo → mp3')).toBeTruthy()
  })

  const downloadError = 'Failed to download from supported site: HTTP Error 403: Forbidden'
  it.each([
    [downloadError, downloadError],
    ['File has no supported conversions for the detected media type', 'Ignored 1 file with no supported conversions.'],
  ])('shows the appropriate URL import message for %s', async (detail, message) => {
    fetchSpy.mockImplementation(async (input: RequestInfo | URL) => {
      const url = urlFromFetchInput(input)
      if (url === '/api/files/url') return new Response(JSON.stringify({ detail }), { status: 422 })
      return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
    })
    renderConverter()
    fireEvent.change(screen.getByPlaceholderText('URL for Transmute to grab'), {
      target: { value: 'https://example.com/video' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText(message)).toBeTruthy()
  })

  describe('paste handling', () => {
    it('uploads pasted files via POST with a FormData body', async () => {
      renderConverter()
      pasteFiles([new File(['hello world'], 'pasted.txt', { type: 'text/plain' })])

      await screen.findByText('pasted.txt')
      const fileCalls = fetchSpy.mock.calls.filter(([input]: [RequestInfo | URL]) => urlMatchesPath(input, '/api/files'))
      expect(fileCalls).toHaveLength(1)
      const [, init] = fileCalls[0]
      expect(init?.method).toBe('POST')
      expect(init?.body).toBeInstanceOf(FormData)
    })

    it('uploads screenshot-style image blobs surfaced only via clipboard.items', async () => {
      renderConverter()
      pasteItems([new File([new Uint8Array([1, 2, 3, 4])], 'image.png', { type: 'image/png' })])

      await screen.findByText('pasted.txt')
      expect(fileUploadCount()).toBe(1)
    })

    it('de-duplicates when the same file appears in both clipboard.files and clipboard.items', async () => {
      renderConverter()
      const file = new File(['hello world'], 'shared.txt', { type: 'text/plain' })
      dispatchPaste(createDataTransfer([file], '', { populateItemsFromFiles: true }))

      await screen.findByText('pasted.txt')
      expect(fileUploadCount()).toBe(1)
    })

    it('ignores empty and text-only pastes (no file or URL upload)', async () => {
      renderConverter()
      pasteFiles([])
      pasteText('https://example.com/file.txt')

      expect(fileUploadCount()).toBe(0)
      expect(fetchSpy.mock.calls.some(([input]: [RequestInfo | URL]) => urlMatchesPath(input, '/api/files/url'))).toBe(false)
    })

    it('starts a parallel upload batch when pasted files arrive while an upload is in progress', async () => {
      const resolveUpload = stallFileUpload()
      renderConverter()

      pasteFiles([new File(['first'], 'first.txt', { type: 'text/plain' })])
      pasteFiles([new File(['second'], 'second.txt', { type: 'text/plain' })])

      expect(fileUploadCount()).toBe(2)
      resolveUpload()
    })

    it('shows an upload progress bar while a file is uploading and removes it afterwards', async () => {
      const resolveUpload = stallFileUpload()
      renderConverter()
      const dropZone = findDropZone()

      pasteFiles([new File(['first'], 'first.txt', { type: 'text/plain' })])

      const bar = await screen.findByRole('progressbar')
      expect(dropZone).toContainElement(bar)
      expect(bar.getAttribute('aria-valuenow')).toBe('0')

      resolveUpload()
      await waitFor(() => expect(screen.queryByRole('progressbar')).toBeNull())
    })

    it.each([0, 1])('aggregates overlapping chunked uploads when batch %i finishes first', async (firstToFinish) => {
      vi.spyOn(api, 'getUploadConfig').mockResolvedValue({ max_chunk_size: 2 })
      const uploads: {
        report: (bytes: number) => void
        finish: () => void
      }[] = []
      vi.spyOn(api, 'chunkedUpload').mockImplementation((file, chunkSize, onProgress) =>
        new Promise((resolve) => {
          uploads.push({
            report: (bytes) => onProgress?.({
              bytesUploaded: bytes,
              totalBytes: file.size,
              chunksUploaded: bytes / chunkSize,
              totalChunks: Math.ceil(file.size / chunkSize),
            }),
            finish: () => resolve(makeUploadResponse(file.name, file.name)),
          })
        }),
      )
      await act(async () => { renderConverter() })
      const percent = () => screen.getByRole('progressbar').getAttribute('aria-valuenow')

      pasteFiles([new File(['1234'], 'first.txt')])
      act(() => uploads[0].report(2))
      expect(percent()).toBe('50')

      pasteFiles([new File(['123456789012'], 'second.txt')])
      expect(percent()).toBe('13')
      expect(screen.getByText('Uploading 2 files...')).toBeTruthy()
      act(() => uploads[1].report(6))
      expect(percent()).toBe('50')

      await act(async () => {
        uploads[firstToFinish].report(firstToFinish === 0 ? 4 : 12)
        uploads[firstToFinish].finish()
      })
      expect(percent()).toBe(firstToFinish === 0 ? '63' : '88')
      expect(screen.getByText('Uploading 1 file...')).toBeTruthy()
      expect(findFileInput().disabled).toBe(true)

      const remaining = 1 - firstToFinish
      act(() => uploads[remaining].report(remaining === 0 ? 4 : 12))
      expect(percent()).toBe('100')
      await act(async () => { uploads[remaining].finish() })
      expect(screen.queryByRole('progressbar')).toBeNull()
      expect(findFileInput().disabled).toBe(false)

      // A later upload starts with fresh totals, not the previous session's bytes.
      pasteFiles([new File(['1234'], 'third.txt')])
      expect(percent()).toBe('0')
      act(() => uploads[2].report(2))
      expect(percent()).toBe('50')
      await act(async () => { uploads[2].finish() })
      expect(screen.queryByRole('progressbar')).toBeNull()
    })

    it('keeps another upload visible when an overlapping batch fails', async () => {
      const responses: ((response: Response) => void)[] = []
      fetchSpy.mockImplementation(async (input: RequestInfo | URL) => {
        if (urlMatchesPath(input, '/api/files')) {
          return new Promise<Response>((resolve) => { responses.push(resolve) })
        }
        return defaultFetchResponse(urlFromFetchInput(input)) ?? new Response(null, { status: 404 })
      })
      renderConverter()
      pasteFiles([new File(['first'], 'first.txt')])
      pasteFiles([new File(['second'], 'second.txt')])

      await act(async () => {
        responses[0](new Response(JSON.stringify({ detail: 'Upload failed' }), { status: 500 }))
      })
      expect(screen.getByRole('progressbar')).toBeTruthy()
      expect(screen.getByText('Uploading 1 file...')).toBeTruthy()
      expect(findFileInput().disabled).toBe(true)

      await act(async () => {
        responses[1](new Response(JSON.stringify(makeUploadResponse('second.txt', 'file-2')), { status: 200 }))
      })
      expect(screen.queryByRole('progressbar')).toBeNull()
      expect(findFileInput().disabled).toBe(false)
    })
  })

  it('moves focus and selection together when changing mode with the keyboard', () => {
    renderConverter()
    const convert = screen.getByRole('tab', { name: 'Convert' })
    const compress = screen.getByRole('tab', { name: 'Compress' })
    fireEvent.keyDown(convert, { key: 'ArrowRight' })
    expect(compress).toHaveFocus()
    expect(compress).toHaveAttribute('aria-selected', 'true')
    fireEvent.keyDown(compress, { key: 'ArrowLeft' })
    expect(convert).toHaveFocus()
    expect(convert).toHaveAttribute('aria-selected', 'true')
  })

  it('limits Escape to the open picker or URL field before clearing the queue', async () => {
    renderConverter()
    pasteFiles([new File(['text'], 'pasted.txt')])
    const filename = await screen.findByText('pasted.txt')
    const quality = screen.getByTitle('Quality: default')
    fireEvent.click(quality)
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
    expect(quality).toHaveFocus()
    expect(quality).toHaveAttribute('aria-expanded', 'false')
    fireEvent.keyDown(screen.getByRole('textbox'), { key: 'Escape' })
    expect(filename).toBeInTheDocument()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(filename).not.toBeInTheDocument()
  })

  describe('drag-and-drop handling', () => {
    it('uploads files dropped onto the drop zone', async () => {
      renderConverter()
      dropFiles(findDropZone(), [new File(['hello world'], 'dropped.txt', { type: 'text/plain' })])

      await screen.findByText('pasted.txt')
      expect(fileUploadCount()).toBe(1)
    })

    it('toggles the drag-over highlight across dragover/dragleave', () => {
      renderConverter()
      const dropZone = findDropZone()

      fireEvent(dropZone, new Event('dragover', { bubbles: true, cancelable: true }))
      expect(dropZone.className).toContain('bg-primary/10')

      fireEvent(dropZone, new Event('dragleave', { bubbles: true }))
      expect(dropZone.className).not.toContain('bg-primary/10')
    })

    it('clears the drag-over highlight after a drop', async () => {
      renderConverter()
      const dropZone = findDropZone()

      fireEvent(dropZone, new Event('dragover', { bubbles: true, cancelable: true }))
      expect(dropZone.className).toContain('bg-primary/10')

      dropFiles(dropZone, [new File(['hello world'], 'dropped.txt', { type: 'text/plain' })])
      await screen.findByText('pasted.txt')
      expect(findDropZone().className).not.toContain('bg-primary/10')
    })
  })

  describe('file-select handling', () => {
    it('uploads files chosen via the hidden file input and clears the input', async () => {
      renderConverter()
      selectFilesViaInput(findFileInput(), [new File(['hello world'], 'chosen.txt', { type: 'text/plain' })])

      await screen.findByText('pasted.txt')
      expect(fileUploadCount()).toBe(1)
      expect(findFileInput().value).toBe('')
    })

    it('ignores an empty file selection', async () => {
      renderConverter()
      selectFilesViaInput(findFileInput(), [])
      expect(fileUploadCount()).toBe(0)
    })
  })

  it('shares a persistent ID across submission waves and uses a new one for the next batch', async () => {
    let uploads = 0
    const batches: string[] = []
    fetchSpy.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlFromFetchInput(input)
      if (url === '/api/files') return Response.json(makeUploadResponse(`file-${++uploads}.txt`, String(uploads)))
      if (url === '/api/jobs' && init?.method === 'POST') {
        const { id, batch_id } = JSON.parse(String(init.body))
        batches.push(batch_id)
        return Response.json({ id: `job-${id}`, source_file_id: id, status: 'queued' })
      }
      return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
    })

    renderConverter()
    pasteFiles(Array.from({ length: 10 }, (_, i) => new File(['data'], `${i}.txt`)))
    fireEvent.click(await screen.findByRole('button', { name: /Convert 10 Files/ }))
    await waitFor(() => expect(batches).toHaveLength(10))
    expect(batches[0]).toMatch(/^[a-f0-9]{32}$/)
    expect(new Set(batches).size).toBe(1)
    pasteFiles([new File(['a'], 'a.txt'), new File(['b'], 'b.txt')])
    fireEvent.click(await screen.findByRole('button', { name: /Convert 2 Files/ }))
    await waitFor(() => expect(batches).toHaveLength(12))
    expect(batches[10]).toBeTruthy()
    expect(batches[10]).toBe(batches[11])
    expect(batches[10]).not.toBe(batches[0])
  })

  describe('batch cancellation', () => {
    it('stops further submissions and includes jobs still being created when cancelled', async () => {
      let uploads = 0
      let finish!: () => void
      const inFlight = new Promise<void>(resolve => { finish = resolve })
      const submitted: string[] = []
      let cancelled: string[] = []
      fetchSpy.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = urlFromFetchInput(input)
        if (url === '/api/files') return Response.json(makeUploadResponse(`file-${++uploads}.txt`, String(uploads)))
        if (url === '/api/jobs' && init?.method === 'POST') {
          const source = JSON.parse(String(init.body)).id
          const id = `job-${source}`
          submitted.push(id)
          await inFlight
          return Response.json({ id, source_file_id: source, status: 'queued' })
        }
        if (url === '/api/jobs/cancel') {
          cancelled = JSON.parse(String(init?.body)).job_ids
          return Response.json(cancelled)
        }
        return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
      })

      renderConverter()
      pasteFiles(Array.from({ length: 10 }, (_, i) => new File(['data'], `${i}.txt`)))
      fireEvent.click(await screen.findByRole('button', { name: /Convert 10 Files/ }))
      fireEvent.click(await screen.findByText('Cancel batch'))
      expect(screen.getByText('Cancelling…')).toBeDisabled()
      await act(async () => finish())
      expect(submitted.length).toBeLessThan(10)
      expect(cancelled.sort()).toEqual(submitted.sort())
      expect(screen.getAllByTitle('Cancelled')).toHaveLength(submitted.length)
      expect(screen.getByRole('button', { name: /Convert 10 Files/ })).toBeEnabled()
      expect(screen.queryByText('Cancel batch')).toBeNull()
    })

    it('keeps a completed result and ignores a stale poll after cancellation', async () => {
      let uploads = 0
      let polls = 0
      let finish!: (response: Response) => void
      const stale = new Promise<Response>(resolve => { finish = resolve })
      const jobs = ['1', '2'].map(id => ({
        id: `job-${id}`, source_file_id: id, status: 'running', output_format: 'txt',
      }))
      fetchSpy.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = urlFromFetchInput(input)
        if (url === '/api/files') return Response.json(makeUploadResponse(`file-${++uploads}.txt`, String(uploads)))
        if (url === '/api/jobs' && init?.method === 'POST') {
          return Response.json(jobs.find(job => job.source_file_id === JSON.parse(String(init.body)).id))
        }
        if (url === '/api/jobs/cancel') return Response.json(['job-1'])
        if (url === '/api/jobs') {
          if (++polls === 1) return stale
          return Response.json({ jobs: [
            { ...jobs[0], status: 'cancelled' },
            { ...jobs[1], status: 'completed', output_file_id: 'result' },
          ] })
        }
        return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
      })

      renderConverter()
      pasteFiles([new File(['a'], 'a.txt'), new File(['b'], 'b.txt')])
      fireEvent.click(await screen.findByRole('button', { name: /Convert 2 Files/ }))
      await screen.findByText('2 jobs running')
      fireEvent.click(screen.getByText('Cancel batch'))
      await screen.findByText('Completed (1)')
      await act(async () => finish(Response.json({ jobs })))
      expect(screen.getByTitle('Cancelled')).toBeInTheDocument()
      expect(screen.getByTitle('Download')).toBeEnabled()
      expect(screen.queryByText('Cancel batch')).toBeNull()
      expect(screen.getByRole('button', { name: /Convert 1 File/ })).toBeEnabled()
    })

    it('only cancels tracked jobs of each kind and keeps failed requests available for retry', async () => {
      let uploads = 0
      const cancelled: string[][] = []
      const convert = { id: 'convert-1', source_file_id: '1', status: 'running' }
      const compress = { id: 'compress-2', source_file_id: '2', status: 'queued' }
      fetchSpy.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = urlFromFetchInput(input)
        if (url === '/api/compressors') return Response.json({ compressors: [
          { supported_formats: ['text'], formats_with_compression_levels: [], compression_levels: [] },
        ] })
        if (url === '/api/files') return Response.json(makeUploadResponse(`file-${++uploads}.txt`, String(uploads)))
        if (url === '/api/jobs' || url === '/api/compression-jobs') {
          const job = url === '/api/jobs' ? convert : compress
          if (init?.method === 'POST') return Response.json(job)
          return Response.json({ jobs: [job, { ...job, id: 'unrelated' }] })
        }
        if (url.endsWith('/cancel')) {
          const ids = JSON.parse(String(init?.body)).job_ids
          cancelled.push(ids)
          if (url === '/api/compression-jobs/cancel' && cancelled.length === 2) {
            return new Response(null, { status: 500 })
          }
          return Response.json(ids)
        }
        return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
      })

      renderConverter()
      pasteFiles([new File(['a'], 'a.txt')])
      fireEvent.click(await screen.findByRole('button', { name: /Convert 1 File/ }))
      await screen.findByText('1 job running')
      fireEvent.click(screen.getByRole('tab', { name: 'Compress' }))
      pasteFiles([new File(['b'], 'b.txt')])
      fireEvent.click(await screen.findByRole('button', { name: /Compress 1 File/ }))
      await screen.findByText('2 jobs running')
      fireEvent.click(screen.getByText('Cancel batch'))
      await screen.findByText('Could not cancel all jobs. Please try again.')
      expect(cancelled).toEqual([['convert-1'], ['compress-2']])
      expect(screen.getByText('1 job running')).toBeInTheDocument()
      fireEvent.click(screen.getByText('Cancel batch'))
      await waitFor(() => expect(screen.queryByText('Cancel batch')).toBeNull())
      expect(cancelled[2]).toEqual(['compress-2'])
      expect(screen.getAllByTitle('Cancelled')).toHaveLength(2)
    })
  })

  it('keeps the Kobo download suffix when conversion history is unavailable', async () => {
    fetchSpy.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = urlFromFetchInput(input)
      if (url === '/api/files' && init?.method === 'POST') {
        const { metadata } = makeUploadResponse('chapters.txt', 'chapter-file')
        return Response.json({ metadata: { ...metadata, media_type: 'txt', compatible_formats: { kepub: [] } } })
      }
      if (url === '/api/jobs' && init?.method === 'POST') {
        return Response.json({
          id: 'book-job', source_file_id: 'chapter-file', output_format: 'kepub',
          status: 'completed', output_file_id: 'book',
        })
      }
      if (url === '/api/conversions/complete') return new Response(null, { status: 503 })
      return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
    })

    renderConverter()
    pasteFiles([new File(['Chapter One'], 'chapters.txt', { type: 'text/plain' })])
    await screen.findByText('chapters.txt')
    fireEvent.click(screen.getByRole('button', { name: /Convert 1 File/i }))
    await screen.findByText('chapters.kepub.epub')
  })

  describe('completed result deletion', () => {
    it("deletes a completed conversion's output, not the original upload (#398)", async () => {
      const job = {
        id: 'job-1',
        user_id: 'u1',
        source_file_id: 'file-1',
        output_format: 'md',
        quality: null,
        status: 'completed',
        progress: 100,
        error_message: null,
        output_file_id: 'output-1',
        converter_name: null,
        source_filename: 'pasted.txt',
        source_media_type: 'text',
        source_extension: '.txt',
        source_size_bytes: 12,
        created_at: '2026-07-25T00:00:00Z',
        started_at: '2026-07-25T00:00:00Z',
        completed_at: '2026-07-25T00:00:01Z',
        updated_at: '2026-07-25T00:00:01Z',
      }

      fetchSpy.mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = urlFromFetchInput(input)
        const method = init?.method ?? 'GET'

        if (url === '/api/files' && method === 'POST') {
          return Response.json(makeUploadResponse('pasted.txt', 'file-1'))
        }
        if (url === '/api/jobs' && method === 'POST') {
          return Response.json(job)
        }
        if (url === '/api/conversions/complete') {
          return Response.json({
            conversions: [{
              id: 'output-1',
              original_filename: 'pasted.md',
              media_type: 'text/markdown',
              extension: '.md',
              size_bytes: 10,
              created_at: '2026-07-25T00:00:01Z',
            }],
          })
        }
        if (url === '/api/conversions/output-1' && method === 'DELETE') {
          return new Response(null, { status: 204 })
        }

        return defaultFetchResponse(url) ?? new Response(null, { status: 404 })
      })

      renderConverter()
      pasteFiles([new File(['hello world'], 'pasted.txt', { type: 'text/plain' })])
      await screen.findByText('pasted.txt')

      fireEvent.click(screen.getByRole('button', { name: /Convert 1 File/i }))

      await screen.findByText('Completed (1)')
      fireEvent.click(screen.getByTitle('Delete'))

      await waitFor(() => {
        const deleteCalls = fetchSpy.mock.calls.filter(
          ([, init]: [RequestInfo | URL, RequestInit?]) => init?.method === 'DELETE',
        )
        expect(deleteCalls).toHaveLength(1)
      })

      const [deleteCall] = fetchSpy.mock.calls.filter(
        ([, init]: [RequestInfo | URL, RequestInit?]) => init?.method === 'DELETE',
      )
      expect(urlFromFetchInput(deleteCall[0])).toBe('/api/conversions/output-1')
    })
  })
})
