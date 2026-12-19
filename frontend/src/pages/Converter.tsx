import { lazy, Suspense, useState, useEffect, useEffectEvent, useRef, useMemo, useCallback } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { FaBan, FaCheckCircle, FaSyncAlt, FaDownload, FaTimes } from 'react-icons/fa'
import { FaListCheck } from 'react-icons/fa6'
import { useTranslation } from 'react-i18next'
import ModeToggle from '../components/ModeToggle'
import FileTable, { FileInfo, ConversionInfo } from '../components/FileTable'
import { isPreviewable } from '../components/previewUtils'
import { authFetch as fetch, apiJson, chunkedUpload, getUploadConfig, ApiError } from '../utils/api'
import { downloadBlob, downloadFile } from '../utils/download'
import { stripExtension } from '../utils/filename'
import {
  cancelJobs,
  createJob,
  createCompressionJob,
  isTerminalJobStatus,
  listJobs,
  listCompressionJobs,
  type ConversionJob,
  type CompressionJob,
} from '../utils/jobs'

const PreviewModal = lazy(() => import('../components/PreviewModal'))

type ConversionMode = 'convert' | 'compress'
type JobKind = ConversionMode
const SUBMISSION_CONCURRENCY = 6

/** Logical ordering for compression-level presets (weakest → strongest). */
const COMPRESSION_LEVEL_ORDER: Record<string, number> = { light: 0, balanced: 1, max: 2 }

function sortCompressionLevels(levels: string[]): string[] {
  return [...levels].sort((a, b) => (COMPRESSION_LEVEL_ORDER[a] ?? 99) - (COMPRESSION_LEVEL_ORDER[b] ?? 99))
}

interface FormatPreferences {
  defaults: Record<string, string>
  aliases: Record<string, string>
}

const emptyFormatPreferences: FormatPreferences = { defaults: {}, aliases: {} }

async function loadFormatPreferences(): Promise<FormatPreferences> {
  try {
    const data = await apiJson<{
      defaults: { input_format: string; output_format: string }[]
      aliases: Record<string, string>
    }>('/api/default-formats')
    return {
      defaults: Object.fromEntries(data.defaults.map(d => [d.input_format, d.output_format])),
      aliases: data.aliases || {},
    }
  } catch {
    return emptyFormatPreferences
  }
}

interface PendingFile {
  file: FileInfo
  mode: ConversionMode
  selectedFormat: string
  selectedQuality?: string
  selectedCompressionLevel?: string
  status: 'pending' | 'queued' | 'running' | 'failed' | 'cancelled'
  errorMessage?: string
  fallbackFormat?: string
}

interface CompletedConversion {
  file: FileInfo
  conversion: ConversionInfo
  mode: ConversionMode
}

function getIsMacPlatform() {
  if (typeof navigator === 'undefined') return false

  const platform = (navigator as Navigator & { userAgentData?: { platform?: string } }).userAgentData?.platform
    || navigator.platform
    || navigator.userAgent
  return /mac|iphone|ipad|ipod/i.test(platform)
}

function HotkeyHint({ label, className = '' }: { label: string; className?: string }) {
  return (
    <span className={`text-[11px] tracking-[0.12em] ${className || 'text-text-muted/70'}`}>
      {label}
    </span>
  )
}

function UploadProgressBar({ percent }: { percent: number }) {
  return (
    <div className="flex items-center gap-2">
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="h-1.5 w-40 overflow-hidden rounded-full bg-text-muted/30"
      >
        <div
          className="h-full rounded-full bg-linear-to-r/srgb from-primary via-primary-light to-primary bg-[length:200%_100%] animate-shimmer motion-reduce:animate-none transition-[width] duration-200"
          style={{ width: `${Math.max(percent, 3)}%` }}
        />
      </div>
      <span className="w-10 text-end text-xs tabular-nums">{percent}%</span>
    </div>
  )
}

function UrlUpload({
  value,
  disabled,
  onChange,
  onSubmit,
}: {
  value: string
  disabled: boolean
  onChange: (value: string) => void
  onSubmit: () => void
}) {
  const { t } = useTranslation()
  const isValidUrl = value.trim().length > 0 && /^https?:\/\/.+/i.test(value.trim())

  return (
    <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
      <input
        type="url"
        inputMode="url"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => { if (event.key === 'Enter' && !event.nativeEvent.isComposing && !event.ctrlKey && !event.metaKey && isValidUrl && !disabled) onSubmit() }}
        aria-label={t('converter.urlUploadHint')}
        placeholder={t('converter.urlUploadHint')}
        disabled={disabled}
        className="w-full min-w-0 rounded-lg border border-text-muted/25 bg-surface-dark/20 px-3 py-2 text-base sm:text-sm text-text outline-hidden transition duration-200 placeholder:text-text-muted/80 focus:border-primary/60 focus:ring-2 focus:ring-primary/20 disabled:cursor-not-allowed disabled:opacity-60"
      />
      <button
        type="button"
        disabled={disabled || !isValidUrl}
        onClick={onSubmit}
        className="shrink-0 rounded-lg border border-primary/50 bg-primary/10 px-4 py-2 text-sm font-semibold text-primary-light transition duration-150 enabled:hover:bg-primary/20 disabled:cursor-not-allowed disabled:border-text-muted/25 disabled:bg-transparent disabled:text-text-muted"
      >
        {t('converter.addUrl')}
      </button>
    </div>
  )
}

async function getResponseDetail(response: Response) {
  try {
    const errorData = await response.json()
    return typeof errorData?.detail === 'string' ? errorData.detail : response.statusText
  } catch {
    return response.statusText
  }
}

function isReadyPendingFile(status: PendingFile['status']) {
  return status === 'pending' || status === 'failed' || status === 'cancelled'
}

function isSubmittedPendingFile(status: PendingFile['status']) {
  return status === 'queued' || status === 'running'
}

