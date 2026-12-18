import { lazy, Suspense, useEffect, useEffectEvent, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useTranslation } from 'react-i18next'
import FileTable, { type FileInfo, type SortColumn, type SortDirection } from '../components/FileTable'
import FileSearch from '../components/FileSearch'
import Pagination from '../components/Pagination'
import SelectionBar from '../components/SelectionBar'
import { isPreviewable } from '../components/previewUtils'
import { authFetch as fetch, getUploadConfig } from '../utils/api'
import { downloadFile } from '../utils/download'
import { deleteSelectedFiles, toggleIds, useBatchDownload } from '../utils/fileSelection'

const PreviewModal = lazy(() => import('../components/PreviewModal'))

interface FilePage {
  files: FileInfo[]
  pagination: { total_items: number; total_pages: number; current_page: number }
}

function Files() {
  const [page, setPage] = useState(1)
  const [sortColumn, setSortColumn] = useState<SortColumn>('date')
  const [sortDirection, setSortDirection] = useState<SortDirection>('desc')
  const [search, setSearch] = useState('')
  const previousSearch = useRef('')
  const resultsStart = useRef<HTMLDivElement>(null)
  const [revision, setRevision] = useState(0)
  const [result, setResult] = useState<{ url: string; revision: number; data: FilePage } | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Keep metadata for individually selected rows. Select-all only needs IDs
  // until the user actually requests conversion options for those files.
  const [selection, setSelection] = useState(new Map<string, FileInfo | undefined>())
  const [selectingAll, setSelectingAll] = useState(false)
  const [converting, setConverting] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [downloadingId, setDownloadingId] = useState<string | null>(null)
  const [previewFile, setPreviewFile] = useState<FileInfo | null>(null)
  const navigate = useNavigate()
  const { t } = useTranslation()
  const reload = () => setRevision(value => value + 1)
  const { zipTarget, download } = useBatchDownload(reload, setError)
  const filter = search.trim() ? new URLSearchParams({ search: search.trim() }).toString() : ''
  const sort = `sort=${sortColumn}&order=${sortDirection}${filter ? '&' + filter : ''}`
  const url = `/api/files?page=${page}&limit=20&${sort}`
  const files = result?.data.files ?? []
  const pagination = result?.data.pagination
  const multiplePages = (pagination?.total_pages ?? 0) > 1
  const selectedIds = new Set(selection.keys())
  const stale = result !== null && (result.url !== url || result.revision !== revision)
  const busy = selectingAll || deleting || converting || zipTarget !== null
  const disabled = busy || stale

  const fetchIds = async (signal?: AbortSignal): Promise<string[]> => {
    const response = await fetch(`/api/files/ids${filter ? '?' + filter : ''}`, { signal })
    if (!response.ok) throw new Error(t('files.fetchFailed'))
    return response.json()
  }

  const revalidate = useEffectEvent(async (data: FilePage, signal: AbortSignal) => {
    if (!selection.size) return
    const visible = new Map(data.files.map(file => [file.id, file]))
    const offPage = [...selection.keys()].some(id => !visible.has(id))
    const available = offPage && data.pagination.total_items > visible.size
      ? new Set(await fetchIds(signal)) : visible
    if (signal.aborted) return
    setSelection(previous => {
      const next = new Map(previous)
      for (const id of previous.keys()) {
        if (!available.has(id)) next.delete(id)
        else if (visible.has(id)) next.set(id, visible.get(id))
      }
      return next
    })
  })

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    async function load() {
      try {
        const response = await fetch(url, { signal })
        if (!response.ok) throw new Error(t('files.fetchFailed'))
        const data: FilePage = await response.json()
        if (signal.aborted) return
        const lastPage = Math.max(1, data.pagination.total_pages)
        if (page > lastPage) {
          setPage(lastPage)
          return
        }
        await revalidate(data, signal)
        if (signal.aborted) return
        setResult({ url, revision, data })
        setLoadError(null)
      } catch (err) {
        if (!signal.aborted) setLoadError(err instanceof Error ? err.message : t('files.loadFailed'))
      }
    }
    const typing = search && search !== previousSearch.current
    previousSearch.current = search
    const timer = typing ? window.setTimeout(load, 200) : undefined
    if (!typing) void load()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [page, url, revision, search, t])

  const goToPage = (next: number) => {
    setError(null)
    setLoadError(null)
    if (next === page) reload()
    else setPage(next)
  }

  const changeSearch = (value: string) => {
    setSearch(value)
    setSelection(new Map())
    goToPage(1)
  }

  const toggle = (ids: string[]) => {
    const visible = new Map(files.map(file => [file.id, file]))
    setSelection(previous => {
      const next = toggleIds(new Set(previous.keys()), ids)
      return new Map([...next].map(id => [id, visible.get(id) ?? previous.get(id)]))
    })
  }

  const selectAll = async () => {
    setSelectingAll(true)
    setError(null)
    try {
      const ids = await fetchIds()
      const visible = new Map(files.map(file => [file.id, file]))
      setSelection(new Map(ids.map(id => [id, visible.get(id) ?? selection.get(id)])))
      if (ids.length !== pagination?.total_items) reload()
    } catch {
      setError(t('files.fetchFailed'))
    } finally {
      setSelectingAll(false)
    }
  }

  const remove = async (ids: string[]) => {
    setDeleting(true)
    setError(null)
    const failed = await deleteSelectedFiles(ids, async id => {
      const response = await fetch(`/api/files/${encodeURIComponent(id)}`, { method: 'DELETE' })
      if (!response.ok && response.status !== 404) throw new Error(t('files.deleteFailed'))
    })
    setSelection(previous => {
      const next = new Map(previous)
      for (const id of ids) if (!failed.has(id)) next.delete(id)
      return next
    })
    if (failed.size) setError(t('files.deleteFailed'))
    reload()
    setDeleting(false)
  }

  const handleDownload = async (file: FileInfo) => {
    setDownloadingId(file.id)
    setError(null)
    try {
      const config = await getUploadConfig().catch(() => ({ max_chunk_size: 0 }))
      await downloadFile(`/api/files/${encodeURIComponent(file.id)}`, file.original_filename, config.max_chunk_size)
    } catch (err) {
      setError(err instanceof Error ? err.message : t('files.fetchFailed'))
      reload()
    } finally {
      setDownloadingId(null)
    }
  }

  const bringToConverter = async () => {
    setConverting(true)
    setError(null)
    try {
      let selected = [...selection.values()].filter(file => file !== undefined)
      if (selected.length !== selection.size) {
        // Omitting limit returns all matches with their compatible formats.
        const response = await fetch(`/api/files?${sort}`)
        if (!response.ok) throw new Error(t('files.fetchFailed'))
        const data: FilePage = await response.json()
        selected = data.files.filter(file => selection.has(file.id))
      }
      if (selected.length !== selection.size) {
        setError(t('files.fetchFailed'))
        reload()
        return
      }
      navigate('/', { state: { files: selected } })
    } catch {
      setError(t('files.fetchFailed'))
    } finally {
      setConverting(false)
    }
  }

  return (
    <div className="flex min-h-full flex-col bg-linear-to-br/srgb from-surface-dark to-surface-light p-4 max-[359px]:px-2 sm:p-8 pb-2 sm:pb-4">
      <div className="mx-auto flex w-full max-w-6xl grow flex-col scroll-mt-4" ref={resultsStart}>
        <h1 className="mb-5 text-2xl sm:text-3xl font-bold text-primary">{t('files.title')}</h1>

        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
          <FileSearch value={search} disabled={busy} onChange={changeSearch} />
          {search && (
            <button className="px-2 py-2 text-text-muted hover:text-text" disabled={busy} onClick={() => changeSearch('')}>
              {t('converter.clear')}
            </button>
          )}
          {pagination && multiplePages && pagination.total_items > selection.size && (
            <button onClick={selectAll} disabled={disabled}
              className="ml-auto py-2 font-medium text-primary-light hover:underline disabled:opacity-50">
              {selectingAll ? t('files.loading') : `${t('table.selectAll')} (${pagination.total_items})`}
            </button>
          )}
        </div>

        {(error || loadError) && (
          <div role="alert" className="p-3 bg-primary/20 border border-primary rounded-lg text-primary-light text-sm mb-4">
            {loadError || error}
            {loadError && <button className="ml-3 underline" onClick={reload}>{t('table.retry')}</button>}
          </div>
        )}

        {!result && !loadError && <p role="status" className="text-text-muted text-sm">{t('files.loading')}</p>}

        {result && !files.length && (
          <p role="status" className="text-text-muted text-sm text-center py-12 rounded-lg border border-text-muted/20">
            {filter ? t('table.noMatches') : t('files.noFiles')}
          </p>
        )}

        {files.length > 0 && (
          <FileTable
            rows={files.map(file => ({
              id: file.id, file,
              onDelete: () => remove([file.id]),
              onPreview: isPreviewable(file.media_type) ? () => setPreviewFile(file) : undefined,
              onDownload: () => handleDownload(file),
              isDownloading: downloadingId === file.id,
              isDeleting: busy,
            }))}
            isPending
            showCheckbox
            selectedIds={selectedIds}
            rowsDisabled={stale}
            selectionDisabled={busy}
            pageSelection={multiplePages}
            onToggleSelect={id => toggle([id])}
            onToggleSelectAll={() => toggle(files.map(file => file.id))}
            sortColumn={sortColumn}
            sortDirection={sortDirection}
            onSortChange={(column, direction) => {
              setSortColumn(column)
              setSortDirection(direction)
              goToPage(1)
            }}
          />
        )}

        {pagination && (
          <Pagination disabled={busy || (stale && !loadError)} page={pagination.current_page}
            totalPages={pagination.total_pages} onPageChange={next => {
              goToPage(next)
              resultsStart.current?.scrollIntoView?.({ block: 'start' })
            }} />
        )}

        {selection.size > 0 && (
          <SelectionBar
            source="files" fileCount={selection.size} disabled={disabled}
            downloading={zipTarget !== null} deleting={deleting}
            onDownload={() => download([...selectedIds])} onDelete={() => remove([...selectedIds])}
            onClear={() => setSelection(new Map())}
          >
            <button onClick={bringToConverter} disabled={disabled}
              className="rounded-lg text-text hover:bg-surface-light px-2 sm:px-4 py-2 transition-colors disabled:opacity-50">
              {converting ? t('files.loading') : t('files.convertSelected', { count: selection.size })}
            </button>
          </SelectionBar>
        )}

        {previewFile && (
          <Suspense fallback={null}>
            <PreviewModal fileId={previewFile.id} filename={previewFile.original_filename}
              mediaType={previewFile.media_type} onClose={() => setPreviewFile(null)} />
          </Suspense>
        )}
      </div>
    </div>
  )
}

export default Files
