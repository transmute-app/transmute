import { useTranslation } from 'react-i18next'
import { FaCheckSquare, FaMinusSquare, FaRegSquare } from 'react-icons/fa'

interface Props {
  selected: boolean | 'mixed'
  scope?: 'file' | 'page' | 'all' | 'batch'
  description?: string
  disabled?: boolean
  onClick: () => void
}

export default function SelectionButton({ selected, scope = 'file', description, disabled, onClick }: Props) {
  const { t } = useTranslation()
  const all = selected === true
  const label = {
    file: all ? t('table.deselect') : t('table.select'),
    page: all ? t('table.deselectPage') : t('table.selectPage'),
    all: all ? t('table.deselectAll') : t('table.selectAll'),
    batch: all ? t('history.deselectBatch') : t('history.selectBatch'),
  }[scope]
  const Icon = selected === 'mixed' ? FaMinusSquare : selected ? FaCheckSquare : FaRegSquare
  return (
    <button
      type="button" onClick={onClick} disabled={disabled}
      aria-label={description ? `${label} · ${description}` : label} aria-pressed={selected} title={label}
      className={`-m-2 inline-grid place-items-center rounded-md p-2 align-middle text-lg transition-colors hover:text-primary-light focus-visible:outline-2 focus-visible:outline-primary disabled:opacity-50 ${selected ? 'text-primary' : 'text-text-muted'}`}
    >
      <Icon aria-hidden />
    </button>
  )
}