function Converter() {
  const location = useLocation()
  const navigate = useNavigate()
  const { t } = useTranslation()
  const [pendingFiles, setPendingFiles] = useState<PendingFile[]>([])
  const [completedConversions, setCompletedConversions] = useState<CompletedConversion[]>([])
  const [mode, setMode] = useState<ConversionMode>('convert')
  const [uploading, setUploading] = useState(false)
  const [uploadCount, setUploadCount] = useState(0)
  const [uploadPercent, setUploadPercent] = useState<number | null>(null)
  const uploadProgressRef = useRef({ pending: 0, totalBytes: 0, sentBytes: 0 })
  const [ignoredUploadCount, setIgnoredUploadCount] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [submittingJobs, setSubmittingJobs] = useState(false)
  const [cancellingBatch, setCancellingBatch] = useState(false)
  const stopSubmissionRef = useRef(false)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  const [downloadingId, setDownloadingId] = useState<string | null>(null)
  const [downloadingAll, setDownloadingAll] = useState(false)
  const [autoDownload, setAutoDownload] = useState(false)
  const [dragOver, setDragOver] = useState(false)
  const [urlInput, setUrlInput] = useState('')
  const [formatPreferences, setFormatPreferences] = useState<FormatPreferences | null>(null)
  const preferencesRequest = useRef<Promise<FormatPreferences> | null>(null)
  const formatAliases = formatPreferences?.aliases ?? emptyFormatPreferences.aliases
  const [defaultQualities, setDefaultQualities] = useState<Record<string, string>>({})
  const [defaultCompressionLevels, setDefaultCompressionLevels] = useState<Record<string, string>>({})
  const [compressionLevelsByFormat, setCompressionLevelsByFormat] = useState<Record<string, string[]>>({})
  const [compressibleFormats, setCompressibleFormats] = useState<Set<string>>(new Set())
  const [previewFile, setPreviewFile] = useState<{ id: string; filename: string; mediaType: string } | null>(null)
  const [activeJobCount, setActiveJobCount] = useState(0)
  const [chunkSize, setChunkSize] = useState(0)

  // Keep mutable references so polling can read latest values without
  // forcing the interval effect to restart on every render.
  const activeJobsRef = useRef(new Map<string, { kind: JobKind; sourceId: string; status: ConversionJob['status'] }>())
  const pendingFilesRef = useRef(pendingFiles)
  const autoDownloadRef = useRef(autoDownload)
  const handleDownloadRef = useRef<(c: ConversionInfo) => Promise<void>>(async () => {})
  const handleJobTransitionRef = useRef<(job: ConversionJob | CompressionJob, kind: JobKind) => Promise<void>>(async () => {})
  const pollJobsRef = useRef<() => Promise<boolean>>(async () => false)

  // Load auto-download setting, default format mappings, and default quality mappings
  useEffect(() => {
    fetch('/api/settings')
      .then(r => r.ok ? r.json() : Promise.reject())
      .then(data => setAutoDownload(!!data.auto_download))
      .catch(() => {})
    preferencesRequest.current ??= loadFormatPreferences()
    preferencesRequest.current.then(setFormatPreferences)
    fetch('/api/default-qualities')
      .then(r => r.ok ? r.json() : Promise.reject())
      .then((data: { defaults: { output_format: string; quality: string }[] }) => {
        const map: Record<string, string> = {}
        for (const d of data.defaults) map[d.output_format] = d.quality
        setDefaultQualities(map)
      })
      .catch(() => {})
    fetch('/api/compressors')
      .then(r => r.ok ? r.json() : Promise.reject())
      .then((data: { compressors: { name: string; supported_formats: string[]; formats_with_compression_levels: string[]; compression_levels: string[] }[] }) => {
        const levelsByFormat: Record<string, Set<string>> = {}
        const compressible = new Set<string>()
        for (const c of data.compressors) {
          for (const fmt of c.supported_formats) {
            compressible.add(fmt)
            if (!levelsByFormat[fmt]) levelsByFormat[fmt] = new Set()
          }
          for (const fmt of c.formats_with_compression_levels) {
            if (!levelsByFormat[fmt]) levelsByFormat[fmt] = new Set()
            for (const level of c.compression_levels) levelsByFormat[fmt].add(level)
          }
        }
        const resolved: Record<string, string[]> = {}
        for (const [fmt, levels] of Object.entries(levelsByFormat)) {
          resolved[fmt] = sortCompressionLevels([...levels])
        }
        setCompressionLevelsByFormat(resolved)
        setCompressibleFormats(compressible)
      })
      .catch(() => {})
    fetch('/api/default-compression-levels')
      .then(r => r.ok ? r.json() : Promise.reject())
      .then((data: { defaults: { media_format: string; compression_level: string }[] }) => {
        const map: Record<string, string> = {}
        for (const d of data.defaults) map[d.media_format] = d.compression_level
        setDefaultCompressionLevels(map)
      })
      .catch(() => {})
    getUploadConfig()
      .then(data => setChunkSize(data.max_chunk_size))
      .catch(() => {})
  }, [])

  const compressionLevelsForFile = useCallback((file: FileInfo): string[] => {
    const direct = compressionLevelsByFormat[file.media_type]
    if (direct) return direct
    const aliased = formatAliases[file.media_type]
    return (aliased && compressionLevelsByFormat[aliased]) || []
  }, [compressionLevelsByFormat, formatAliases])

  const isCompressible = useCallback((file: FileInfo): boolean => {
    if (compressibleFormats.has(file.media_type)) return true
    const aliased = formatAliases[file.media_type]
    return !!aliased && compressibleFormats.has(aliased)
  }, [compressibleFormats, formatAliases])

  const computeConvertSelection = useCallback((file: FileInfo, preferences: FormatPreferences) => {
    const sortedFormats = file.compatible_formats ? Object.keys(file.compatible_formats).sort() : []
    const inputExt = file.extension?.replace(/^\./, '') || file.media_type || ''
    const normalizedExt = preferences.aliases[inputExt] || inputExt
    const extensionDefault = preferences.defaults[normalizedExt] || preferences.defaults[inputExt]
    const webVideoDefault = file.media_type === 'webvideo' ? preferences.defaults.webvideo : undefined
    const selectedFormat = [webVideoDefault, extensionDefault]
      .find(format => format && sortedFormats.includes(format)) || sortedFormats[0] || ''
    const qualities = (selectedFormat && file.compatible_formats?.[selectedFormat]) || []
    const dq = defaultQualities[selectedFormat]
    const selectedQuality = qualities.length > 0
      ? (dq && qualities.includes(dq) ? dq : (qualities.includes('medium') ? 'medium' : undefined))
      : undefined
    return { selectedFormat, selectedQuality }
  }, [defaultQualities])

  const computeCompressSelection = useCallback((file: FileInfo) => {
    const levels = compressionLevelsForFile(file)
    if (levels.length === 0) return { selectedCompressionLevel: undefined as string | undefined }
    // Defaults are stored under the canonical format (e.g. ``jpeg``), so fall
    // back to the aliased media type so a ``jpg`` upload picks up a ``jpeg`` default.
    const aliased = formatAliases[file.media_type]
    const dq = defaultCompressionLevels[file.media_type] ?? (aliased ? defaultCompressionLevels[aliased] : undefined)
    const selectedCompressionLevel = (dq && levels.includes(dq))
      ? dq
      : (levels.includes('balanced') ? 'balanced' : sortCompressionLevels(levels)[0])
    return { selectedCompressionLevel }
  }, [compressionLevelsForFile, defaultCompressionLevels, formatAliases])

  const makePendingFile = useCallback((file: FileInfo, forMode: ConversionMode, preferences = formatPreferences): PendingFile => {
    if (forMode === 'compress') {
      const { selectedCompressionLevel } = computeCompressSelection(file)
      return { file, mode: 'compress', selectedFormat: '', selectedCompressionLevel, status: 'pending' }
    }
    const { selectedFormat, selectedQuality } = computeConvertSelection(file, preferences ?? emptyFormatPreferences)
    return { file, mode: 'convert', selectedFormat, selectedQuality, status: 'pending' }
  }, [computeCompressSelection, computeConvertSelection, formatPreferences])

  const handleModeChange = useCallback((nextMode: ConversionMode) => {
    setMode(nextMode)
    setError(null)
    // Preserve uploaded files; remap only mode-specific controls for rows that
    // have not yet been submitted. In-flight (queued/running) rows keep their
    // original operation so their jobs continue tracking correctly.
    setPendingFiles(prev => prev.map(pf => {
      if (isSubmittedPendingFile(pf.status)) return pf
      const remapped = makePendingFile(pf.file, nextMode)
      return { ...remapped, status: 'pending', errorMessage: undefined }
    }))
  }, [makePendingFile])

  // Read the latest mode and settings without importing the same navigation twice.
  const importFiles = useEffectEvent((incoming: FileInfo[], preferences: FormatPreferences) => {
    const files = incoming.map(file => makePendingFile(file, mode, preferences))
    setPendingFiles(prev => [...files, ...prev])
    navigate(location.pathname, { replace: true })
  })

  useEffect(() => {
    const incoming = location.state?.files as FileInfo[] | undefined
    if (!incoming) return
    let active = true
    preferencesRequest.current?.then(preferences => {
      if (active) importFiles(incoming, preferences)
    })
    return () => { active = false }
  }, [location.state])

  const processFiles = async (files: File[]) => {
    if (files.length === 0) return

    setUploading(true)
    setError(null)
    setIgnoredUploadCount(0)
    // Pasted files can start another batch before the current one finishes.
    // Keep completed bytes until every overlapping batch has settled.
    const progress = uploadProgressRef.current
    progress.pending += files.length
    progress.totalBytes += files.reduce((sum, file) => sum + file.size, 0)
    setUploadCount(progress.pending)
    const reportProgress = () => {
      setUploadPercent(progress.totalBytes > 0 ? Math.round((progress.sentBytes / progress.totalBytes) * 100) : 100)
    }
    reportProgress()

    const sentBytes = new Array<number>(files.length).fill(0)
    const reportSent = (index: number, bytes: number) => {
      progress.sentBytes += bytes - sentBytes[index]
      sentBytes[index] = bytes
      reportProgress()
    }

    const promises = files.map(async (file, index) => {
      try {
        let data: { metadata: FileInfo }

        if (chunkSize > 0 && file.size > chunkSize) {
          try {
            data = await chunkedUpload(file, chunkSize, (p) => reportSent(index, p.bytesUploaded)) as { metadata: FileInfo }
          } catch (err) {
            if (err instanceof ApiError && err.status === 422) {
              setIgnoredUploadCount((prev) => prev + 1)
              return null
            }
            throw err
          }
        } else {
          const formData = new FormData()
          formData.append('file', file)

          const response = await fetch('/api/files', {
            method: 'POST',
            body: formData,
          })

          if (!response.ok) {
            const detail = await getResponseDetail(response)
            if (response.status === 422) {
              setIgnoredUploadCount((prev) => prev + 1)
              return null
            }
            throw new Error(`Upload failed for ${file.name}: ${detail}`)
          }

          data = await response.json()
          reportSent(index, file.size)
        }
        const fileInfo: FileInfo = {
          id: data.metadata.id,
          original_filename: data.metadata.original_filename,
          media_type: data.metadata.media_type,
          extension: data.metadata.extension,
          size_bytes: data.metadata.size_bytes,
          created_at: data.metadata.created_at,
          compatible_formats: data.metadata.compatible_formats,
        }

        // In compress mode, a file may upload successfully (it has conversions)
        // yet have no compressor for its media type. Treat those as ignored.
        if (mode === 'compress' && !isCompressible(fileInfo)) {
          setIgnoredUploadCount((prev) => prev + 1)
          return null
        }

        const preferences = mode === 'convert' ? await preferencesRequest.current : formatPreferences
        const pending = makePendingFile(fileInfo, mode, preferences)

        // Add to pending list immediately as each upload completes
        setPendingFiles((prev) => [...prev, pending])
      } finally {
        progress.pending -= 1
        setUploadCount(progress.pending)
      }
    })

    const results = await Promise.allSettled(promises)

    const errors = results
      .filter((r): r is PromiseRejectedResult => r.status === 'rejected')
      .map((r) => (r.reason instanceof Error ? r.reason.message : 'Upload failed'))

    if (errors.length > 0) {
      setError(errors.join('; '))
    }

    if (progress.pending === 0) {
      uploadProgressRef.current = { pending: 0, totalBytes: 0, sentBytes: 0 }
      setUploading(false)
      setUploadPercent(null)
    }
  }

  const processUrlUpload = async () => {
    const url = urlInput.trim()
    if (!url) return

    setUploading(true)
    setError(null)
    setIgnoredUploadCount(0)
    setUploadCount(1)

    try {
      const response = await fetch('/api/files/url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
      })

      if (!response.ok) {
        const detail = await getResponseDetail(response)
        if (response.status === 422 && detail === 'File has no supported conversions for the detected media type') {
          setIgnoredUploadCount(1)
          return
        }
        throw new Error(detail)
      }

      const data = await response.json()
      // Endpoint returns a list of files — a single URL may resolve to
      // multiple files (e.g. a playlist).
      const uploadedFiles: FileInfo[] = Array.isArray(data.files)
        ? data.files.map((meta: FileInfo) => ({
            id: meta.id,
            original_filename: meta.original_filename,
            media_type: meta.media_type,
            extension: meta.extension,
            size_bytes: meta.size_bytes,
            created_at: meta.created_at,
            compatible_formats: meta.compatible_formats,
          }))
        : []

      if (uploadedFiles.length === 0) {
        setIgnoredUploadCount(1)
        return
      }

      // In compress mode, drop any uploaded files that have no compressor.
      const compressibleFiles = mode === 'compress'
        ? uploadedFiles.filter(f => isCompressible(f))
        : uploadedFiles
      const ignoredCount = uploadedFiles.length - compressibleFiles.length
      if (ignoredCount > 0) {
        setIgnoredUploadCount(ignoredCount)
      }

      if (compressibleFiles.length === 0) {
        return
      }

      setUploadCount(compressibleFiles.length)

      const preferences = mode === 'convert' ? await preferencesRequest.current : formatPreferences
      const pendings = compressibleFiles.map(file => makePendingFile(file, mode, preferences))

      setPendingFiles((prev) => [...prev, ...pendings])
      setUrlInput('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'URL upload failed')
    } finally {
      setUploading(false)
      setUploadCount(0)
    }
  }

  const handleFileSelect = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = event.target.files
    if (!files || files.length === 0) return
    await processFiles(Array.from(files))
    event.target.value = ''
  }

  const handleDrop = async (event: React.DragEvent) => {
    event.preventDefault()
    setDragOver(false)
    const files = Array.from(event.dataTransfer.files)
    await processFiles(files)
  }

  const handleDragOver = (event: React.DragEvent) => {
    event.preventDefault()
    setDragOver(true)
  }

  const handleDragLeave = () => {
    setDragOver(false)
  }

  const handlePaste = async (event: ClipboardEvent) => {
    const clipboard = event.clipboardData
    if (!clipboard) return

    const fileKey = (f: File) => `${f.name}|${f.size}|${f.type}|${f.lastModified}`
    const directFiles = Array.from(clipboard.files ?? [])
    const seenKeys = new Set(directFiles.map(fileKey))
    const itemFiles: File[] = []
    if (clipboard.items) {
      for (const item of Array.from(clipboard.items)) {
        if (item.kind !== 'file') continue
        const file = item.getAsFile()
        if (!file) continue
        const key = fileKey(file)
        if (seenKeys.has(key)) continue
        seenKeys.add(key)
        itemFiles.push(file)
      }
    }

    const files = [...directFiles, ...itemFiles]
    if (files.length > 0) {
      event.preventDefault()
      await processFiles(files)
    }
  }

  const handleFormatChange = (fileId: string, format: string) => {
    setPendingFiles((prev) =>
      prev.map((pf) => {
        if (pf.file.id !== fileId) return pf
        const qualities = pf.file.compatible_formats?.[format] || []
        const dq = defaultQualities[format]
        const selectedQuality = qualities.length > 0
          ? (dq && qualities.includes(dq) ? dq : (qualities.includes('medium') ? 'medium' : undefined))
          : undefined
        return { ...pf, selectedFormat: format, selectedQuality, status: 'pending', errorMessage: undefined, fallbackFormat: undefined }
      })
    )
  }

  const handleQualityChange = (fileId: string, quality: string) => {
    setPendingFiles((prev) =>
      prev.map((pf) =>
        pf.file.id === fileId ? { ...pf, selectedQuality: quality } : pf
      )
    )
  }

  const handleCompressionLevelChange = (fileId: string, level: string) => {
    setPendingFiles((prev) =>
      prev.map((pf) =>
        pf.file.id === fileId ? { ...pf, selectedCompressionLevel: level } : pf
      )
    )
  }

  const handleDelete = async (
    fileId: string,
    isPending: boolean,
    completed?: { outputId: string; mode: ConversionMode },
  ) => {
    setDeletingId(fileId)
    try {
      // A completed result's trash icon deletes its output, not the original
      // upload: /api/files/{id} removes the upload, which stays available
      // (and reusable) for the Keep Original Files setting.
      const url = isPending
        ? `/api/files/${fileId}`
        : `/api/${completed!.mode === 'compress' ? 'compressions' : 'conversions'}/${completed!.outputId}`
      const response = await fetch(url, { method: 'DELETE' })
      if (!response.ok) throw new Error(t('converter.deleteFailed'))

      if (isPending) {
        setPendingFiles((prev) => prev.filter((pf) => pf.file.id !== fileId))
      } else {
        setCompletedConversions((prev) => prev.filter((cc) => cc.file.id !== fileId))
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : t('converter.deleteFailed'))
    } finally {
      setDeletingId(null)
    }
  }

  const markCancelled = useCallback((sources: Set<string>) => {
    setPendingFiles(prev => prev.map(row =>
      sources.has(row.file.id) ? { ...row, status: 'cancelled', errorMessage: undefined } : row
    ))
  }, [])

  const cancelActiveJobs = async () => {
    const tracked = activeJobsRef.current
    const requests = (['convert', 'compress'] as const).map(async kind => {
      const ids = [...tracked].filter(([, entry]) => entry.kind === kind).map(([id]) => id)
      if (!ids.length) return
      const cancelled = await cancelJobs(kind, ids)
      const sources = new Set<string>()
      for (const id of cancelled) {
        const entry = tracked.get(id)
        if (!entry) continue
        tracked.delete(id)
        sources.add(entry.sourceId)
      }
      markCancelled(sources)
    })
    const results = await Promise.allSettled(requests)
    if (results.some(result => result.status === 'rejected')) setError(t('history.bulkCancelFailed'))
    setActiveJobCount(tracked.size)
    setCancellingBatch(false)
    // Publication may have won the race. Reconcile any jobs the server skipped.
    if (tracked.size) await pollJobsRef.current()
  }

  const handleCancelBatch = () => {
    setCancellingBatch(true)
    setError(null)
    // Wait for in-flight submissions to return their IDs before cancelling.
    if (submittingJobs) stopSubmissionRef.current = true
    else void cancelActiveJobs()
  }

  const handleConvertAll = async () => {
    if (pendingFiles.length === 0) return

    stopSubmissionRef.current = false
    setSubmittingJobs(true)
    setError(null)

    const filesToProcess = pendingFiles.filter((pf) => {
      if (!isReadyPendingFile(pf.status)) return false
      return pf.mode === 'compress' ? isCompressible(pf.file) : !!pf.selectedFormat
    })
    const fileIdsToProcess = new Set(filesToProcess.map(({ file }) => file.id))

    if (fileIdsToProcess.size === 0) {
      setSubmittingJobs(false)
      return
    }

    setPendingFiles((prev) =>
      prev.map((pf) =>
        fileIdsToProcess.has(pf.file.id)
          ? { ...pf, status: 'pending', errorMessage: undefined, fallbackFormat: undefined }
          : pf
      )
    )

    const errors: string[] = []
    // getRandomValues also works on self-hosted HTTP origins without randomUUID.
    const batchId = filesToProcess.length > 1
      ? Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
      : undefined
    const submit = async (pf: PendingFile) => {
      const { file } = pf
      try {
        const job: ConversionJob | CompressionJob = pf.mode === 'compress'
          ? await createCompressionJob({ id: file.id, batch_id: batchId, compression_level: pf.selectedCompressionLevel ?? null })
          : await createJob({ id: file.id, batch_id: batchId, output_format: pf.selectedFormat, quality: pf.selectedQuality ?? null })
        if (isTerminalJobStatus(job.status)) {
          await handleJobTransitionRef.current(job, pf.mode)
          return
        }
        activeJobsRef.current.set(job.id, { kind: pf.mode, sourceId: file.id, status: job.status })
        setActiveJobCount(activeJobsRef.current.size)

        // Keep submitted files visible in the pending list while the worker
        // processes them, but distinguish them from files still waiting for
        // the user to queue.
        setPendingFiles((prev) =>
          prev.map((row) =>
            row.file.id === file.id
              ? { ...row, status: job.status === 'running' ? 'running' : 'queued', errorMessage: undefined }
              : row
          )
        )
      } catch (err) {
        const fallback = pf.mode === 'compress'
          ? `Compression failed for ${file.original_filename}`
          : `Conversion failed for ${file.original_filename}`
        const message = err instanceof Error ? err.message : fallback
        setPendingFiles((prev) =>
          prev.map((row) =>
            row.file.id === file.id
              ? { ...row, status: 'failed', errorMessage: message }
              : row
          )
        )
        errors.push(message)
      }
    }

    // Keep large batches interruptible instead of filling the browser's request queue.
    for (let i = 0; i < filesToProcess.length && !stopSubmissionRef.current; i += SUBMISSION_CONCURRENCY) {
      await Promise.all(filesToProcess.slice(i, i + SUBMISSION_CONCURRENCY).map(submit))
    }
    if (errors.length > 0) setError(errors.join('; '))
    setSubmittingJobs(false)
    if (stopSubmissionRef.current) {
      await cancelActiveJobs()
      return
    }

    // Trigger an immediate poll so very-fast jobs surface without waiting for
    // the next interval, then let the polling effect take over.
    await pollJobsRef.current()
  }

  const triggerDownloads = async (conversions: CompletedConversion[]) => {
    if (conversions.length === 0) return
    if (conversions.length === 1) {
      await handleDownload(conversions[0].conversion)
    } else {
      setDownloadingAll(true)
      setError(null)
      try {
        const conversionIds = conversions.map(cc => cc.conversion.id)
        const response = await fetch('/api/files/batch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ file_ids: conversionIds }),
        })
        if (!response.ok) throw new Error('Batch download failed')
        const filename = `transmute_batch_${new Date().toISOString().split('T')[0]}.zip`; 
        const blob = await response.blob();
        downloadBlob(blob, filename);
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Batch download failed')
      } finally {
        setDownloadingAll(false)
      }
    }
  }

  const handleDownload = async (conversion: ConversionInfo) => {
    setDownloadingId(conversion.id)
    try {
      let filename = stripExtension(conversion.original_filename || 'download')
      filename += conversion.extension || ''

      await downloadFile(`/api/files/${conversion.id}`, filename, chunkSize)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Download failed')
    } finally {
      setDownloadingId(null)
    }
  }

  const handleDownloadAll = async () => {
    if (completedConversions.length === 0) return
    await triggerDownloads(completedConversions)
  }

  // Refresh per-render refs used by the polling loop.
  useEffect(() => { pendingFilesRef.current = pendingFiles }, [pendingFiles])
  useEffect(() => { autoDownloadRef.current = autoDownload }, [autoDownload])
  useEffect(() => { handleDownloadRef.current = handleDownload })

  // Apply a per-job status transition: completed -> move to completed list,
  // failed/cancelled -> make the source editable for another submission.
  const handleJobTransition = useCallback(async (job: ConversionJob | CompressionJob, kind: JobKind) => {
    const sourceId = job.source_file_id
    if (job.status === 'completed' && job.output_file_id) {
      const pf = pendingFilesRef.current.find(p => p.file.id === sourceId)
      const sourceFile = pf?.file
      if (!sourceFile) return

      let conversion: ConversionInfo
      if (kind === 'compress') {
        const compJob = job as CompressionJob
        // Compression keeps the source format; enrich size/extension from the
        // canonical compressions list, falling back to the source file.
        try {
          const data = await apiJson<{ compressions: Array<ConversionInfo & { id: string; compression_level?: string }> }>(
            '/api/compressions/complete',
          )
          const match = data.compressions.find(c => c.id === compJob.output_file_id)
          if (match) {
            conversion = {
              id: match.id,
              original_filename: match.original_filename,
              media_type: match.media_type,
              extension: match.extension,
              size_bytes: match.size_bytes,
              created_at: match.created_at,
              compression_level: match.compression_level || compJob.compression_level || undefined,
            }
          } else {
            throw new Error('not found')
          }
        } catch {
          conversion = {
            id: compJob.output_file_id!,
            original_filename: sourceFile.original_filename,
            media_type: sourceFile.media_type,
            extension: sourceFile.extension,
            size_bytes: 0,
            created_at: compJob.completed_at || new Date().toISOString(),
            compression_level: compJob.compression_level || undefined,
          }
        }
        setCompletedConversions(prev => [{ file: sourceFile, conversion, mode: 'compress' }, ...prev])
      } else {
        const convJob = job as ConversionJob
        // Best-effort enrich from the canonical conversion list so size/extension
        // match what the History page would show. Fall back to the job payload.
        try {
          const data = await apiJson<{ conversions: Array<ConversionInfo & { id: string }> }>(
            '/api/conversions/complete',
          )
          const match = data.conversions.find(c => c.id === convJob.output_file_id)
          if (match) {
            conversion = {
              id: match.id,
              original_filename: match.original_filename,
              media_type: match.media_type,
              extension: match.extension,
              size_bytes: match.size_bytes,
              created_at: match.created_at,
              quality: match.quality,
            }
          } else {
            throw new Error('not found')
          }
        } catch {
          const format = convJob.output_format === 'telegram-webm' ? 'webm' : convJob.output_format
          const suffix = format === 'kepub' ? 'kepub.epub' : format
          const ext = suffix.startsWith('.') ? suffix : `.${suffix}`
          conversion = {
            id: convJob.output_file_id!,
            original_filename: sourceFile.original_filename,
            media_type: format,
            extension: ext,
            size_bytes: 0,
            created_at: convJob.completed_at || new Date().toISOString(),
            quality: convJob.quality || undefined,
          }
        }
        setCompletedConversions(prev => [{ file: sourceFile, conversion, mode: 'convert' }, ...prev])
      }

      setPendingFiles(prev => prev.filter(p => p.file.id !== sourceId))

      if (autoDownloadRef.current) {
        try { await handleDownloadRef.current(conversion) } catch { /* ignore */ }
      }
      return
    }

    if (job.status === 'failed') {
      const fallbackFormat = 'fallback_format' in job ? job.fallback_format ?? undefined : undefined
      setPendingFiles(prev => prev.map(p =>
        p.file.id === sourceId
          ? { ...p, status: 'failed', fallbackFormat, errorMessage: job.error_message || t('table.statusLabel.failed') }
          : p
      ))
      return
    }

    if (job.status === 'queued' || job.status === 'running') {
      const pendingStatus: PendingFile['status'] = job.status
      setPendingFiles(prev => prev.map(p =>
        p.file.id === sourceId
          ? { ...p, status: pendingStatus, errorMessage: undefined }
          : p
      ))
      return
    }

    if (job.status === 'cancelled') markCancelled(new Set([sourceId]))
  }, [markCancelled, t])

  useEffect(() => { handleJobTransitionRef.current = handleJobTransition }, [handleJobTransition])

  // Poll the job endpoints once. Returns true when at least one tracked job is
  // still non-terminal, so callers can decide whether to keep the spinner up.
  const pollJobs = useCallback(async (): Promise<boolean> => {
    const tracked = activeJobsRef.current
    const ids = [...tracked.keys()]
    if (ids.length === 0) {
      setActiveJobCount(0)
      return false
    }
    try {
      const kinds = new Set([...tracked.values()].map(entry => entry.kind))
      const [convJobs, compJobs] = await Promise.all([
        kinds.has('convert') ? listJobs() : Promise.resolve([] as ConversionJob[]),
        kinds.has('compress') ? listCompressionJobs() : Promise.resolve([] as CompressionJob[]),
      ])
      const byId = new Map([...convJobs, ...compJobs].map(job => [job.id, job]))
      for (const id of ids) {
        const job = byId.get(id)
        const entry = tracked.get(id)
        // A cancellation or another poll may already have retired this job.
        if (!entry || entry.status === job?.status) continue
        if (!job) {
          // A terminal job can be removed from Jobs between polls.
          tracked.delete(id)
          setPendingFiles(prev => prev.map(row =>
            row.file.id === entry.sourceId ? { ...row, status: 'pending' } : row
          ))
          continue
        }
        if (isTerminalJobStatus(job.status)) tracked.delete(id)
        else entry.status = job.status
        await handleJobTransitionRef.current(job, entry.kind)
      }
      setActiveJobCount(tracked.size)
      return tracked.size > 0
    } catch {
      // Suppress polling errors; the next tick will retry.
      return true
    }
  }, [])

  useEffect(() => { pollJobsRef.current = pollJobs }, [pollJobs])

  // Schedule polling while there are non-terminal tracked jobs.
  useEffect(() => {
    if (activeJobCount === 0) return
    const handle = window.setInterval(() => { void pollJobs() }, 2500)
    return () => window.clearInterval(handle)
  }, [activeJobCount, pollJobs])

  const clearIgnoredUploads = useCallback(() => {
    setIgnoredUploadCount(0)
  }, [])

  const handleClearPending = useCallback(() => {
    activeJobsRef.current.clear()
    setActiveJobCount(0)
    setPendingFiles([])
    clearIgnoredUploads()
  }, [clearIgnoredUploads])

  const handleClearCompleted = useCallback(() => {
    setCompletedConversions([])
    clearIgnoredUploads()
  }, [clearIgnoredUploads])

  // Files that can actually be acted on for their own mode. Conversion rows
  // need at least one compatible output format; compression rows need a
  // registered compressor for their media type.
  const convertableFiles = useMemo(() =>
    pendingFiles.filter(pf => pf.mode === 'compress'
      ? isCompressible(pf.file)
      : !!(pf.file.compatible_formats && Object.keys(pf.file.compatible_formats).length > 0)
    ),
    [pendingFiles, isCompressible]
  )

  const readyFilesToConvert = useMemo(() =>
    convertableFiles.filter(pf => isReadyPendingFile(pf.status)),
    [convertableFiles]
  )

  const convertRows = useMemo(() => readyFilesToConvert.filter(pf => pf.mode === 'convert'), [readyFilesToConvert])
  const compressRows = useMemo(() => readyFilesToConvert.filter(pf => pf.mode === 'compress'), [readyFilesToConvert])

  // Only editable rows participate in bulk format and quality changes.
  const commonFormats = useMemo(() => {
    if (convertRows.length === 0) return []
    const sets = convertRows.map(pf =>
      new Set(pf.file.compatible_formats ? Object.keys(pf.file.compatible_formats) : [])
    )
    const first = sets[0]
    return [...first].filter(f => sets.every(s => s.has(f))).sort()
  }, [convertRows])

  // Intersection of qualities across conversion files that have quality options for their selected format
  const commonQualities = useMemo(() => {
    const qualityOrder: Record<string, number> = { low: 0, medium: 1, high: 2 }
    const qualitySets = convertRows
      .map(pf => {
        if (!pf.selectedFormat) return null
        const q = pf.file.compatible_formats?.[pf.selectedFormat]
        return q && q.length > 0 ? new Set(q) : null
      })
      .filter((s): s is Set<string> => s !== null)
    if (qualitySets.length === 0) return []
    const first = qualitySets[0]
    return [...first]
      .filter(q => qualitySets.every(s => s.has(q)))
      .sort((a, b) => (qualityOrder[a] ?? 99) - (qualityOrder[b] ?? 99))
  }, [convertRows])

  // Intersection of compression levels shared across ALL compression files
  const commonCompressionLevels = useMemo(() => {
    const levelSets = compressRows
      .map(pf => {
        const levels = compressionLevelsForFile(pf.file)
        return levels.length > 0 ? new Set(levels) : null
      })
      .filter((s): s is Set<string> => s !== null)
    if (levelSets.length === 0) return []
    const first = levelSets[0]
    return sortCompressionLevels([...first].filter(l => levelSets.every(s => s.has(l))))
  }, [compressRows, compressionLevelsForFile])

  const handleBulkFormatChange = (format: string) => {
    setPendingFiles(prev =>
      prev.map(pf => {
        if (pf.mode !== 'convert' || !isReadyPendingFile(pf.status)) return pf
        const formats = pf.file.compatible_formats ? Object.keys(pf.file.compatible_formats) : []
        if (!formats.includes(format)) return pf
        // If format isn't changing, preserve existing quality selection
        if (pf.selectedFormat === format) return pf
        const qualities = pf.file.compatible_formats?.[format] || []
        const dq = defaultQualities[format]
        const selectedQuality = qualities.length > 0
          ? (dq && qualities.includes(dq) ? dq : (qualities.includes('medium') ? 'medium' : undefined))
          : undefined
        return { ...pf, selectedFormat: format, selectedQuality, status: 'pending', errorMessage: undefined, fallbackFormat: undefined }
      })
    )
  }

  const handleBulkQualityChange = (quality: string) => {
    setPendingFiles(prev =>
      prev.map(pf => {
        if (pf.mode !== 'convert' || !pf.selectedFormat || !isReadyPendingFile(pf.status)) return pf
        const qualities = pf.file.compatible_formats?.[pf.selectedFormat] || []
        if (qualities.length === 0 || !qualities.includes(quality)) return pf
        return { ...pf, selectedQuality: quality }
      })
    )
  }

  const handleBulkCompressionLevelChange = (level: string) => {
    setPendingFiles(prev =>
      prev.map(pf => {
        if (pf.mode !== 'compress' || !isReadyPendingFile(pf.status)) return pf
        const levels = compressionLevelsForFile(pf.file)
        if (levels.length === 0 || !levels.includes(level)) return pf
        return { ...pf, selectedCompressionLevel: level }
      })
    )
  }

  const hasConvertableFiles = convertableFiles.length > 0
  const hasCompletedConversions = completedConversions.length > 0
  const hasStarted = hasConvertableFiles || hasCompletedConversions

  const filePickerRef = useRef<HTMLInputElement>(null)
  const handleConvertAllRef = useRef(handleConvertAll)
  const isMacPlatform = getIsMacPlatform()

  const hotkeyLabels = {
    open: isMacPlatform ? '⌘O' : 'Ctrl+O',
    convert: isMacPlatform ? '⌘↵' : 'Ctrl+Enter',
    clear: 'Esc',
  }

  const hotkeys = useMemo<Record<string, () => void>>(() => ({
    'CTRL+O': () => filePickerRef.current?.click(),
    'CTRL+ENTER': () => {
      handleConvertAllRef.current()
    },
    'ESCAPE': () => {
      handleClearPending()
    },
  }), [handleClearPending])

  const keydownHandler = useCallback((event: KeyboardEvent) => {
    if (event.defaultPrevented || event.isComposing || previewFile || submittingJobs || cancellingBatch) return
    if (event.key === 'Escape' && (event.repeat || event.target instanceof HTMLInputElement)) return
    let shortcut = ''
    if (event.ctrlKey || event.metaKey) shortcut += 'CTRL+'
    if (event.shiftKey) shortcut += 'SHIFT+'
    if (event.altKey) shortcut += 'ALT+'
    shortcut += event.key.toUpperCase()

    if (hotkeys[shortcut]) {
      event.preventDefault()
      hotkeys[shortcut]()
    }
  }, [hotkeys, previewFile, submittingJobs, cancellingBatch])

  useEffect(() => {
    window.addEventListener('keydown', keydownHandler)

    return () => {
      window.removeEventListener('keydown', keydownHandler)
    }
  }, [keydownHandler])

  const handlePasteRef = useRef(handlePaste)

  useEffect(() => {
    handlePasteRef.current = handlePaste;
  })

  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => {
      void handlePasteRef.current(event)
    }
    window.addEventListener('paste', onPaste)
    return () => window.removeEventListener('paste', onPaste)
  }, [])

  useEffect(() => {
    handleConvertAllRef.current = handleConvertAll;
  })

  const uploadControls = (
    <>
      <label
        onDrop={handleDrop}
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        className={`group flex w-full cursor-pointer items-center justify-center rounded-lg border-2 border-dashed text-center transition-colors duration-150 focus-within:ring-2 focus-within:ring-primary focus-within:ring-offset-2 focus-within:ring-offset-surface-light ${hasStarted ? 'h-20' : 'h-36'} ${
          dragOver
            ? 'border-primary bg-primary/10'
            : 'border-text-muted/30 hover:border-primary/60 hover:bg-primary/5'
        } ${uploading ? 'pointer-events-none' : ''}`}
      >
        <div className={`pointer-events-none flex items-center justify-center text-text-muted ${hasStarted ? 'gap-3' : 'flex-col gap-2'}`}>
          <svg xmlns="http://www.w3.org/2000/svg" className={`shrink-0 transition duration-150 ${hasStarted ? 'h-5 w-5' : 'h-8 w-8'} ${
            dragOver ? 'text-primary-light motion-safe:-translate-y-1' : 'group-hover:text-primary-light motion-safe:group-hover:-translate-y-0.5'
          }`} fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M3 16.5v2.25A2.25 2.25 0 005.25 21h13.5A2.25 2.25 0 0021 18.75V16.5m-13.5-9L12 3m0 0l4.5 4.5M12 3v13.5" />
          </svg>
          <div className="flex flex-col items-center gap-1">
            <span role="status" className="text-sm font-medium text-text">
              {uploading
                ? t('converter.uploading', { count: uploadCount })
                : t(hasStarted ? 'converter.dropOrClick' : 'converter.dropFiles')}
            </span>
            <div className={`flex flex-col items-center justify-center gap-1 ${hasStarted ? 'min-h-4' : 'min-h-9'}`}>
              {uploading && uploadPercent !== null && <UploadProgressBar percent={uploadPercent} />}
              {!uploading && !hasStarted && <span className="text-xs">{t('converter.clickToBrowse')}</span>}
              {!uploading && <HotkeyHint label={hotkeyLabels.open} />}
            </div>
          </div>
        </div>
        <input
          type="file"
          ref={filePickerRef}
          multiple
          onChange={handleFileSelect}
          disabled={uploading}
          className="sr-only"
        />
      </label>
      <UrlUpload
        value={urlInput}
        onChange={setUrlInput}
        onSubmit={processUrlUpload}
        disabled={uploading}
      />
    </>
  )

  // Initial landing page - shown before any files are selected
  if (!hasStarted) {
    return (
      <div className="min-h-full bg-linear-to-br/srgb from-surface-dark to-surface-light flex items-center justify-center p-4">
        <div className="bg-surface-light rounded-lg shadow-xl p-5 sm:p-8 max-w-xl w-full border border-surface-dark">
          <h1 className="text-4xl font-bold text-center text-primary mb-2">
            {t('app.name')}
          </h1>
          <h3 className="text-md text-center text-text-muted mb-6">
            {t('app.tagline')}
          </h3>

          <div className="flex justify-center mb-6">
            <ModeToggle mode={mode} onChange={handleModeChange} disabled={uploading || submittingJobs || cancellingBatch || (!formatPreferences && pendingFiles.length > 0)} />
          </div>

          <div className="space-y-4">
            {uploadControls}

            {error && (
              <div role="alert" className="p-3 bg-primary/20 border border-primary rounded-lg text-primary-light text-sm">
                {error}
              </div>
            )}

            {ignoredUploadCount > 0 && (
              <div className="rounded-lg border border-text-muted/20 bg-surface-dark/40 px-3 py-2 text-xs text-text-muted">
                {t(mode === 'compress' ? 'converter.ignoredNoCompression' : 'converter.ignoredUnsupported', { count: ignoredUploadCount })}
              </div>
            )}
          </div>
        </div>
      </div>
    )
  }

  // File list view - shown once files have been selected
  return (
    <div className="min-h-full bg-linear-to-br/srgb from-surface-dark to-surface-light p-4 max-[359px]:px-2 sm:p-8">
      <div className="max-w-4xl mx-auto">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
          <h1 className="text-xl min-[360px]:text-2xl sm:text-3xl font-bold text-primary">{t('app.name')}</h1>
          <ModeToggle mode={mode} onChange={handleModeChange} disabled={uploading || submittingJobs || cancellingBatch || (!formatPreferences && pendingFiles.length > 0)} />
        </div>

        {/* File input */}
        <div className="mb-6 space-y-3">
          {uploadControls}
        </div>

        {error && (
          <div role="alert" className="p-3 bg-primary/20 border border-primary rounded-lg text-primary-light text-sm mb-4">
            {error}
          </div>
        )}

        {ignoredUploadCount > 0 && (
          <div className="mb-4 rounded-lg border border-text-muted/20 bg-surface-dark/40 px-3 py-2 text-xs text-text-muted">
            {t(mode === 'compress' ? 'converter.ignoredNoCompression' : 'converter.ignoredUnsupported', { count: ignoredUploadCount })}
          </div>
        )}

        {(activeJobCount > 0 || submittingJobs) && (
          <div className="mb-4 flex flex-col gap-3 rounded-lg border border-success/40 bg-success/10 px-4 py-3 text-sm text-text sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-3">
              <span className="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-success/20 text-success">
                <FaCheckCircle className="text-sm" />
              </span>
              <div>
                <p className="font-semibold text-text">
                  {activeJobCount > 0
                    ? t('converter.jobsInQueue', { count: activeJobCount })
                    : t(mode === 'compress' ? 'converter.compressing' : 'converter.converting', { count: readyFilesToConvert.length })}
                </p>
                <p className="mt-1 text-xs text-text-muted">{t('converter.jobsInProgressHint')}</p>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2 sm:shrink-0 sm:max-w-1/2 max-sm:*:grow max-sm:*:justify-center">
              <Link
                to="/history"
                className="inline-flex items-center gap-1.5 rounded-lg border border-success/30 px-3 py-2 font-medium text-success transition duration-200 hover:bg-success/15"
              >
                <FaListCheck className="text-xs" />
                {t('converter.viewQueue')}
              </Link>
              <button
                onClick={handleCancelBatch}
                disabled={cancellingBatch}
                className="inline-flex items-center gap-1.5 rounded-lg border border-primary/50 bg-primary/10 px-3 py-2 font-medium text-primary-light transition duration-200 hover:bg-primary/20 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <FaBan className="text-xs" />
                {cancellingBatch ? t('history.cancelling') : t('converter.cancelBatch')}
              </button>
            </div>
          </div>
        )}

        {/* Pending conversions section */}
        {hasConvertableFiles && (
          <div className="mb-8">
            <div className="flex flex-wrap justify-between items-center mb-4 gap-2">
              <h2 className="text-base sm:text-xl font-semibold text-text whitespace-nowrap">
                {t('converter.pending', { count: convertableFiles.length })}
              </h2>
              <div className="flex items-center gap-2 sm:gap-3">
                <button
                  onClick={handleConvertAll}
                  disabled={submittingJobs || cancellingBatch || readyFilesToConvert.length === 0}
                  className="flex min-h-9 items-center gap-1.5 sm:gap-2 bg-primary hover:bg-primary-dark text-on-primary font-semibold py-2 px-3 sm:px-6 rounded-lg transition duration-200 shadow-md hover:shadow-lg disabled:opacity-50 disabled:cursor-not-allowed text-sm"
                >
                  <FaSyncAlt className={`text-xs sm:text-sm ${submittingJobs ? 'animate-spin' : ''}`} />
                  <span className="sr-only sm:not-sr-only">
                    {mode === 'compress'
                      ? (submittingJobs
                          ? t('converter.compressing', { count: readyFilesToConvert.length })
                          : t('converter.compressFile', { count: readyFilesToConvert.length }))
                      : (submittingJobs
                          ? t('converter.converting', { count: readyFilesToConvert.length })
                          : t('converter.convertFile', { count: readyFilesToConvert.length }))}
                  </span>
                  <span aria-hidden="true" className="sm:hidden">{t(`converter.mode.${mode}`)}</span>
                  <HotkeyHint label={hotkeyLabels.convert} className="hidden opacity-80 sm:inline" />
                </button>
                <button
                  onClick={handleClearPending}
                  disabled={submittingJobs || cancellingBatch}
                  className="flex min-h-9 items-center gap-1.5 sm:gap-2 text-sm text-text-muted hover:text-text border border-surface-dark hover:border-text-muted py-2 px-3 sm:px-4 rounded-lg transition duration-200 disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <FaTimes className="text-xs sm:text-sm" />
                  <span className="sr-only sm:not-sr-only">{t('converter.clear')}</span>
                  <HotkeyHint label={hotkeyLabels.clear} className="hidden sm:inline" />
                </button>
              </div>
            </div>
            <FileTable
                rows={convertableFiles.map(pf => ({
                  id: pf.file.id,
                  file: pf.file,
                  jobType: pf.mode === 'compress' ? 'compression' : 'conversion',
                  selectedFormat: pf.selectedFormat,
                  selectedCompressionLevel: pf.selectedCompressionLevel,
                  compressionLevels: pf.mode === 'compress' ? compressionLevelsForFile(pf.file) : undefined,
                  status: pf.status === 'failed' ? 'failed' : 'pending',
                  statusMessage: pf.errorMessage,
                  fallbackFormat: pf.fallbackFormat,
                  jobStatus: pf.status === 'cancelled' || isSubmittedPendingFile(pf.status) ? pf.status : undefined,
                  onFormatChange: pf.mode === 'convert' && isReadyPendingFile(pf.status) ? (format: string) => handleFormatChange(pf.file.id, format) : undefined,
                  onQualityChange: pf.mode === 'convert' && isReadyPendingFile(pf.status) ? (quality: string) => handleQualityChange(pf.file.id, quality) : undefined,
                  onCompressionLevelChange: pf.mode === 'compress' && isReadyPendingFile(pf.status) ? (level: string) => handleCompressionLevelChange(pf.file.id, level) : undefined,
                  selectedQuality: pf.selectedQuality,
                  onDelete: isReadyPendingFile(pf.status) ? () => handleDelete(pf.file.id, true) : undefined,
                  onPreview: isPreviewable(pf.file.media_type) ? () => setPreviewFile({ id: pf.file.id, filename: pf.file.original_filename, mediaType: pf.file.media_type }) : undefined,
                  isDeleting: deletingId === pf.file.id,
                }))}
                isPending={true}
                showDate={false}
                showStatus={true}
                alwaysShowQuality={true}
                converting={submittingJobs}
                typeColumnLabel={mode === 'compress' ? t('table.compressionLevel') : undefined}
                bulkFormats={mode === 'convert' && convertRows.length > 1 ? commonFormats : undefined}
                bulkQualities={mode === 'convert' && convertRows.length > 1 ? commonQualities : undefined}
                bulkCompressionLevels={mode === 'compress' && compressRows.length > 1 ? commonCompressionLevels : undefined}
                onBulkFormatChange={handleBulkFormatChange}
                onBulkQualityChange={handleBulkQualityChange}
                onBulkCompressionLevelChange={handleBulkCompressionLevelChange}
              />
          </div>
        )}

        {/* Completed conversions section */}
        {hasCompletedConversions && (
          <div>
            <div className="flex flex-wrap justify-between items-center mb-4 gap-2">
              <h2 className="text-base sm:text-xl font-semibold text-text whitespace-nowrap">
                {t('converter.completed', { count: completedConversions.length })}
              </h2>
              <div className="flex items-center gap-2 sm:gap-3">
                {completedConversions.length > 1 && (
                  <button
                    onClick={handleDownloadAll}
                    disabled={downloadingAll}
                    className="flex min-h-9 items-center gap-1.5 sm:gap-2 bg-success hover:bg-success-dark text-white font-semibold py-2 px-3 sm:px-6 rounded-lg transition duration-200 shadow-md hover:shadow-lg disabled:opacity-50 disabled:cursor-not-allowed text-sm sm:text-base"
                  >
                    <FaDownload className="text-xs sm:text-sm" />
                    <span className="sr-only sm:not-sr-only">
                      {downloadingAll ? t('converter.downloading') : t('converter.downloadAll', { count: completedConversions.length })}
                    </span>
                    <span aria-hidden="true" className="sm:hidden">
                      {downloadingAll ? '...' : t('table.all')}
                    </span>
                  </button>
                )}
                <button
                  onClick={handleClearCompleted}
                  className="flex min-h-9 items-center gap-1.5 sm:gap-2 text-sm text-text-muted hover:text-text border border-surface-dark hover:border-text-muted py-2 px-3 sm:px-4 rounded-lg transition duration-200"
                >
                  <FaTimes className="text-xs sm:text-sm" />
                  <span className="sr-only sm:not-sr-only">{t('converter.clear')}</span>
                </button>
              </div>
            </div>
            <FileTable
              rows={completedConversions.map(cc => ({
                id: cc.conversion.id,
                file: cc.file,
                conversion: cc.conversion,
                jobType: cc.mode === 'compress' ? 'compression' : 'conversion',
                onDownload: () => handleDownload(cc.conversion),
                onDelete: () => handleDelete(cc.file.id, false, { outputId: cc.conversion.id, mode: cc.mode }),
                onPreview: isPreviewable(cc.conversion.media_type) ? () => { const name = cc.file.original_filename || 'download'; const base = stripExtension(name); setPreviewFile({ id: cc.conversion.id, filename: base + (cc.conversion.extension || ''), mediaType: cc.conversion.media_type }) } : undefined,
                isDeleting: deletingId === cc.file.id,
                isDownloading: downloadingId === cc.conversion.id,
              }))}
              showDate={false}
            />          </div>
        )}

        {previewFile && (
          <Suspense fallback={null}>
            <PreviewModal
              fileId={previewFile.id}
              filename={previewFile.filename}
              mediaType={previewFile.mediaType}
              onClose={() => setPreviewFile(null)}
            />
          </Suspense>
        )}
      </div>
    </div>
  )
}

export default Converter
