import { useEffect, useId, useState, useRef, type ReactNode } from 'react'
import { FaBan, FaCheckCircle, FaChevronDown, FaDownload, FaHourglassHalf, FaSpinner, FaTimesCircle } from 'react-icons/fa'
import { useTranslation } from 'react-i18next'
import { authFetch } from '../utils/api'
import { formatUtcTimestamp } from '../utils/datetime'
import type { SortColumn, SortDirection } from './FileTable'
import Pagination from './Pagination'
import SelectionButton from './SelectionButton'

export interface BatchSummary {
  batch_id: string
  submitted_at: string | null
  source_filename: string | null
  file_count: number
  running_count: number
  failed_count: number
  cancelled_count: number
  active_ids: string[]
  output_ids: string[]
}

interface BatchProps {
  batch: BatchSummary
  filtered: boolean
  selectedCount: number
  disabled: boolean
  downloading: boolean
  onSelect: () => void
  onDownload: () => void
  children: ReactNode
}

function BatchStatus({ batch }: { batch: BatchSummary }) {
  const { t } = useTranslation()
  const active = batch.active_ids.length
  const finished = batch.file_count - active
  const counts = [
    [batch.output_ids.length, 'completed', FaCheckCircle, 'text-success'],
    [batch.running_count, 'running', FaSpinner, 'text-text-muted motion-safe:animate-spin'],
    [active - batch.running_count, 'queued', FaHourglassHalf, 'text-text-muted'],
    [batch.failed_count, 'failed', FaTimesCircle, 'text-primary-light'],
    [batch.cancelled_count, 'cancelled', FaBan, 'text-text-muted'],
  ] as const

  return (
    <span className="block text-text text-xs sm:text-sm">
      <span className="flex flex-wrap gap-x-3 gap-y-1">
        {counts.filter(([n]) => n > 0).map(([n, key, Icon, color]) => (
          <span key={key} className="inline-flex items-center gap-1.5">
            <Icon aria-hidden className={color} />
            {n < batch.file_count && n} {t(`table.statusLabel.${key}`)}
          </span>
        ))}
      </span>
      {active > 0 && (
        <span className="mt-1 flex items-center gap-2 text-xs text-text-muted">
          <span className="h-1.5 flex flex-1 overflow-hidden rounded-full bg-surface-dark" aria-hidden>
            <span className="bg-success motion-safe:transition-[width]" style={{ width: `${100 * batch.output_ids.length / batch.file_count}%` }} />
            <span className="bg-primary" style={{ width: `${100 * batch.failed_count / batch.file_count}%` }} />
            <span className="bg-text-muted" style={{ width: `${100 * batch.cancelled_count / batch.file_count}%` }} />
          </span>
          {finished}/{batch.file_count}
        </span>
      )}
    </span>
  )
}

export function HistoryBatch({ batch, filtered, selectedCount, disabled, downloading, onSelect, onDownload, children }: BatchProps) {
  const { t } = useTranslation()
  const [expanded, setExpanded] = useState(false)
  const detailsId = useId()
  const completed = batch.output_ids.length
  const selectable = batch.active_ids.length + completed
  const selected = selectedCount > 0 && selectedCount === selectable
  const downloadLabel = t('history.downloadSelected', { count: completed })
  const date = formatUtcTimestamp(batch.submitted_at, {
    year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  })
  const name = batch.source_filename || date
  const label = filtered ? `${t('history.matchingFiles')} (${batch.file_count})` : t('history.batchFiles', { count: batch.file_count })

  return (
    <>
      <tr className={`relative border-t border-surface-dark transition-colors ${selectedCount
        ? 'bg-primary/10 hover:bg-primary/15' : 'bg-surface-light hover:bg-surface-dark/40'}`}>
        <td className="relative z-10 px-2 sm:px-3">
          {selectable > 0 && (
            <SelectionButton
              scope="batch"
              description={name} onClick={onSelect} disabled={disabled}
              selected={selected || (selectedCount ? 'mixed' : false)}
            />
          )}
        </td>
        <td className="w-full sm:w-1/3 min-w-32 max-w-0 px-2 sm:px-4 py-3.5">
          <button
            type="button" aria-expanded={expanded} aria-controls={expanded ? detailsId : undefined}
            onClick={() => setExpanded(!expanded)}
            className="flex w-full items-center gap-2 text-left after:absolute after:inset-0 focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-primary"
          >
            <FaChevronDown aria-hidden className={`shrink-0 text-xs text-text-muted motion-safe:transition-transform ${expanded ? '' : '-rotate-90'}`} />
            <span className="min-w-0">
              <span className="block font-semibold text-text">{label}</span>
              <span className="mt-0.5 block truncate text-xs text-text-muted" title={name}>{name}</span>
              <span className="block lg:hidden text-xs text-text-muted">{date}</span>
            </span>
          </button>
          <span className="block sm:hidden mt-2 pl-5"><BatchStatus batch={batch} /></span>
        </td>
        <td className="hidden lg:table-cell px-4 py-3 whitespace-nowrap text-text-muted" title={formatUtcTimestamp(batch.submitted_at)}>
          {date}
        </td>
        <td className="sm:px-4 sm:py-3">
          <span className="hidden sm:block"><BatchStatus batch={batch} /></span>
        </td>
        <td className="relative z-10 px-1 sm:px-4 py-3 text-right">
          {completed > 0 && (
            <button type="button" onClick={onDownload} disabled={disabled} aria-busy={downloading}
              title={downloadLabel} aria-label={`${downloadLabel} · ${name}`}
              className="inline-flex items-center whitespace-nowrap gap-1.5 rounded-lg border border-text-muted/25 px-2 sm:px-2.5 py-2 text-xs font-semibold text-text hover:bg-success/15 hover:border-success transition-colors disabled:opacity-50">
              {downloading ? <FaSpinner className="motion-safe:animate-spin" /> : <FaDownload className="text-success" />} ZIP{completed < batch.file_count && ` (${completed})`}
            </button>
          )}
        </td>
      </tr>
      {expanded && (
        <tr>
          <td id={detailsId} colSpan={5} className="border-l-2 border-primary bg-surface-dark/50">
            {children}
          </td>
        </tr>
      )}
    </>
  )
}

