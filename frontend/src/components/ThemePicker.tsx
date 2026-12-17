import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

export interface ThemeOption {
  value: string
  label: string
  colors: string[]
  custom: boolean
}

export function ThemeSwatch({ colors }: { colors: string[] }) {
  if (colors.length >= 2) {
    return (
      <span className="relative w-4 h-4 rounded-full flex-shrink-0 overflow-hidden border border-white/20 block">
        <span className="absolute inset-y-0 left-0 w-1/2" style={{ background: colors[0] }} />
        <span className="absolute inset-y-0 right-0 w-1/2" style={{ background: colors[1] }} />
      </span>
    )
  }
  return (
    <span
      className="block w-4 h-4 rounded-full border border-white/20 flex-shrink-0"
      style={{ background: colors[0] ?? '#888' }}
    />
  )
}

export default function ThemePicker({ label, description, options, value, onChange }: {
  label: string
  description?: string
  options: ThemeOption[]
  value: string
  onChange: (value: string) => void
}) {
  const { t } = useTranslation()
  const [open, setOpen] = useState(false)
  const picker = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const selected = options.find(opt => opt.value === value)

  useEffect(() => {
    if (!open) return
    const closeOutside = (event: MouseEvent) => {
      if (!picker.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', closeOutside)
    return () => document.removeEventListener('mousedown', closeOutside)
  }, [open])

  const close = () => {
    setOpen(false)
    trigger.current?.focus()
  }

  return (
    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4">
      <div>
        <p className="text-text font-medium">{label}</p>
        {description && <p className="text-text-muted text-sm">{description}</p>}
      </div>
      <div
        ref={picker}
        className="relative sm:w-[200px] sm:shrink-0"
        onKeyDown={event => { if (open && event.key === 'Escape') close() }}
        onBlur={event => {
          if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false)
        }}
      >
        <button
          ref={trigger}
          type="button"
          aria-expanded={open}
          onClick={() => setOpen(prev => !prev)}
          className="flex w-full items-center gap-2 bg-surface-dark text-text border border-surface-light rounded-lg py-2 px-4 text-sm focus:outline-hidden focus-visible:ring-2 focus-visible:ring-primary"
        >
          <span className="sr-only">{label}</span>
          <ThemeSwatch colors={selected?.colors ?? []} />
          <span className="flex-1 truncate text-left">{selected?.label ?? value}</span>
          <svg aria-hidden="true" className={`w-4 h-4 shrink-0 transition-transform duration-200 ${open ? 'rotate-180' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
          </svg>
        </button>
        {open && (
          <div className="popover absolute right-0 mt-1 w-full bg-surface-dark border border-surface-light rounded-lg shadow-xl z-10 max-h-80 overflow-y-auto">
            {options.map(opt => (
              <button
                key={opt.value}
                type="button"
                aria-pressed={value === opt.value}
                onClick={() => { onChange(opt.value); close() }}
                className={`flex items-center gap-3 w-full px-4 py-2.5 text-sm text-left text-text focus-visible:-outline-offset-2 transition duration-150 ${
                  value === opt.value ? 'bg-primary/20 font-semibold' : 'hover:bg-surface-light'
                }`}
              >
                <ThemeSwatch colors={opt.colors} />
                <span className="min-w-0 flex-1 break-words">{opt.label}</span>
                {opt.custom && (
                  <span className="text-[10px] uppercase tracking-wider text-text-muted">
                    {t('settings.customThemeBadge')}
                  </span>
                )}
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
