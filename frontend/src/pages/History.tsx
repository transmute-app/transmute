import { lazy, Suspense, useState, useEffect, useEffectEvent } from 'react'
import { useTranslation } from 'react-i18next'
import FileTable, { type ConversionInfo, type FileTableRow, type JobStatus, type SortColumn, type SortDirection } from '../components/FileTable'
import Pagination from '../components/Pagination'
import { isPreviewable } from '../components/previewUtils'
import { authFetch as fetch, getUploadConfig } from '../utils/api'
import { downloadBlob, downloadFile } from '../utils/download'
import { stripExtension } from '../utils/filename'
import { cancelJob, deleteJob, retryJob, cancelCompressionJob, deleteCompressionJob, retryCompressionJob } from '../utils/jobs'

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
  has_active_jobs: boolean
}

function completedIds(entries: HistoryEntry[]) {
  return entries.filter(entry => entry.status === 'completed').map(entry => entry.id)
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
  const [selectingAll, setSelectingAll] = useState(false)
  const [deletingSelected, setDeletingSelected] = useState(false)
  const [downloadingSelected, setDownloadingSelected] = useState(false)
  const [previewConversion, setPreviewConversion] = useState<ConversionInfo | null>(null)
  const [chunkSize, setChunkSize] = useState(0)
  const { t } = useTranslation()
  const url = `/api/history/${mode}?page=${page}&limit=20&sort=${sortColumn}&order=${sortDirection}`
  const data = result?.url === url ? result.data : null
  const multiplePages = (data?.pagination.total_pages ?? 0) > 1
  const selectionBusy = selectingAll || deletingSelected
  const bulkDisabled = selectionBusy || downloadingSelected || deletingId !== null
  const pageIds = data ? completedIds(data.entries) : []
  const loading = !data && !loadError
  const reload = () => setRevision(value => value + 1)

  const fetchOutputIds = async (signal?: AbortSignal): Promise<Set<string>> => {
    const response = await fetch(`/api/history/${mode}/output-ids`, { signal })
    if (!response.ok) throw new Error(t('history.fetchFailed'))
    return new Set(await response.json())
  }

  const revalidateSelection = useEffectEvent(async (next: HistoryPage, signal: AbortSignal) => {
    if (!selectedIds.size) return
    const visible = new Set(completedIds(next.entries))
    const missing = [...selectedIds].filter(id => !visible.has(id))
    if (!missing.length) return

    // Only off-page selections need a lookup. A completion can mask a deletion in the count.
    const available = visible.size === next.completed_count ? visible : await fetchOutputIds(signal)
    if (signal.aborted) return
    const expired = missing.filter(id => !available.has(id))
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
    setPage(next)
  }

  const handleModeChange = (next: HistoryMode) => {
    if (next === mode) return
    setSelectedIds(new Set())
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

  const selectAllCompleted = async () => {
    setSelectingAll(true)
    setError(null)
    try {
      const ids = await fetchOutputIds()
      setSelectedIds(ids)
      if (ids.size !== data?.completed_count) reload()
    } catch (err) {
      setError(err instanceof Error ? err.message : t('history.fetchFailed'))
    } finally {
      setSelectingAll(false)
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
    const ids = [...selectedIds]
    const failed = new Set<string>()
    // Bound concurrent requests even when the selection spans hundreds of pages.
    for (let i = 0; i < ids.length; i += DELETE_CONCURRENCY) {
      const batch = ids.slice(i, i + DELETE_CONCURRENCY)
      const results = await Promise.allSettled(batch.map(deleteOutput))
      results.forEach((result, index) => {
        if (result.status === 'rejected') failed.add(batch[index])
      })
    }
    setSelectedIds(failed)
    if (failed.size) setError(t('history.deleteFailed'))
    reload()
    setDeletingSelected(false)
  }

  const handleDownloadSelected = async () => {
    if (selectedIds.size === 0) return
    setDownloadingSelected(true)
    setError(null)

    try {
      const response = await fetch('/api/files/batch', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          file_ids: Array.from(selectedIds)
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
      id: completed ? entry.id : `job:${entry.id}`,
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
      status: retryable ? 'failed' : undefined,
      statusMessage: entry.error_message || undefined,
      selectable: completed,
      onDownload: completed ? () => handleDownload(entry.id, filename) : undefined,
      onPreview: completed && isPreviewable(conversion.media_type)
        ? () => setPreviewConversion({ ...conversion, original_filename: filename }) : undefined,
      onDelete: completed || retryable ? () => handleDelete(entry) : undefined,
      onCancel: entry.status === 'queued' || entry.status === 'running' ? () => handleCancel(entry.id) : undefined,
      onRetry: retryable ? () => handleRetry(entry.id) : undefined,
      isDownloading: downloadingId === entry.id,
      isDeleting: bulkDisabled,
      isCancelling: cancellingId === entry.id,
      isRetrying: retryingId === entry.id,
    }
  })

  return (
    <div className="min-h-full bg-gradient-to-br from-surface-dark to-surface-light p-4 sm:p-8 pb-12">
      <div className="max-w-6xl mx-auto">
        <div className="flex flex-wrap gap-3 justify-between items-center mb-6 min-h-[4rem]">
          <h1 className="text-3xl font-bold text-primary">{t('history.title')}</h1>
          <div className="flex flex-wrap gap-3" aria-live="polite">
            {selectedIds.size > 0 && (
              <>
                <button
                  onClick={handleDownloadSelected}
                  disabled={bulkDisabled}
                  className="bg-success hover:bg-success-dark text-white font-semibold py-2 px-3 text-sm sm:px-6 sm:text-base rounded-lg transition duration-200 shadow-md hover:shadow-lg disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {downloadingSelected ? t('history.downloadingSelected') : t('history.downloadSelected', { count: selectedIds.size })}
                </button>
                <button
                  onClick={handleDeleteSelected}
                  disabled={bulkDisabled}
                  className="bg-primary/20 hover:bg-primary/40 text-primary-light font-semibold py-2 px-3 text-sm sm:px-6 sm:text-base rounded-lg transition duration-200 shadow-md hover:shadow-lg disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  {deletingSelected ? t('history.deleting') : t('history.deleteSelected', { count: selectedIds.size })}
                </button>
              </>
            )}
          </div>
        </div>

        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <div className="inline-flex rounded-lg border border-surface-dark bg-surface-dark/40 p-1" role="tablist">
            <button
              role="tab"
              disabled={selectionBusy}
              aria-selected={mode === 'convert'}
              onClick={() => handleModeChange('convert')}
              className={`px-4 py-1.5 text-sm font-medium rounded-md transition duration-150 ${
                mode === 'convert' ? 'bg-primary text-text shadow' : 'text-text-muted hover:text-text'
              }`}
            >
              {t('history.tabConvert')}
            </button>
            <button
              role="tab"
              disabled={selectionBusy}
              aria-selected={mode === 'compress'}
              onClick={() => handleModeChange('compress')}
              className={`px-4 py-1.5 text-sm font-medium rounded-md transition duration-150 ${
                mode === 'compress' ? 'bg-primary text-text shadow' : 'text-text-muted hover:text-text'
              }`}
            >
              {t('history.tabCompress')}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-sm font-medium">
            {data && multiplePages && data.completed_count > selectedIds.size && (
              <button
                onClick={selectAllCompleted}
                disabled={bulkDisabled}
                className="rounded-lg bg-primary/20 px-4 py-2 text-primary-light hover:bg-primary/40 disabled:opacity-50"
              >
                {selectingAll ? t('history.loading') : t('history.selectAllCompleted', { count: data.completed_count })}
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
          <div className="p-3 bg-primary/20 border border-primary rounded-lg text-primary-light text-sm mb-4">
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
            pageSelection={multiplePages}
          />
        )}

        {data && <Pagination page={page} totalPages={data.pagination.total_pages} onPageChange={goToPage} />}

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
