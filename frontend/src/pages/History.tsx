import { lazy, Suspense, useState, useEffect, useEffectEvent } from 'react'
import { useTranslation } from 'react-i18next'
import FileTable, { type ConversionInfo, type FileTableRow, type JobStatus, type SortColumn, type SortDirection } from '../components/FileTable'
import ModeToggle from '../components/ModeToggle'
import Pagination from '../components/Pagination'
import { isPreviewable } from '../components/previewUtils'
import { authFetch as fetch, getUploadConfig } from '../utils/api'
import { downloadBlob, downloadFile } from '../utils/download'
import { stripExtension } from '../utils/filename'
import { cancelJobs, cancelJob, deleteJob, retryJob, cancelCompressionJob, deleteCompressionJob, retryCompressionJob } from '../utils/jobs'

const PreviewModal = lazy(() => import('../components/PreviewModal'))
const POLL_INTERVAL_MS = 2500
const DELETE_CONCURRENCY = 6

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
  entries: HistoryEntry[]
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

function History() {
  const [mode, setMode] = useState<HistoryMode>('convert')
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
  const [downloadingSelected, setDownloadingSelected] = useState(false)
  const [previewConversion, setPreviewConversion] = useState<ConversionInfo | null>(null)
  const [chunkSize, setChunkSize] = useState(0)
  const { t } = useTranslation()
  const url = `/api/history/${mode}?page=${page}&limit=20&sort=${sortColumn}&order=${sortDirection}`
  // Keep the last page in place while sorting or paging within this tab.
  const data = result?.data
  const stale = result !== null && result.url !== url
  const multiplePages = (data?.pagination.total_pages ?? 0) > 1
  const selectionBusy = selectingAll !== null || deletingSelected || cancellingSelected
  const bulkDisabled = stale || selectionBusy || downloadingSelected || deletingId !== null
  const pageIds = data?.entries.filter(entry => selectionKind(entry.status)).map(rowKey) ?? []
  const selectedOutputs = [...selectedIds].filter(id => !isJobKey(id))
  const selectedJobs = [...selectedIds].filter(isJobKey)
  const loading = !data && !loadError
  const reload = () => setRevision(value => value + 1)

  const fetchSelection = async (kind: SelectionKind, signal?: AbortSignal) => {
    const response = await fetch(`/api/history/${mode}/${kind}-ids`, { signal })
    if (!response.ok) throw new Error(t('history.fetchFailed'))
    const ids: string[] = await response.json()
    return new Set(kind === 'active' ? ids.map(jobKey) : ids)
  }

  const revalidateSelection = useEffectEvent(async (next: HistoryPage, signal: AbortSignal) => {
    if (!selectedIds.size) return
    const expired: string[] = []
    for (const kind of ['active', 'output'] as const) {
      const selected = kind === 'active' ? selectedJobs : selectedOutputs
      const visible = new Set(next.entries.filter(entry => selectionKind(entry.status) === kind).map(rowKey))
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
    void refresh()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [url, page, revision, t])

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
    setSelectedIds(new Set())
    setResult(null)
    setMode(next)
    goToPage(1)
  }

  const handleSortChange = (column: SortColumn, direction: SortDirection) => {
    setSortColumn(column)
    setSortDirection(direction)
    goToPage(1)
  }

  const toggleSelection = (id: string) => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const togglePage = () => {
    setSelectedIds(prev => {
      const next = new Set(prev)
      const deselect = pageIds.every(id => prev.has(id))
      for (const id of pageIds) {
        if (deselect) next.delete(id)
        else next.add(id)
      }
      return next
    })
  }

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
    const ids = selectedOutputs
    const failed = new Set<string>()
    // Bound concurrent requests even when the selection spans hundreds of pages.
    for (let i = 0; i < ids.length; i += DELETE_CONCURRENCY) {
      const batch = ids.slice(i, i + DELETE_CONCURRENCY)
      const results = await Promise.allSettled(batch.map(deleteOutput))
      results.forEach((result, index) => {
        if (result.status === 'rejected') failed.add(batch[index])
      })
    }
    setSelectedIds(prev => new Set([...prev].filter(id => isJobKey(id) || failed.has(id))))
    if (failed.size) setError(t('history.deleteFailed'))
    reload()
    setDeletingSelected(false)
  }

  const handleDownloadSelected = async () => {
    if (selectedOutputs.length === 0) return
    setDownloadingSelected(true)
    setError(null)

    try {
      const response = await fetch('/api/files/batch', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          file_ids: selectedOutputs
        })
      })

      // Outputs can expire between the last refresh and the download.
      if (response.status === 404) reload()
      if (!response.ok) throw new Error('Batch download failed')

      const filename = `transmute_batch_${new Date().toISOString().split('T')[0]}.zip`
      const blob = await response.blob()
      downloadBlob(blob, filename);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Batch download failed')
    } finally {
      setDownloadingSelected(false)
    }
  }

  const displayedRows: FileTableRow[] = (data?.entries ?? []).map(entry => {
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
  })

  return (
    <div className="min-h-full bg-linear-to-br/srgb from-surface-dark to-surface-light p-4 max-[359px]:px-2 sm:p-8 pb-12">
      <div className="max-w-6xl mx-auto">
        <div className="flex flex-wrap gap-3 justify-between items-center mb-6 min-h-[4rem] [overflow-wrap:anywhere]">
          <h1 className="shrink-0 max-w-[40%] text-2xl sm:text-3xl font-bold text-primary">{t('history.title')}</h1>
          <div className="flex gap-2 sm:gap-3 tabular-nums max-sm:*:text-balance" aria-live="polite">
            {selectedJobs.length > 0 && (
              <button
                onClick={handleCancelSelected}
                disabled={bulkDisabled || cancellingId !== null}
                className="border border-primary/50 bg-primary/10 hover:bg-primary/20 text-primary-light font-semibold py-2 px-2 text-sm sm:px-6 sm:text-base rounded-lg transition duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {cancellingSelected ? t('history.cancelling') : t('history.cancelSelected', { count: selectedJobs.length })}
              </button>
            )}
            {selectedOutputs.length > 0 && (
              <>
                <button
                  onClick={handleDownloadSelected}
                  disabled={bulkDisabled}
                  className="bg-success hover:bg-success-dark text-white font-semibold py-2 px-2 text-sm sm:px-6 sm:text-base rounded-lg transition duration-200 shadow-md hover:shadow-lg disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {downloadingSelected ? t('history.downloadingSelected') : t('history.downloadSelected', { count: selectedOutputs.length })}
                </button>
                <button
                  onClick={handleDeleteSelected}
                  disabled={bulkDisabled}
                  className="bg-primary/20 hover:bg-primary/40 text-primary-light font-semibold py-2 px-2 text-sm sm:px-6 sm:text-base rounded-lg transition duration-200 shadow-md hover:shadow-lg disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {deletingSelected ? t('history.deleting') : t('history.deleteSelected', { count: selectedOutputs.length })}
                </button>
              </>
            )}
          </div>
        </div>

        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <ModeToggle mode={mode} onChange={handleModeChange} disabled={selectionBusy} history />
          <div className="flex flex-wrap items-center gap-2 sm:gap-3 text-sm font-medium empty:hidden">
            {data && data.active_count > selectedJobs.length && (
              <button
                onClick={() => selectAll('active')}
                disabled={bulkDisabled}
                className="rounded-lg bg-primary/20 px-4 py-2 text-primary-light hover:bg-primary/40 disabled:opacity-50"
              >
                {selectingAll === 'active' ? t('history.loading') : t('history.selectAllActive', { count: data.active_count })}
              </button>
            )}
            {data && multiplePages && data.completed_count > selectedOutputs.length && (
              <button
                onClick={() => selectAll('output')}
                disabled={bulkDisabled}
                className="rounded-lg bg-primary/20 px-4 py-2 text-primary-light hover:bg-primary/40 disabled:opacity-50"
              >
                {selectingAll === 'output' ? t('history.loading') : t('history.selectAllCompleted', { count: data.completed_count })}
              </button>
            )}
            {selectedIds.size > 0 && (!data || multiplePages || selectedIds.size < pageIds.length) && (
              <button
                onClick={() => setSelectedIds(new Set())}
                disabled={selectionBusy}
                className="py-2 text-text-muted hover:text-text disabled:opacity-50"
              >
                {t('table.deselectAll')}
              </button>
            )}
          </div>
        </div>

        {(error || loadError) && (
          <div role="alert" className="p-3 bg-primary/20 border border-primary rounded-lg text-primary-light text-sm mb-4">
            {error || loadError}
          </div>
        )}

        {loading && (
          <p className="text-text-muted text-sm">{t('history.loading')}</p>
        )}

        {data && displayedRows.length === 0 && (
          <p className="text-text-muted text-sm">
            {mode === 'compress' ? t('history.noCompressions') : t('history.noConversions')}
          </p>
        )}

        {!loading && displayedRows.length > 0 && (
          <FileTable
            rows={displayedRows}
            sortColumn={sortColumn}
            sortDirection={sortDirection}
            onSortChange={handleSortChange}
            showCheckbox={true}
            showStatus={true}
            typeColumnLabel={mode === 'compress' ? t('table.compressionLevel') : undefined}
            selectedIds={selectedIds}
            onToggleSelect={toggleSelection}
            onToggleSelectAll={pageIds.length ? togglePage : undefined}
            selectionDisabled={selectionBusy}
            rowsDisabled={stale}
            pageSelection={multiplePages}
          />
        )}

        {data && <Pagination disabled={stale && !loadError} page={data.pagination.current_page} totalPages={data.pagination.total_pages} onPageChange={goToPage} />}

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
