import { Fragment, type ReactNode, useState } from 'react'
import { FaSort, FaSortUp, FaSortDown, FaDownload, FaTrash, FaEye, FaTimes, FaRedo, FaCheckCircle, FaSpinner, FaHourglassHalf, FaTimesCircle, FaBan } from 'react-icons/fa'
import { useTranslation } from 'react-i18next'
import { formatUtcTimestamp, parseUtcTimestamp } from '../utils/datetime'
import { stripExtension } from '../utils/filename'
import { formatFileSize } from '../utils/fileSize'
import FormatDropdown from './FormatDropdown'
import SelectionButton from './SelectionButton'

export interface FileInfo {
  id: string
  original_filename: string
  media_type: string
  extension: string
  size_bytes: number
  created_at?: string
  compatible_formats?: Record<string, string[]>
}

export interface ConversionInfo {
  id: string
  original_filename: string
  media_type: string
  extension: string
  size_bytes: number
  created_at: string
  quality?: string
  compression_level?: string
}

export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled'

export type JobType = 'conversion' | 'compression'

export interface FileTableRow {
  id: string
  file: FileInfo
  conversion?: ConversionInfo
  jobType?: JobType
  selectedFormat?: string
  selectedQuality?: string
  selectedCompressionLevel?: string
  compressionLevels?: string[]
  status?: 'pending' | 'failed'
  statusMessage?: string
  fallbackFormat?: string
  jobStatus?: JobStatus
  selectable?: boolean
  onFormatChange?: (format: string) => void
  onQualityChange?: (quality: string) => void
  onCompressionLevelChange?: (level: string) => void
  onDelete?: () => void
  onDownload?: () => void
  onPreview?: () => void
  onCancel?: () => void
  onRetry?: () => void
  isDeleting?: boolean
  isDownloading?: boolean
  isCancelling?: boolean
  isRetrying?: boolean
}

/** One summary row and its optional details in a server-ordered Jobs table. */
export interface FileTableGroup {
  id: string
  selectionIds: string[]
  content: ReactNode
}

interface FileTableProps {
  rows: (FileTableRow | FileTableGroup)[]
  isPending?: boolean
  showCheckbox?: boolean
  showDate?: boolean
  showStatus?: boolean
  alwaysShowQuality?: boolean
  selectedIds?: Set<string>
  onToggleSelect?: (id: string) => void
  onToggleSelectAll?: () => void
  rowsDisabled?: boolean
  selectionDisabled?: boolean
  pageSelection?: boolean
  converting?: boolean
  className?: string
  bulkFormats?: string[]
  bulkQualities?: string[]
  bulkCompressionLevels?: string[]
  onBulkFormatChange?: (format: string) => void
  onBulkQualityChange?: (quality: string) => void
  onBulkCompressionLevelChange?: (level: string) => void
  /** Overrides the header label of the type/format column (e.g. for compress mode). */
  typeColumnLabel?: string
  /**
   * Controlled sorting. When `onSortChange` is given the table does not sort the
   * rows itself: the parent supplies them already sorted (for example from a
   * paginated API), and `sortColumn` / `sortDirection` only drive the header icons.
   */
  sortColumn?: SortColumn
  sortDirection?: SortDirection
  onSortChange?: (column: SortColumn, direction: SortDirection) => void
}

export type SortColumn = 'filename' | 'type' | 'size' | 'date'
export type SortDirection = 'asc' | 'desc'

/** Logical ordering for compression-level presets (weakest → strongest). */
const COMPRESSION_LEVEL_ORDER: Record<string, number> = { light: 0, balanced: 1, max: 2 }

const MULTIFRAME_SVG_INPUTS = new Set(['png', 'gif', 'webp', 'tiff', 'tif'])

function sortCompressionLevels(levels: string[]): string[] {
  return [...levels].sort((a, b) => (COMPRESSION_LEVEL_ORDER[a] ?? 99) - (COMPRESSION_LEVEL_ORDER[b] ?? 99))
}

