import { useTranslation } from 'react-i18next'

interface ModeToggleProps {
  mode: 'convert' | 'compress'
  onChange: (mode: 'convert' | 'compress') => void
  disabled?: boolean
  history?: boolean
}

export default function ModeToggle({ mode, onChange, disabled, history }: ModeToggleProps) {
  const { t } = useTranslation()
  const labels = history
    ? { convert: t('history.tabConvert'), compress: t('history.tabCompress') }
    : { convert: t('converter.mode.convert'), compress: t('converter.mode.compress') }

  return (
    <div
      role="tablist"
      aria-label={t('converter.modeToggleLabel')}
      className="inline-grid max-w-full grid-cols-2 rounded-lg border border-surface-dark bg-surface-dark/40 p-0.5"
    >
      <span
        aria-hidden="true"
        className={`col-start-1 row-start-1 rounded-md bg-primary shadow-sm transition-transform duration-200 ease-out ${mode === 'compress' ? 'translate-x-full' : ''} ${disabled ? 'opacity-60' : ''}`}
      />
      {(['convert', 'compress'] as const).map(option => (
        <button
          key={option}
          type="button"
          role="tab"
          aria-selected={mode === option}
          tabIndex={mode === option ? 0 : -1}
          disabled={disabled}
          onClick={() => { if (mode !== option) onChange(option) }}
          onKeyDown={event => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
            event.preventDefault()
            const other = option === 'convert' ? event.currentTarget.nextElementSibling : event.currentTarget.previousElementSibling
            if (other instanceof HTMLButtonElement) {
              other.focus()
              other.click()
            }
          }}
          className={`relative row-start-1 rounded-md px-2 sm:px-3 py-1.5 text-sm font-semibold [overflow-wrap:anywhere] transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${option === 'convert' ? 'col-start-1' : 'col-start-2'} ${mode === option ? 'text-on-primary' : 'text-text-muted hover:text-text'}`}
        >
          {labels[option]}
        </button>
      ))}
    </div>
  )
}
