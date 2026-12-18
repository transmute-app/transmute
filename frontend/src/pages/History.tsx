import { lazy, Suspense, useState, useEffect, useEffectEvent, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import FileTable, { type ConversionInfo, type FileTableGroup, type FileTableRow, type JobStatus, type SortColumn, type SortDirection } from '../components/FileTable'
import { FaLayerGroup } from 'react-icons/fa'
import { BatchDetails, HistoryBatch, type BatchSummary } from '../components/HistoryBatch'
import FileSearch from '../components/FileSearch'
import SelectionBar from '../components/SelectionBar'
import { deleteSelectedFiles, toggleIds, useBatchDownload } from '../utils/fileSelection'
import ModeToggle from '../components/ModeToggle'
import Pagination from '../components/Pagination'
import { isPreviewable } from '../components/previewUtils'
import { authFetch as fetch, getUploadConfig } from '../utils/api'
import { downloadFile } from '../utils/download'
import { stripExtension } from '../utils/filename'
import { cancelJobs, cancelJob, deleteJob, retryJob, cancelCompressionJob, deleteCompressionJob, retryCompressionJob } from '../utils/jobs'

const PreviewModal = lazy(() => import('../components/PreviewModal'))
const POLL_INTERVAL_MS = 2500
const GROUP_BY_BATCH_KEY = 'transmute-group-by-batch'

function readGroupingPreference() {
  try {
    return localStorage.getItem(GROUP_BY_BATCH_KEY) !== 'false'
  } catch {
    return true
  }
}

type HistoryMode = 'convert' | 'compress'

interface HistoryEntry {
  id: string
  status: JobStatus
  error_message: string | null
  source_file_id: string | null
  source_filename: string | null
  source_media_type: string | null
  source_extension: string | null
  source_size_bytes: number
  original_filename: string | null
  media_type: string | null
  extension: string | null
  size_bytes: number | null
  created_at: string | null
  quality: string | null
  compression_level: string | null
}

interface HistoryPage {
  entries: (HistoryEntry | BatchSummary)[]
  pagination: { current_page: number; total_pages: number }
  completed_count: number
  active_count: number
  has_active_jobs: boolean
}

type SelectionKind = 'active' | 'output'

// An active job and the output that replaces it must never share a selection.
const jobKey = (id: string) => `job:${id}`
const isJobKey = (key: string) => key.startsWith('job:')

function selectionKind(status: JobStatus): SelectionKind | null {
  if (status === 'completed') return 'output'
  if (status === 'queued' || status === 'running') return 'active'
  return null
}

function rowKey(entry: HistoryEntry) {
  return entry.status === 'completed' ? entry.id : jobKey(entry.id)
}

function selectionIds(entry: HistoryEntry | BatchSummary, kind?: SelectionKind) {
  if ('file_count' in entry) {
    if (kind === 'active') return entry.active_ids.map(jobKey)
    if (kind === 'output') return entry.output_ids
    return [...entry.active_ids.map(jobKey), ...entry.output_ids]
  }
  const selectable = selectionKind(entry.status)
  return selectable && (!kind || kind === selectable) ? [rowKey(entry)] : []
}

function History() {
  const [mode, setMode] = useState<HistoryMode>('convert')
  const [search, setSearch] = useState('')
  const previousSearch = useRef('')
  const [status, setStatus] = useState('')
  const [grouped, setGrouped] = useState(readGroupingPreference)
  const resultsStart = useRef<HTMLDivElement>(null)
  const [page, setPage] = useState(1)
  const [sortColumn, setSortColumn] = useState<SortColumn>('date')
  const [sortDirection, setSortDirection] = useState<SortDirection>('desc')
  const [revision, setRevision] = useState(0)
  const [result, setResult] = useState<{ url: string; data: HistoryPage } | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [downloadingId, setDownloadingId] = useState<string | null>(null)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [cancellingId, setCancellingId] = useState<string | null>(null)
  const [retryingId, setRetryingId] = useState<string | null>(null)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [selectingAll, setSelectingAll] = useState<SelectionKind | null>(null)
  const [cancellingSelected, setCancellingSelected] = useState(false)
  const [deletingSelected, setDeletingSelected] = useState(false)
  const [previewConversion, setPreviewConversion] = useState<ConversionInfo | null>(null)
  const [chunkSize, setChunkSize] = useState(0)
  const { t } = useTranslation()
  const filters = new URLSearchParams()
  if (search.trim()) filters.set('search', search.trim())
  if (status) filters.set('status', status)
  const query = (column: SortColumn, direction: SortDirection) =>
    `limit=20&sort=${column}&order=${direction}${filters.size ? '&' + filters : ''}`
  const url = `/api/history/${mode}?page=${page}&${query(sortColumn, sortDirection)}&grouped=${grouped}`
  // Keep the last page in place while sorting or paging within this tab.
  const data = result?.data
  const stale = result !== null && result.url !== url
  const multiplePages = (data?.pagination.total_pages ?? 0) > 1
  const reload = () => setRevision(value => value + 1)
  const { zipTarget, download } = useBatchDownload(reload, setError)
  const selectionBusy = selectingAll !== null || deletingSelected || cancellingSelected
  const bulkDisabled = stale || selectionBusy || zipTarget !== null || deletingId !== null
  const pageIds = data?.entries.flatMap(entry => selectionIds(entry)) ?? []
  const selectedOutputs = [...selectedIds].filter(id => !isJobKey(id))
  const selectedJobs = [...selectedIds].filter(isJobKey)
  const loading = !data && !loadError

  const fetchSelection = async (kind: SelectionKind, signal?: AbortSignal) => {
    const suffix = filters.size ? `?${filters}` : ''
    const response = await fetch(`/api/history/${mode}/${kind}-ids${suffix}`, { signal })
    if (!response.ok) throw new Error(t('history.fetchFailed'))
    const ids: string[] = await response.json()
    return new Set(kind === 'active' ? ids.map(jobKey) : ids)
  }

  const revalidateSelection = useEffectEvent(async (next: HistoryPage, signal: AbortSignal) => {
    if (!selectedIds.size) return
    const expired: string[] = []
    for (const kind of ['active', 'output'] as const) {
      const selected = kind === 'active' ? selectedJobs : selectedOutputs
      const visible = new Set(next.entries.flatMap(entry => selectionIds(entry, kind)))
      const missing = selected.filter(id => !visible.has(id))
      if (!missing.length) continue

      // Only off-page selections need a lookup. Counts alone can mask a completion or deletion.
      const total = kind === 'active' ? next.active_count : next.completed_count
      const available = visible.size === total ? visible : await fetchSelection(kind, signal)
      if (signal.aborted) return
      expired.push(...missing.filter(id => !available.has(id)))
    }
    if (!expired.length) return
    setSelectedIds(prev => {
      const updated = new Set(prev)
      for (const id of expired) updated.delete(id)
      return updated
    })
  })

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let poll = false
    async function refresh() {
      try {
        const response = await fetch(url, { signal: controller.signal })
        if (!response.ok) throw new Error(t('history.fetchFailed'))
        const next: HistoryPage = await response.json()
        if (controller.signal.aborted) return
        if (page > Math.max(1, next.pagination.total_pages)) {
          setPage(Math.max(1, next.pagination.total_pages))
          return
        }
        setResult({ url, data: next })
        setLoadError(null)
        poll = next.has_active_jobs
        await revalidateSelection(next, controller.signal)
      } catch (err) {
        if (controller.signal.aborted) return
        setLoadError(err instanceof Error ? err.message : t('history.loadFailed'))
      }
      if (poll) timer = window.setTimeout(refresh, POLL_INTERVAL_MS)
    }
    const typing = search && search !== previousSearch.current
    previousSearch.current = search
    if (typing) timer = window.setTimeout(refresh, 200)
    else void refresh()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [url, page, revision, search, t])

  useEffect(() => {
    getUploadConfig()
      .then(data => setChunkSize(data.max_chunk_size))
      .catch(() => {})
  }, [])

  const goToPage = (next: number) => {
    setError(null)
    setLoadError(null)
    if (next === page) reload()
    else setPage(next)
  }

  const handleModeChange = (next: HistoryMode) => {
    if (next === mode) return
    setResult(null)
    setMode(next)
    setSearch('')
    setStatus('')
    resetResults()
  }

  const resetResults = () => {
    setSelectedIds(new Set())
    goToPage(1)
  }

  const handleSortChange = (column: SortColumn, direction: SortDirection) => {
    setSortColumn(column)
    setSortDirection(direction)
    goToPage(1)
  }

  const toggleGrouping = () => {
    setGrouped(!grouped)
    try {
      localStorage.setItem(GROUP_BY_BATCH_KEY, String(!grouped))
    } catch {
      // Keep the toggle usable when the browser blocks storage.
    }
    goToPage(1)
  }

  const toggleGroup = (ids: string[]) => setSelectedIds(prev => toggleIds(prev, ids))

  const selectAll = async (kind: SelectionKind) => {
    setSelectingAll(kind)
    setError(null)
    try {
      const ids = await fetchSelection(kind)
      setSelectedIds(prev => {
        const other = [...prev].filter(id => isJobKey(id) !== (kind === 'active'))
        return new Set([...other, ...ids])
      })
      if (ids.size !== (kind === 'active' ? data?.active_count : data?.completed_count)) reload()
    } catch (err) {
      setError(err instanceof Error ? err.message : t('history.fetchFailed'))
    } finally {
      setSelectingAll(null)
    }
  }

  const handleCancelSelected = async () => {
    setCancellingSelected(true)
    setError(null)
    try {
      const cancelled = await cancelJobs(mode, selectedJobs.map(key => key.slice('job:'.length)))
      setSelectedIds(prev => {
        const next = new Set(prev)
        for (const id of cancelled) next.delete(jobKey(id))
        return next
      })
    } catch {
      setError(t('history.bulkCancelFailed'))
    } finally {
      reload()
      setCancellingSelected(false)
    }
  }

  const deleteOutput = async (id: string) => {
    const resource = mode === 'compress' ? 'compressions' : 'conversions'
    const response = await fetch(`/api/${resource}/${id}`, { method: 'DELETE' })
    if (!response.ok && response.status !== 404) throw new Error(t('history.deleteFailed'))
  }

  const handleDelete = async (entry: HistoryEntry) => {
    setDeletingId(entry.id)
    setError(null)
    try {
      if (entry.status === 'completed') {
        await deleteOutput(entry.id)
        setSelectedIds(prev => {
          const next = new Set(prev)
          next.delete(entry.id)
          return next
        })
      } else if (mode === 'compress') await deleteCompressionJob(entry.id)
      else await deleteJob(entry.id)
      reload()
    } catch (err) {
      setError(err instanceof Error ? err.message : t('history.deleteFailed'))
    } finally {
      setDeletingId(null)
    }
  }

  const handleCancel = async (id: string) => {
    setCancellingId(id)
    setError(null)
    try {
      await (mode === 'compress' ? cancelCompressionJob(id) : cancelJob(id))
      reload()
    } catch (err) {
      setError(err instanceof Error ? err.message : t('history.cancelFailed'))
    } finally {
      setCancellingId(null)
    }
  }

  const handleRetry = async (id: string) => {
    setRetryingId(id)
    setError(null)
    try {
      await (mode === 'compress' ? retryCompressionJob(id) : retryJob(id))
      reload()
    } catch (err) {
      setError(err instanceof Error ? err.message : t('history.retryFailed'))
    } finally {
      setRetryingId(null)
    }
  }

  const handleDownload = async (id: string, filename: string) => {
    setDownloadingId(id)
    try {
      await downloadFile(`/api/files/${id}`, filename, chunkSize)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Download failed')
    } finally {
      setDownloadingId(null)
    }
  }

  const handleDeleteSelected = async () => {
    setDeletingSelected(true)
    setError(null)
    const failed = await deleteSelectedFiles(selectedOutputs, deleteOutput)
    setSelectedIds(prev => new Set([...prev].filter(id => isJobKey(id) || failed.has(id))))
    if (failed.size) setError(t('history.deleteFailed'))
    reload()
    setDeletingSelected(false)
  }

  const fileRow = (entry: HistoryEntry): FileTableRow => {
    const completed = entry.status === 'completed'
    const retryable = entry.status === 'failed' || entry.status === 'cancelled'
    const conversion: ConversionInfo = {
      id: entry.id,
      original_filename: entry.original_filename || 'download',
      media_type: entry.media_type || '',
      extension: entry.extension || '',
      size_bytes: entry.size_bytes ?? 0,
      created_at: entry.created_at || '',
      quality: entry.quality || undefined,
      compression_level: entry.compression_level || undefined,
    }
    const filename = stripExtension(conversion.original_filename) + conversion.extension
    return {
      id: rowKey(entry),
      file: {
        id: entry.source_file_id || entry.id,
        original_filename: entry.source_filename || conversion.original_filename,
        media_type: entry.source_media_type || '',
        extension: entry.source_extension || '',
        size_bytes: entry.source_size_bytes,
      },
      conversion,
      jobType: mode === 'compress' ? 'compression' : 'conversion',
      jobStatus: entry.status,
      status: entry.status === 'failed' ? 'failed' : undefined,
      statusMessage: entry.error_message || undefined,
      selectable: selectionKind(entry.status) !== null,
      onDownload: completed ? () => handleDownload(entry.id, filename) : undefined,
      onPreview: completed && isPreviewable(conversion.media_type)
        ? () => setPreviewConversion({ ...conversion, original_filename: filename }) : undefined,
      onDelete: completed || retryable ? () => handleDelete(entry) : undefined,
      onCancel: selectionKind(entry.status) === 'active' ? () => handleCancel(entry.id) : undefined,
      onRetry: retryable ? () => handleRetry(entry.id) : undefined,
      isDownloading: downloadingId === entry.id,
      isDeleting: bulkDisabled,
      isCancelling: cancellingSelected || cancellingId === entry.id,
      isRetrying: retryingId === entry.id,
    }
  }

  const tableProps = {
    sortColumn, sortDirection, onSortChange: handleSortChange,
    showCheckbox: true, showStatus: true,
    typeColumnLabel: mode === 'compress' ? t('table.compressionLevel') : undefined,
    selectedIds, onToggleSelect: (id: string) => toggleGroup([id]), selectionDisabled: selectionBusy,
  }

  const displayedRows = (data?.entries ?? []).map((entry): FileTableRow | FileTableGroup => {
    if (!('file_count' in entry)) return fileRow(entry)
    const ids = selectionIds(entry)
    return {
      id: `batch:${entry.batch_id}`,
      selectionIds: ids,
      content: (
        <HistoryBatch
          batch={entry}
          filtered={filters.size > 0}
          selectedCount={ids.filter(id => selectedIds.has(id)).length}
          disabled={bulkDisabled}
          onSelect={() => toggleGroup(ids)}
          downloading={zipTarget === `batch:${entry.batch_id}`}
          onDownload={() => download(entry.output_ids, `batch:${entry.batch_id}`)}
        >
          <BatchDetails<HistoryEntry>
            paused={stale}
            batch={entry}
            getUrl={(column, direction) =>
              `/api/history/${mode}?${query(column, direction)}&batch_id=${encodeURIComponent(entry.batch_id)}`}
            renderFiles={(entries, pending, sort) => {
              const visible = entries.flatMap(file => selectionIds(file))
              return (
                <FileTable {...tableProps} {...sort}
                  rows={entries.map(fileRow)}
                  rowsDisabled={stale || pending}
                  onToggleSelectAll={visible.length ? () => toggleGroup(visible) : undefined}
                  pageSelection
                />
              )
            }}
          />
        </HistoryBatch>
      ),
    }
  })

  return (
    <div className="flex min-h-full flex-col bg-linear-to-br/srgb from-surface-dark to-surface-light p-4 max-[359px]:px-2 sm:p-8 pb-2 sm:pb-4">
      <div className="mx-auto flex w-full max-w-6xl grow flex-col scroll-mt-4" ref={resultsStart}>
        <div className="flex flex-wrap gap-3 justify-between items-center mb-5">
          <h1 className="text-2xl sm:text-3xl font-bold text-primary">{t('history.title')}</h1>
          <ModeToggle mode={mode} onChange={handleModeChange} disabled={selectionBusy} history />
        </div>

        <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
          <FileSearch value={search} disabled={selectionBusy} onChange={value => { setSearch(value); resetResults() }} />
          <select
            value={status} aria-label={t('table.status')} disabled={selectionBusy}
            onChange={event => { setStatus(event.target.value); resetResults() }}
            className="max-w-full rounded-lg border border-text-muted/30 bg-surface-dark text-text px-3 h-[42px]"
          >
            <option value="">{t('history.allStatuses')}</option>
            {['queued', 'running', 'completed', 'failed', 'cancelled'].map(value => (
              <option key={value} value={value}>{t(`table.statusLabel.${value}`)}</option>
            ))}
          </select>
          <div className="flex gap-2 items-center">
            <button
              type="button" aria-pressed={grouped} disabled={selectionBusy}
              onClick={toggleGrouping}
              className={`inline-flex items-center gap-2 rounded-lg border px-3 py-2.5 transition-colors disabled:opacity-50 ${grouped
                ? 'border-primary/40 bg-primary/10 text-primary-light hover:bg-primary/20'
                : 'border-text-muted/30 text-text-muted hover:text-text'}`}
            >
              <FaLayerGroup aria-hidden />{t('history.groupByBatch')}
            </button>
            {(search || status) && (
              <button className="px-2 py-2 text-text-muted hover:text-text" disabled={selectionBusy}
                onClick={() => { setSearch(''); setStatus(''); resetResults() }}>
                {t('converter.clear')}
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-4 ml-auto font-medium empty:hidden">
            {data && data.active_count > selectedJobs.length && (
              <button
                onClick={() => selectAll('active')}
                disabled={bulkDisabled}
                className="py-2 text-primary-light hover:underline disabled:opacity-50"
              >
                {selectingAll === 'active' ? t('history.loading') : t('history.selectAllActive', { count: data.active_count })}
              </button>
            )}
            {data && multiplePages && data.completed_count > selectedOutputs.length && (
              <button
                onClick={() => selectAll('output')}
                disabled={bulkDisabled}
                className="py-2 text-primary-light hover:underline disabled:opacity-50"
              >
                {selectingAll === 'output' ? t('history.loading') : t('history.selectAllCompleted', { count: data.completed_count })}
              </button>
            )}
          </div>
        </div>

        {(error || loadError) && (
          <div role="alert" className="p-3 bg-primary/20 border border-primary rounded-lg text-primary-light text-sm mb-4">
            {error || loadError}
            {!error && loadError && (
              <button className="ml-3 underline" onClick={reload}>{t('table.retry')}</button>
            )}
          </div>
        )}

        {loading && (
          <p role="status" className="text-text-muted text-sm">{t('history.loading')}</p>
        )}

        {data && displayedRows.length === 0 && (
          <p role="status" className="text-text-muted text-sm text-center py-12 rounded-lg border border-text-muted/20">
            {filters.size ? t('table.noMatches') : mode === 'compress' ? t('history.noCompressions') : t('history.noConversions')}
          </p>
        )}

        {!loading && displayedRows.length > 0 && (
          <FileTable
            {...tableProps}
            rows={displayedRows}
            onToggleSelectAll={pageIds.length ? () => toggleGroup(pageIds) : undefined}
            rowsDisabled={stale}
            pageSelection={multiplePages}
          />
        )}

        {data && (
          <Pagination disabled={stale && !loadError} page={data.pagination.current_page}
            totalPages={data.pagination.total_pages} onPageChange={next => {
              goToPage(next)
              resultsStart.current?.scrollIntoView?.({ block: 'start' })
            }} />
        )}

        {selectedIds.size > 0 && (
          <SelectionBar
            source="history" fileCount={selectedOutputs.length} disabled={bulkDisabled}
            downloading={zipTarget === 'selection'} deleting={deletingSelected}
            onDownload={() => download(selectedOutputs)} onDelete={handleDeleteSelected}
            onClear={() => setSelectedIds(new Set())}
          >
            {selectedJobs.length > 0 && (
              <button
                onClick={handleCancelSelected}
                disabled={bulkDisabled || cancellingId !== null}
                className="rounded-lg text-text hover:bg-surface-light px-2 sm:px-4 py-2 transition-colors disabled:opacity-50"
              >
                {cancellingSelected ? t('history.cancelling') : t('history.cancelSelected', { count: selectedJobs.length })}
              </button>
            )}
          </SelectionBar>
        )}

        {previewConversion && (
          <Suspense fallback={null}>
            <PreviewModal
              fileId={previewConversion.id}
              filename={previewConversion.original_filename}
              mediaType={previewConversion.media_type}
              onClose={() => setPreviewConversion(null)}
            />
          </Suspense>
        )}
      </div>
    </div>
  )
}

export default History