function FileTable({
  rows,
  isPending = false,
  showCheckbox = false,
  showDate = true,
  showStatus = false,
  alwaysShowQuality = false,
  selectedIds,
  onToggleSelect,
  onToggleSelectAll,
  rowsDisabled = false,
  selectionDisabled = false,
  pageSelection = false,
  converting = false,
  className,
  bulkFormats,
  bulkQualities,
  bulkCompressionLevels,
  onBulkFormatChange,
  onBulkQualityChange,
  onBulkCompressionLevelChange,
  typeColumnLabel,
  sortColumn: controlledSortColumn,
  sortDirection: controlledSortDirection,
  onSortChange,
}: FileTableProps) {
  const [localSortColumn, setLocalSortColumn] = useState<SortColumn>('date')
  const [localSortDirection, setLocalSortDirection] = useState<SortDirection>('desc')
  const { t } = useTranslation()

  const isControlledSort = onSortChange !== undefined
  const sortColumn = isControlledSort ? (controlledSortColumn ?? 'date') : localSortColumn
  const sortDirection = isControlledSort ? (controlledSortDirection ?? 'desc') : localSortDirection

  const handleSort = (column: SortColumn) => {
    const nextDirection: SortDirection = sortColumn === column
      ? (sortDirection === 'asc' ? 'desc' : 'asc')
      : (column === 'date' ? 'desc' : 'asc')
    if (onSortChange) {
      onSortChange(column, nextDirection)
      return
    }
    setLocalSortColumn(column)
    setLocalSortDirection(nextDirection)
  }

  const files = rows.filter(row => 'file' in row)
  const hasGroups = files.length !== rows.length
  const sortedRows = isControlledSort || hasGroups ? rows : files.sort((a, b) => {
    let cmp = 0
    switch (sortColumn) {
      case 'filename':
        cmp = (a.file.original_filename || '').localeCompare(b.file.original_filename || '')
        break
      case 'type': {
        const typeA = a.jobType === 'compression'
          ? (a.selectedCompressionLevel || a.conversion?.compression_level || '')
          : (a.selectedFormat || a.conversion?.media_type || a.file.media_type || '')
        const typeB = b.jobType === 'compression'
          ? (b.selectedCompressionLevel || b.conversion?.compression_level || '')
          : (b.selectedFormat || b.conversion?.media_type || b.file.media_type || '')
        cmp = typeA.localeCompare(typeB)
        break
      }
      case 'size':
        cmp = a.file.size_bytes - b.file.size_bytes
        break
      case 'date': {
        const dateA = a.conversion?.created_at || a.file.created_at || ''
        const dateB = b.conversion?.created_at || b.file.created_at || ''
        cmp = (parseUtcTimestamp(dateA)?.getTime() ?? 0) - (parseUtcTimestamp(dateB)?.getTime() ?? 0)
        break
      }
    }
    return sortDirection === 'asc' ? cmp : -cmp
  })

  const renderSortIcon = (column: SortColumn) => {
    if (sortColumn !== column) return <FaSort className="inline sm:ml-1 opacity-30 text-[0.6rem]" />
    return sortDirection === 'asc'
      ? <FaSortUp className="inline sm:ml-1 text-[0.6rem]" />
      : <FaSortDown className="inline sm:ml-1 text-[0.6rem]" />
  }

  const selectableIds = rows.flatMap(row => 'selectionIds' in row
    ? row.selectionIds : row.selectable === false ? [] : [row.id])
  const allSelected = selectableIds.length > 0 && selectableIds.every(id => selectedIds?.has(id))

  const dateOptions: Intl.DateTimeFormatOptions = {
    year: hasGroups ? 'numeric' : undefined,
    month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
  }

  const getDisplayFilename = (row: FileTableRow) => {
    const name = row.file.original_filename || 'download'
    if (isPending || !row.conversion) return name
    const base = stripExtension(name)
    return base + (row.conversion.extension || '')
  }

  const hasActions = hasGroups || files.some(r => r.onDownload || r.onDelete || r.onPreview || r.onCancel || r.onRetry)
  const hasQuality = !hasGroups && (isPending
    ? files.some(r => r.jobType !== 'compression' && r.selectedFormat && (
      alwaysShowQuality
        ? Object.values(r.file.compatible_formats ?? {}).some(options => options.length)
        : r.file.compatible_formats?.[r.selectedFormat]?.length
    ))
    : files.some(r => r.jobType !== 'compression' && r.conversion?.quality))
  const hasAnyStatus = files.some(r => r.jobStatus)
  const showStatusColumn = hasGroups || (showStatus && hasAnyStatus)
  const stickerDescriptions = {
    tgs: t('table.tgsDescription'),
    'telegram-webm': t('table.telegramWebmDescription'),
  }

  const formatDescriptions = (files: FileTableRow[]) => (
    files.some(row => MULTIFRAME_SVG_INPUTS.has(row.file.media_type.toLowerCase()))
      ? { ...stickerDescriptions, svg: t('table.svgFirstFrame') }
      : stickerDescriptions
  )

  const buildQualityDescriptions = (qualities: string[] | undefined) => {
    if (!qualities || qualities.length === 0) return undefined
    const map: Record<string, string> = {}
    for (const quality of qualities) {
      const key = `table.qualityDescriptions.${quality}`
      const description = t(key)
      if (description !== key) map[quality] = description
    }
    return Object.keys(map).length > 0 ? map : undefined
  }

  const buildCompressionLevelDescriptions = (levels: string[] | undefined) => {
    if (!levels || levels.length === 0) return undefined
    const map: Record<string, string> = {}
    for (const level of levels) {
      const key = `table.compressionLevelDescriptions.${level}`
      const description = t(key)
      if (description !== key) map[level] = description
    }
    return Object.keys(map).length > 0 ? map : undefined
  }

  if (rows.length === 0) return null

  return (
    <div className={`overflow-x-auto rounded-lg border border-surface-dark transition-opacity ${rowsDisabled ? 'opacity-60' : ''} ${className || ''}`}>
      <table className="w-full text-sm text-left tabular-nums">
        <thead className="text-[11px] sm:text-xs uppercase bg-surface-dark text-text-muted">
          <tr>
            {showCheckbox && (
              <th className="px-2 sm:px-3 py-3 w-8 sm:w-10">
                {onToggleSelectAll && (
                  <SelectionButton
                    scope={pageSelection ? 'page' : 'all'}
                    selected={allSelected || (selectableIds.some(id => selectedIds?.has(id)) ? 'mixed' : false)}
                    disabled={rowsDisabled || selectionDisabled}
                    onClick={onToggleSelectAll}
                  />
                )}
              </th>
            )}
            <th
              className="px-2 sm:px-4 py-3"
              aria-sort={sortColumn === 'filename' ? (sortDirection === 'asc' ? 'ascending' : 'descending') : 'none'}
            >
              <button
                onClick={() => handleSort('filename')}
                className="flex items-center gap-1 hover:text-text transition uppercase"
              >
                {t('table.filename')} {renderSortIcon('filename')}
              </button>
            </th>
            <th
              hidden={hasGroups}
              className="px-1 sm:px-4 py-3 sm:w-1/5"
              aria-sort={sortColumn=== 'type' ? (sortDirection === 'asc' ? 'ascending' : 'descending') : 'none'}
            >
              <div className="flex flex-col items-start gap-1 sm:flex-row sm:items-center sm:gap-2">
                <button
                  onClick={() => handleSort('type')}
                  className="flex items-center gap-1 hover:text-text transition uppercase"
                >
                  {typeColumnLabel || t('table.format')} {renderSortIcon('type')}
                </button>
                {bulkCompressionLevels && bulkCompressionLevels.length > 0 && onBulkCompressionLevelChange ? (
                  <FormatDropdown
                    value=""
                    formats={sortCompressionLevels(bulkCompressionLevels)}
                    onChange={onBulkCompressionLevelChange}
                    placeholder={t('table.all')}
                    title={t('table.setCompressionLevelAll')}
                    disabled={converting}
                    presorted
                    descriptions={buildCompressionLevelDescriptions(bulkCompressionLevels)}
                  />
                ) : bulkFormats && bulkFormats.length > 0 && onBulkFormatChange ? (
                  <FormatDropdown
                    value=""
                    formats={bulkFormats}
                    onChange={onBulkFormatChange}
                    placeholder={t('table.all')}
                    title={t('table.setFormatAll')}
                    descriptions={formatDescriptions(files)}
                    disabled={converting}
                    hasSearch={true}
                  />
                ) : null}
              </div>
            </th>
            {hasQuality && (
              <th className={`${alwaysShowQuality ? '' : 'hidden xl:table-cell '}px-1 sm:px-4 py-3 sm:w-1/5`}>
                <div className="flex flex-col items-start gap-1 sm:flex-row sm:items-center sm:gap-2">
                  <span className="uppercase">{t('table.quality')}</span>
                  {bulkQualities && bulkQualities.length > 0 && onBulkQualityChange && (
                    <FormatDropdown
                      value=""
                      formats={bulkQualities}
                      onChange={onBulkQualityChange}
                      placeholder={t('table.all')}
                      title={t('table.setQualityAll')}
                      disabled={converting}
                      presorted
                      descriptions={buildQualityDescriptions(bulkQualities)}
                    />
                  )}
                </div>
              </th>
            )}
            <th
              className={hasGroups ? 'hidden' : 'hidden md:table-cell px-4 py-3'}
              aria-sort={sortColumn=== 'size' ? (sortDirection === 'asc' ? 'ascending' : 'descending') : 'none'}
            >
              <button
                onClick={() => handleSort('size')}
                className="flex items-center gap-1 hover:text-text transition uppercase"
              >
                {t('table.size')} {renderSortIcon('size')}
              </button>
            </th>
            {showDate && (
              <th
                className="hidden lg:table-cell px-4 py-3"
                aria-sort={sortColumn=== 'date' ? (sortDirection === 'asc' ? 'ascending' : 'descending') : 'none'}
              >
                <button
                  onClick={() => handleSort('date')}
                  className="flex items-center gap-1 hover:text-text transition uppercase"
                >
                  {t('table.date')} {renderSortIcon('date')}
                </button>
              </th>
            )}
            {showStatusColumn && (
              <th className={hasGroups ? 'px-1 sm:px-4 py-3 sm:w-[32%]' : 'px-1 sm:px-4 py-3 text-center'}>
                <span className="sr-only sm:not-sr-only">{t('table.status')}</span>
              </th>
            )}
            {hasActions && (
              <th className="px-1 sm:px-4 py-3 text-right">
                <span className="sr-only sm:not-sr-only">{t('table.actions')}</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {sortedRows.map(row => 'content' in row ? (
            <Fragment key={row.id}>{row.content}</Fragment>
          ) : (
            <tr
              key={row.id}
              className={`border-t border-surface-dark ${row.status === 'failed' || selectedIds?.has(row.id) ? 'bg-primary/10 hover:bg-primary/15' : 'bg-surface-light hover:bg-surface-dark/50'} transition duration-100${
                converting ? ' opacity-50 pointer-events-none' : ''
              }`}
            >
              {showCheckbox && (
                <td className="px-2 sm:px-3 py-3">
                  {onToggleSelect && row.selectable !== false && (
                    <SelectionButton
                      selected={selectedIds?.has(row.id) ?? false}
                      disabled={rowsDisabled || selectionDisabled}
                      onClick={() => onToggleSelect(row.id)}
                    />
                  )}
                </td>
              )}
              <td className="w-full min-w-[5.5rem] max-w-0 px-2 sm:px-4 py-3 sm:w-1/3">
                <div className="max-w-[14rem] md:max-w-[16rem]">
                  <span
                    className="font-medium text-text truncate block"
                    title={getDisplayFilename(row)}
                  >
                    {getDisplayFilename(row)}
                  </span>
                  {(() => {
                    const size = formatFileSize(row.conversion?.size_bytes ?? row.file.size_bytes)
                    const dateStr = (row.file.created_at || row.conversion?.created_at)
                      ? formatUtcTimestamp(row.conversion?.created_at || row.file.created_at!, dateOptions)
                      : null
                    const quality = !isPending && row.conversion?.quality ? row.conversion.quality : null
                    return (
                      <div className={`${hasGroups ? '' : 'lg:hidden'} text-[11px] leading-4 sm:text-xs normal-nums text-text-muted mt-0.5 flex flex-wrap gap-x-1.5`}>
                        {hasGroups && <span className="uppercase">{row.conversion?.compression_level || row.conversion?.media_type}</span>}
                        <span className={hasGroups ? '' : 'md:hidden'}>{size}</span>
                        {quality && !alwaysShowQuality && <span className={hasGroups ? 'uppercase' : 'xl:hidden uppercase'}>{quality}</span>}
                        {showDate && dateStr && <span className="lg:hidden">{dateStr}</span>}
                      </div>
                    )
                  })()}
                  {isPending && row.status === 'pending' && row.selectedFormat === 'tgs' && (
                    <p className="mt-1 text-xs text-text-muted">{stickerDescriptions.tgs}</p>
                  )}
                  {isPending && row.status === 'pending' && row.selectedFormat === 'svg'
                    && MULTIFRAME_SVG_INPUTS.has(row.file.media_type.toLowerCase()) && (
                    <p className="mt-1 text-xs text-text-muted">{t('table.svgFirstFrame')}</p>
                  )}
                  {row.status === 'failed' && (
                    <div className="mt-1">
                      <span className="inline-block text-[0.65rem] font-semibold uppercase tracking-wide bg-primary/20 px-2 py-0.5 rounded text-primary-light">
                        {t('table.failed')}
                      </span>
                      {row.statusMessage && (
                        <p className="mt-1 text-xs text-primary-light/90 break-words" title={row.statusMessage}>
                          {row.statusMessage}
                        </p>
                      )}
                      {row.selectedFormat === 'tgs' && row.fallbackFormat === 'telegram-webm'
                        && row.file.compatible_formats?.['telegram-webm'] && row.onFormatChange && (
                        <button
                          type="button"
                          className="mt-1 text-xs text-primary-light underline"
                          onClick={() => row.onFormatChange?.('telegram-webm')}
                        >
                          {t('table.selectTelegramWebm')}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              </td>
              <td hidden={hasGroups} className="px-1 sm:px-4 py-3 whitespace-nowrap">
                  {row.jobType === 'compression' ? (
                    isPending && row.compressionLevels && row.compressionLevels.length > 0 && row.onCompressionLevelChange ? (
                      <FormatDropdown
                        value={row.selectedCompressionLevel || ''}
                        formats={sortCompressionLevels(row.compressionLevels)}
                        onChange={(level) => row.onCompressionLevelChange!(level)}
                        placeholder={t('table.compressionLevelPlaceholder')}
                        title={`${t('table.compressionLevel')}: ${row.selectedCompressionLevel || 'default'}`}
                        presorted
                        descriptions={buildCompressionLevelDescriptions(row.compressionLevels)}
                      />
                    ) : (row.conversion?.compression_level || row.selectedCompressionLevel) ? (
                      <span
                        className="text-xs font-mono uppercase bg-primary/20 px-2 py-0.5 rounded text-primary-light"
                        title={`${t('table.compressionLevel')}: ${row.conversion?.compression_level || row.selectedCompressionLevel}`}
                      >
                        {row.conversion?.compression_level || row.selectedCompressionLevel}
                      </span>
                    ) : (
                      <span className="text-xs font-mono uppercase bg-surface-dark px-2 py-0.5 rounded text-text-muted">
                        {row.file.media_type}
                      </span>
                    )
                  ) : (row.conversion || row.selectedFormat) ? (
                    isPending && row.file.compatible_formats && Object.keys(row.file.compatible_formats).length > 0 && row.onFormatChange ? (
                      <FormatDropdown
                        value={row.selectedFormat || ''}
                        formats={Object.keys(row.file.compatible_formats!)}
                        descriptions={formatDescriptions([row])}
                        onChange={(format) => row.onFormatChange!(format)}
                        title={`${row.file.media_type} → ${row.selectedFormat || ''}`}
                        hasSearch={true}
                      />
                    ) : (
                      <span
                        className="text-xs font-mono uppercase bg-primary/20 px-2 py-0.5 rounded text-primary-light"
                        title={`${row.file.media_type} → ${row.conversion?.media_type || row.selectedFormat}`}
                      >
                        {row.conversion?.media_type || row.selectedFormat}
                      </span>
                    )
                  ) : (
                    <span className="text-xs font-mono uppercase bg-surface-dark px-2 py-0.5 rounded text-text-muted">
                      {row.file.media_type}
                    </span>
                  )}
              </td>
              {hasQuality && (
                <td className={`${alwaysShowQuality ? '' : 'hidden xl:table-cell '}px-1 sm:px-4 py-3 sm:w-1/5 whitespace-nowrap`}>
                  {(() => {
                    if (row.jobType === 'compression') {
                      return <span className="text-xs text-text-muted">—</span>
                    }
                    if (isPending) {
                      const qualities = row.selectedFormat ? row.file.compatible_formats?.[row.selectedFormat] : undefined
                      const qualityOrder: Record<string, number> = { low: 0, medium: 1, high: 2 }
                      const sortedQualities = qualities ? [...qualities].sort((a, b) => (qualityOrder[a] ?? 99) - (qualityOrder[b] ?? 99)) : undefined
                      return sortedQualities && sortedQualities.length > 0 && row.onQualityChange ? (
                        <FormatDropdown
                          value={row.selectedQuality || ''}
                          formats={sortedQualities}
                          onChange={(quality) => row.onQualityChange!(quality)}
                          placeholder={t('table.qualityPlaceholder')}
                          title={`Quality: ${row.selectedQuality || 'default'}`}
                          presorted
                          descriptions={buildQualityDescriptions(sortedQualities)}
                        />
                      ) : (
                        <span className="text-xs text-text-muted">—</span>
                      )
                    }
                    return row.conversion?.quality ? (
                      <span className="text-xs font-mono uppercase bg-primary/20 px-2 py-0.5 rounded text-primary-light">
                        {row.conversion.quality}
                      </span>
                    ) : (
                      <span className="text-xs text-text-muted">—</span>
                    )
                  })()}
                </td>
              )}
              <td
                className={hasGroups ? 'hidden' : 'hidden md:table-cell px-4 py-3 text-text-muted whitespace-nowrap'}
                title={row.conversion ? `${formatFileSize(row.file.size_bytes)} → ${formatFileSize(row.conversion.size_bytes)}` : undefined}
              >
                {formatFileSize(row.conversion?.size_bytes ?? row.file.size_bytes)}
              </td>
              {showDate && (
                <td className="hidden lg:table-cell px-4 py-3 text-text-muted whitespace-nowrap">
                  {(row.file.created_at || row.conversion?.created_at) &&
                    formatUtcTimestamp(row.conversion?.created_at || row.file.created_at!, dateOptions)
                  }
                </td>
              )}
              {showStatusColumn && (
                <td className="px-0.5 sm:px-4 py-3 whitespace-nowrap text-center">
                  {row.jobStatus ? (() => {
                    const label = t(`table.statusLabel.${row.jobStatus}`)
                    const tooltip = row.statusMessage ? `${label} — ${row.statusMessage}` : label
                    const icon =
                      row.jobStatus === 'completed' ? <FaCheckCircle className="text-success text-base" /> :
                      row.jobStatus === 'running' ? <FaSpinner className="text-primary-light text-base animate-spin" /> :
                      row.jobStatus === 'queued' ? <FaHourglassHalf className="text-text-muted text-base" /> :
                      row.jobStatus === 'cancelled' ? <FaBan className="text-text-muted text-base" /> :
                      <FaTimesCircle className="text-primary-light text-base" />
                    return (
                      <span className={`inline-flex w-full items-center gap-2 ${hasGroups ? 'text-text' : 'justify-center'}`} title={tooltip} aria-label={tooltip}>
                        {icon}
                        {hasGroups && <span className="hidden sm:inline">{label}</span>}
                      </span>
                    )
                  })() : null}
                </td>
              )}
              {hasActions && (
                <td className="px-1 sm:px-4 py-3">
                  <div className="flex gap-0.5 sm:gap-1.5 justify-end">
                    {row.onPreview && (
                      <button
                        onClick={row.onPreview}
                        disabled={rowsDisabled}
                        className="p-1.5 sm:p-2 rounded-lg text-text-muted hover:text-text hover:bg-surface-dark transition duration-200"
                        title={t('table.preview')}
                      >
                        <FaEye className="text-sm" />
                      </button>
                    )}
                    {row.onDownload && (
                      <button
                        onClick={row.onDownload}
                        disabled={rowsDisabled || row.isDownloading}
                        className="p-1.5 sm:p-2 rounded-lg text-success hover:bg-success/20 transition duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
                        title={t('table.download')}
                      >
                        <FaDownload className="text-sm" />
                      </button>
                    )}
                    {row.onRetry && (
                      <button
                        onClick={row.onRetry}
                        disabled={rowsDisabled || row.isRetrying}
                        className="p-1.5 sm:p-2 rounded-lg text-primary-light hover:bg-primary/20 transition duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
                        title={t('table.retry')}
                      >
                        <FaRedo className="text-sm" />
                      </button>
                    )}
                    {row.onCancel && (
                      <button
                        onClick={row.onCancel}
                        disabled={rowsDisabled || row.isCancelling}
                        className="p-1.5 sm:p-2 rounded-lg text-text-muted hover:text-text hover:bg-surface-dark transition duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
                        title={t('table.cancel')}
                      >
                        <FaTimes className="text-sm" />
                      </button>
                    )}
                    {row.onDelete && (
                      <button
                        onClick={row.onDelete}
                        disabled={rowsDisabled || row.isDeleting}
                        className="p-1.5 sm:p-2 rounded-lg text-primary-light hover:bg-primary/20 transition duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
                        title={t('table.delete')}
                      >
                        <FaTrash className="text-sm" />
                      </button>
                    )}
                  </div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default FileTable