interface DetailsPage<T> {
  entries: T[]
  pagination: { current_page: number; total_pages: number }
}

interface BatchSort {
  sortColumn: SortColumn
  sortDirection: SortDirection
  onSortChange: (column: SortColumn, direction: SortDirection) => void
}

export function BatchDetails<T>({ getUrl, batch, paused, renderFiles }: {
  paused: boolean
  getUrl: (column: SortColumn, direction: SortDirection) => string
  batch: BatchSummary
  renderFiles: (entries: T[], stale: boolean, sort: BatchSort) => ReactNode
}) {
  const { t } = useTranslation()
  const [page, setPage] = useState(1)
  const [sortColumn, setSortColumn] = useState<SortColumn>('date')
  const [sortDirection, setSortDirection] = useState<SortDirection>('desc')
  const [result, setResult] = useState<{ url: string; data: DetailsPage<T> } | null>(null)
  const [error, setError] = useState(false)
  const [revision, setRevision] = useState(0)
  const panel = useRef<HTMLDivElement>(null)
  const changingPage = useRef(false)
  const url = `${getUrl(sortColumn, sortDirection)}&page=${page}`
  const onSortChange = (column: SortColumn, direction: SortDirection) => {
    setSortColumn(column)
    setSortDirection(direction)
    setPage(1)
  }

  // Ignore unrelated polls, but refresh if a different job enters the filter
  // as another leaves it, even when the counts stay the same.
  const summary = JSON.stringify(batch)
  useEffect(() => {
    if (paused) return
    const controller = new AbortController()
    async function load() {
      try {
        const response = await authFetch(url, { signal: controller.signal })
        if (!response.ok) throw new Error()
        const data: DetailsPage<T> = await response.json()
        if (controller.signal.aborted) return
        setError(false)
        const lastPage = Math.max(1, data.pagination.total_pages)
        if (page > lastPage) setPage(lastPage)
        else setResult({ url, data })
      } catch {
        if (!controller.signal.aborted) setError(true)
      }
    }
    void load()
    return () => controller.abort()
  }, [page, url, summary, paused, revision])

  useEffect(() => {
    if (changingPage.current && result?.url === url) {
      changingPage.current = false
      panel.current?.focus({ preventScroll: true })
      panel.current?.scrollIntoView?.({ block: 'start' })
    }
  }, [result, url])

  if (error) return (
    <div role="alert" className="flex items-center gap-3 p-3 text-text-muted">
      {t('history.fetchFailed')}
      <button className="px-2 py-1 text-primary-light underline" onClick={() => { setError(false); setRevision(v => v + 1) }}>
        {t('table.retry')}
      </button>
    </div>
  )
  if (!result) return <p className="p-2 text-text-muted">{t('history.loading')}</p>
  const { entries, pagination } = result.data
  const stale = result.url !== url
  return (
    <div ref={panel} tabIndex={-1} role="region" aria-label={batch.source_filename ?? undefined}
      className="scroll-mt-44 sm:scroll-mt-28 p-1 sm:p-3 focus:outline-none">
      {renderFiles(entries, stale, { sortColumn, sortDirection, onSortChange })}
      <Pagination disabled={stale} page={pagination.current_page} totalPages={pagination.total_pages}
        onPageChange={next => { changingPage.current = true; setPage(next) }} />
    </div>
  )
}
