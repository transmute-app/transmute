import { useEffect, useState, type FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { apiJson } from '../utils/api'
import PasswordField from './PasswordField'

interface LinkStatus {
  enabled: boolean
  linked: boolean
  provider: string
  pending: { account: string; confirmation: string } | null
}

export default function SsoLink() {
  const { t } = useTranslation()
  const [status, setStatus] = useState<LinkStatus | null>(null)
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    apiJson<LinkStatus>('/api/oidc/link')
      .then(setStatus)
      .catch(err => setError(err instanceof Error ? err.message : t('auth.authFailed')))
  }, [t])

  async function start() {
    setBusy(true)
    setError('')
    try {
      const { url } = await apiJson<{ url: string }>('/api/oidc/link/start', { method: 'POST' })
      window.location.assign(url)
    } catch (err) {
      setBusy(false)
      setError(err instanceof Error ? err.message : t('auth.authFailed'))
    }
  }

  async function confirm(event: FormEvent) {
    event.preventDefault()
    if (!status?.pending) return
    setBusy(true)
    setError('')
    try {
      await apiJson('/api/oidc/link/confirm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ current_password: password, confirmation: status.pending.confirmation }),
      })
      setStatus({ ...status, linked: true, pending: null })
    } catch (err) {
      setError(err instanceof Error ? err.message : t('auth.authFailed'))
    } finally {
      setPassword('')
      setBusy(false)
    }
  }

  if (!status?.enabled && !error) return null
  const buttonStyle = 'rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-white hover:bg-primary-dark disabled:opacity-50'

  return (
    <section className="mt-8 rounded-xl bg-surface-light p-6">
      <h2 className="mb-3 text-xl font-bold text-text">{t('auth.signInWith', { provider: status?.provider || 'SSO' })}</h2>
      {error && <p role="alert" className="mb-3 text-sm text-red-400">{error}</p>}
      {status?.pending ? (
        <form onSubmit={confirm} className="space-y-3">
          <p className="text-sm text-text">{t('account.confirmSso', { account: status.pending.account })}</p>
          <label className="block">
            <span className="mb-2 block text-sm text-text">{t('fields.currentPassword')}</span>
            <PasswordField value={password} onChange={e => setPassword(e.target.value)} required autoComplete="current-password"
              inputClassName="rounded-lg bg-surface-dark px-4 py-3 text-text" />
          </label>
          <div className="flex gap-4">
            <button className={buttonStyle} disabled={busy}>{t('account.linkSso')}</button>
            <button type="button" className="text-sm text-text" disabled={busy} onClick={start}>{t('account.changeSso')}</button>
          </div>
        </form>
      ) : status?.linked ? (
        <p className="text-sm text-text">{t('account.ssoLinked', { provider: status.provider })}</p>
      ) : status?.enabled && (
        <button type="button" className={buttonStyle} disabled={busy} onClick={start}>{t('account.linkSso')}</button>
      )}
    </section>
  )
}
