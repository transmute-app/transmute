import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { apiJson } from '../utils/api'
import FormatDropdown from './FormatDropdown'

interface DefaultFormatMapping {
  input_format: string
  output_format: string
}

interface Props {
  conversionMap: Record<string, string[]>
  forGuests?: boolean
}

const endpoint = '/api/default-formats'

export default function DefaultFormatSettings({ conversionMap, forGuests = false }: Props) {
  const { t } = useTranslation()
  const scope = forGuests ? '?scope=guest' : ''
  const [defaultFormats, setDefaultFormats] = useState<DefaultFormatMapping[]>([])
  const [newInputFormat, setNewInputFormat] = useState('')
  const [newOutputFormat, setNewOutputFormat] = useState('')
  const [error, setError] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let active = true
    apiJson<{ defaults: DefaultFormatMapping[] }>(endpoint + scope)
      .then(data => {
        if (active) {
          setDefaultFormats(data.defaults)
          setLoaded(true)
        }
      })
      .catch(() => { if (active) setError('settings.loadFailed') })
    return () => { active = false }
  }, [scope])

  const saveDefaultFormat = async (input_format: string, output_format: string) => {
    setSaving(true)
    try {
      const mapping = await apiJson<DefaultFormatMapping>(endpoint + scope, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ input_format, output_format }),
      })
      setDefaultFormats(prev => [...prev.filter(d => d.input_format !== input_format), mapping]
        .sort((a, b) => a.input_format.localeCompare(b.input_format)))
      if (input_format === newInputFormat) {
        setNewInputFormat('')
        setNewOutputFormat('')
      }
      setError('')
    } catch {
      setError('settings.saveFailed')
    } finally {
      setSaving(false)
    }
  }

  const handleDeleteDefaultFormat = async (input_format: string) => {
    setSaving(true)
    try {
      await apiJson(`${endpoint}/${encodeURIComponent(input_format)}${scope}`, { method: 'DELETE' })
      setDefaultFormats(prev => prev.filter(d => d.input_format !== input_format))
      setError('')
    } catch {
      setError('settings.saveFailed')
    } finally {
      setSaving(false)
    }
  }

  // Available input formats that don't already have a default set
  const availableInputFormats = Object.keys(conversionMap)
    .filter(f => !defaultFormats.some(d => d.input_format === f))
    .sort()

  const newOutputOptions = newInputFormat ? (conversionMap[newInputFormat] || []) : []

  return (
    <section className="bg-surface-light rounded-xl p-6">
      <h2 className="text-lg font-semibold text-text mb-1">{t(forGuests ? 'settings.guestDefaultFormats' : 'settings.defaultFormats')}</h2>
      <p className="text-text-muted text-sm mb-4">{t('settings.defaultFormatsDescription')}</p>

      {error && <p role="alert" className="text-primary-light text-sm mb-4">{t(error)}</p>}

      {defaultFormats.length > 0 && (
        <div className="mb-4 overflow-hidden rounded-lg border border-surface-dark">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-surface-dark">
                <th className="text-left text-text-muted font-medium px-4 py-2.5">{t('settings.inputFormat')}</th>
                <th className="text-left text-text-muted font-medium px-4 py-2.5">{t('settings.defaultOutput')}</th>
                <th className="w-10" />
              </tr>
            </thead>
            <tbody>
              {defaultFormats.map(d => (
                <tr key={d.input_format} className="border-t border-surface-dark">
                  <td className="px-4 py-2.5 text-text font-mono">{d.input_format}</td>
                  <td className="px-4 py-2.5">
                    <FormatDropdown
                      disabled={saving}
                      value={d.output_format}
                      formats={conversionMap[d.input_format] || [d.output_format]}
                      onChange={(format) => saveDefaultFormat(d.input_format, format)}
                      title={`${d.input_format} -> ${d.output_format}`}
                      triggerClassName="w-full max-w-[12rem] border border-surface-light bg-surface-dark px-3 py-1.5 text-text"
                      hasSearch={true}
                    />
                  </td>
                  <td className="px-2 py-2.5 text-center">
                    <button
                      disabled={saving}
                      onClick={() => handleDeleteDefaultFormat(d.input_format)}
                      className="text-text-muted hover:text-primary transition-colors duration-150 p-1"
                      title={t('settings.removeDefault')}
                    >
                      <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                        <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
                      </svg>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {loaded && availableInputFormats.length > 0 ? (
        <div className="flex flex-wrap items-center gap-3">
          <FormatDropdown
            disabled={saving}
            value={newInputFormat}
            formats={availableInputFormats}
            onChange={(format) => { setNewInputFormat(format); setNewOutputFormat('') }}
            placeholder={t('settings.inputFormatPlaceholder')}
            title={newInputFormat || 'Select input format'}
            triggerClassName="min-w-[10rem] border border-surface-light bg-surface-dark px-3 py-2 text-text"
            hasSearch={true}
          />
          <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 text-text-muted flex-shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M14 5l7 7m0 0l-7 7m7-7H3" />
          </svg>
          <FormatDropdown
            value={newOutputFormat}
            formats={newOutputOptions}
            onChange={setNewOutputFormat}
            placeholder={t('settings.outputFormatPlaceholder')}
            title={newOutputFormat || 'Select output format'}
            disabled={saving || !newInputFormat}
            triggerClassName="min-w-[10rem] border border-surface-light bg-surface-dark px-3 py-2 text-text"
            hasSearch={true}
          />
          <button
            onClick={() => saveDefaultFormat(newInputFormat, newOutputFormat)}
            disabled={saving || !newInputFormat || !newOutputFormat}
            className="bg-primary/20 hover:bg-primary/40 text-primary-light font-semibold py-2 px-4 rounded-lg transition duration-200 text-sm disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {t('settings.add')}
          </button>
        </div>
      ) : defaultFormats.length > 0 ? (
        <p className="text-text-muted text-sm">{t('settings.allFormatsConfigured')}</p>
      ) : !error && (
        <p className="text-text-muted text-sm">{t('settings.loadingFormats')}</p>
      )}
    </section>
  )
}
