import { useCallback, useRef, useState, type ReactNode } from 'react'
import { FaDownload, FaTimes, FaTrash } from 'react-icons/fa'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from './ConfirmDialog'

interface Props {
  source: 'files' | 'history'
  fileCount: number
  disabled: boolean
  downloading: boolean
  deleting: boolean
  onDownload: () => void
  onDelete: () => void
  onClear: () => void
  children?: ReactNode
}

export default function SelectionBar({
  source, fileCount, disabled, downloading, deleting, onDownload, onDelete, onClear, children,
}: Props) {
  const { t } = useTranslation()
  const [confirmDelete, setConfirmDelete] = useState(false)
  const deleteButton = useRef<HTMLButtonElement>(null)
  const dismissDelete = useCallback(() => {
    setConfirmDelete(false)
    window.requestAnimationFrame(() => deleteButton.current?.focus({ preventScroll: true }))
  }, [])
  const deleteLabel = t(`${source}.deleteSelected`, { count: fileCount })

  return (
    <>
      <div className="grow" />
      <div className="sticky z-20 bottom-2 sm:bottom-4 mt-4 mx-auto w-fit max-w-full flex items-center gap-1 sm:gap-3 rounded-xl bg-surface-dark border border-text-muted/30 shadow-xl p-1.5 sm:p-2 text-sm font-semibold tabular-nums [overflow-wrap:anywhere]">
        <div className="flex items-stretch gap-1 sm:gap-2 text-balance" aria-live="polite">
          {fileCount > 0 && (
            <button
              onClick={onDownload} disabled={disabled}
              className="inline-flex items-center justify-center gap-2 rounded-lg bg-success-dark text-white hover:bg-success px-2 sm:px-4 py-2 transition-colors disabled:opacity-50"
            >
              <FaDownload className="hidden sm:block" aria-hidden />
              {downloading ? t('history.downloadingSelected') : t('history.downloadSelected', { count: fileCount })}
            </button>
          )}
          {children}
          {fileCount > 0 && (
            <button
              ref={deleteButton} onClick={() => setConfirmDelete(true)} disabled={disabled}
              className="inline-flex items-center justify-center gap-2 rounded-lg text-primary-light hover:bg-primary/15 px-2 sm:px-4 py-2 transition-colors disabled:opacity-50"
            >
              <FaTrash className="hidden sm:block" aria-hidden />
              {deleting ? t(`${source}.deleting`) : deleteLabel}
            </button>
          )}
        </div>
        <button
          onClick={onClear} disabled={disabled}
          aria-label={t('table.deselectAll')} title={t('table.deselectAll')}
          className="p-2.5 rounded-lg text-text-muted hover:text-text hover:bg-surface-light disabled:opacity-50"
        >
          <FaTimes aria-hidden /><span className="sr-only">{t('table.deselectAll')}</span>
        </button>
      </div>
      <ConfirmDialog
        isOpen={confirmDelete && fileCount > 0}
        title={deleteLabel}
        message={t(`${source}.confirmDelete`)}
        confirmLabel={t('table.delete')}
        onConfirm={() => { setConfirmDelete(false); onDelete() }}
        onCancel={dismissDelete}
      />
    </>
  )
}
