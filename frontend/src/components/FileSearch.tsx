import { FaSearch } from 'react-icons/fa'
import { useTranslation } from 'react-i18next'

interface Props {
  value: string
  onChange: (value: string) => void
  disabled?: boolean
}

export default function FileSearch({ value, onChange, disabled }: Props) {
  const { t } = useTranslation()
  return (
    <label className="flex min-w-32 flex-1 sm:max-w-xs items-center gap-2 px-3 rounded-lg bg-surface-dark border border-text-muted/30 focus-within:border-primary focus-within:ring-1 focus-within:ring-primary">
      <FaSearch className="shrink-0 text-text-muted" aria-hidden />
      <input
        type="search" maxLength={255} value={value} disabled={disabled}
        aria-label={t('history.search')} placeholder={t('history.search')}
        onChange={event => onChange(event.target.value)}
        className="min-w-0 w-full py-2.5 text-text placeholder:text-text-muted outline-none"
      />
    </label>
  )
}
