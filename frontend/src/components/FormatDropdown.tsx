import { useState, useRef, useEffect, useLayoutEffect, useId, useCallback, useMemo } from 'react'
import { createPortal } from 'react-dom'
import { FaChevronDown, FaSearch } from 'react-icons/fa'
import { useTranslation } from 'react-i18next'

interface FormatDropdownProps {
  value: string
  formats: string[]
  onChange: (format: string) => void
  title?: string
  placeholder?: string
  disabled?: boolean
  triggerClassName?: string
  presorted?: boolean
  descriptions?: Record<string, string>
  hasSearch?: boolean
}

function FormatDropdown({
  value,
  formats,
  onChange,
  title,
  placeholder = 'Select...',
  disabled = false,
  triggerClassName = '',
  presorted = false,
  descriptions,
  hasSearch = false,
}: FormatDropdownProps) {
  const [open, setOpen] = useState(false)
  const [search, setSearch] = useState('')
  const { t } = useTranslation()
  const triggerRef = useRef<HTMLButtonElement>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const panelId = useId()

  const sorted = useMemo(() => presorted ? formats : [...formats].sort(), [formats, presorted])

  const filtered = useMemo(() =>
    sorted.filter(f => f.toLowerCase().includes(search.toLowerCase())),
    [sorted, search]
  )

  const applyPosition = useCallback(() => {
    if (!triggerRef.current || !panelRef.current) return
    const rect = triggerRef.current.getBoundingClientRect()
    const viewport = window.visualViewport
    const left = viewport?.offsetLeft ?? 0
    const top = viewport?.offsetTop ?? 0
    const width = viewport?.width ?? window.innerWidth
    const height = viewport?.height ?? window.innerHeight
    const spaceBelow = top + height - rect.bottom
    const spaceAbove = rect.top - top
    const dropUp = spaceBelow < 280 && spaceAbove > spaceBelow
    const panel = panelRef.current
    const panelWidth = Math.min(Math.max(rect.width, 184), width - 16)
    panel.style.width = `${panelWidth}px`
    panel.style.left = `${Math.max(left + 8, Math.min(rect.left, left + width - panelWidth - 8))}px`
    panel.style.maxHeight = `${Math.max(0, (dropUp ? spaceAbove : spaceBelow) - 12)}px`
    panel.style.transformOrigin = dropUp ? 'bottom left' : 'top left'
    panel.style.top = dropUp ? '' : `${rect.bottom + 4}px`
    panel.style.bottom = dropUp ? `${window.innerHeight - rect.top + 4}px` : ''
  }, [])

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: Event) => {
      const target = event.target as Node
      if (triggerRef.current?.contains(target) || panelRef.current?.contains(target)) return
      setOpen(false)
    }
    document.addEventListener('pointerdown', closeOutside)
    document.addEventListener('focusin', closeOutside)
    return () => {
      document.removeEventListener('pointerdown', closeOutside)
      document.removeEventListener('focusin', closeOutside)
    }
  }, [open])

  useLayoutEffect(() => {
    if (!open) return
    applyPosition()
    // Keep the virtual keyboard closed until the search field is tapped.
    const selected = listRef.current?.querySelector<HTMLButtonElement>('button[aria-pressed="true"]')
    const first = listRef.current?.querySelector('button')
    const searchInput = window.matchMedia('(pointer: coarse)').matches ? null : searchRef.current
    const target = searchInput ?? selected ?? first ?? panelRef.current
    target?.focus({ preventScroll: true })
    selected?.scrollIntoView?.({ block: 'nearest' })
  }, [open, applyPosition])

  // Reposition on scroll/resize/visual viewport change while open
  useEffect(() => {
    if (!open) return
    const update = () => applyPosition()
    window.addEventListener('scroll', update, true)
    window.addEventListener('resize', update)
    // visualViewport fires resize when mobile keyboard opens/closes
    window.visualViewport?.addEventListener('resize', update)
    window.visualViewport?.addEventListener('scroll', update)
    return () => {
      window.removeEventListener('scroll', update, true)
      window.removeEventListener('resize', update)
      window.visualViewport?.removeEventListener('resize', update)
      window.visualViewport?.removeEventListener('scroll', update)
    }
  }, [open, applyPosition])

  const close = () => {
    setOpen(false)
    triggerRef.current?.focus({ preventScroll: true })
  }

  const handleSelect = (format: string) => {
    onChange(format)
    close()
  }

  const handleKeyDown = (event: React.KeyboardEvent) => {
    // Keep workspace shortcuts from running underneath the open picker.
    event.stopPropagation()
    if (event.nativeEvent.isComposing) return
    if (event.key === 'Escape' || event.key === 'Tab') {
      // Restore the trigger before Tab advances in the page's natural order.
      if (event.key === 'Escape') event.preventDefault()
      close()
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const buttons = Array.from(listRef.current?.querySelectorAll('button') ?? [])
      const index = buttons.indexOf(event.target as HTMLButtonElement)
      if (event.key === 'ArrowDown') buttons[index + 1]?.focus()
      else if (index === 0) searchRef.current?.focus()
      else buttons[index < 0 ? buttons.length - 1 : index - 1]?.focus()
    } else if (event.key === 'Enter' && event.target === searchRef.current) {
      event.preventDefault()
      if (search && filtered.length) handleSelect(filtered[0])
    }
  }

  const displayValue = value || placeholder

  const panel = open && createPortal(
    <div
      ref={panelRef}
      id={panelId}
      tabIndex={-1}
      onKeyDown={handleKeyDown}
      className="popover fixed z-[9999] flex flex-col bg-surface-light border border-text-muted/20 rounded-lg shadow-xl overflow-hidden"
    >
      {/* Search input */}
      {hasSearch && (<div className="shrink-0 p-1.5 border-b border-surface-dark">
        <div className="flex items-center gap-1.5 bg-surface-dark rounded px-2 py-1">
          <FaSearch className="text-[0.6rem] text-text-muted flex-shrink-0" />
          <input
            ref={searchRef}
            type="text"
            value={search}
            onChange={event => {
              setSearch(event.target.value)
              if (listRef.current) listRef.current.scrollTop = 0
            }}
            aria-label={t('dropdown.search')}
            className="bg-transparent text-[16px] sm:text-xs text-text placeholder-text-muted/50 outline-hidden w-full font-mono"
            placeholder={t('dropdown.search')}
          />
        </div>
      </div>)}

      {/* Options list */}
      <div ref={listRef} className="max-h-[14.1rem] overflow-y-auto overscroll-contain scrollbar-thin">
        {filtered.length === 0 ? (
          <div className="px-3 py-2 text-xs text-text-muted italic">{t('dropdown.noMatches')}</div>
        ) : (
          filtered.map((format, i) => {
            const description = descriptions?.[format]
            return (
              <button
                key={format}
                type="button"
                aria-pressed={format === value}
                onClick={() => handleSelect(format)}
                className={`w-full text-left px-3 py-1.5 transition-colors duration-100 focus-visible:-outline-offset-2 ${
                  format === value
                    ? 'text-primary-light bg-primary/15'
                    : search && i === 0
                      ? 'text-text bg-surface-dark'
                      : 'text-text-muted hover:text-text hover:bg-surface-dark/50'
                }`}
              >
                <span className="text-xs font-mono uppercase">{format}</span>
                {description && (
                  <span className="mt-0.5 block text-[10px] normal-case leading-snug text-text-muted">
                    {description}
                  </span>
                )}
              </button>
            )
          })
        )}
      </div>
    </div>,
    document.body
  )

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        onClick={() => {
          setSearch('')
          setOpen(prev => !prev)
        }}
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        disabled={disabled}
        className={`flex items-center justify-between gap-1.5 text-xs font-mono uppercase bg-primary/20 px-2 py-0.5 rounded text-primary-light hover:bg-primary/30 transition duration-150 ${disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer'} ${triggerClassName}`}
        title={title}
      >
        <span className={value ? '' : 'text-text-muted'}>{displayValue}</span>
        <FaChevronDown className={`text-[0.5rem] transition-transform duration-200 ${open ? 'rotate-180' : ''}`} />
      </button>
      {panel}
    </>
  )
}

export default FormatDropdown
