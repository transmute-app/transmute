import { fireEvent, render, screen } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { beforeEach, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { apiJson } from '../utils/api'
import SsoLink from './SsoLink'

vi.mock('../utils/api', () => ({ apiJson: vi.fn() }))

beforeEach(async () => {
  vi.mocked(apiJson).mockReset()
  await i18n.changeLanguage('en')
})

it('requires confirmation of the displayed provider account before showing it as linked', async () => {
  vi.mocked(apiJson).mockResolvedValueOnce({
    enabled: true,
    linked: false,
    provider: 'Example SSO',
    pending: { account: 'Alice', confirmation: 'first-link' },
  }).mockRejectedValueOnce(new Error('Current password is incorrect')).mockResolvedValueOnce({ linked: true })
  render(<I18nextProvider i18n={i18n}><SsoLink /></I18nextProvider>)

  expect(await screen.findByText(/link Alice to this Transmute account/)).toBeInTheDocument()
  const password = screen.getByLabelText('Current password')
  const confirm = screen.getByRole('button', { name: 'Link SSO' })
  fireEvent.change(password, { target: { value: 'first try' } })
  fireEvent.click(confirm)
  expect(await screen.findByRole('alert')).toHaveTextContent('Current password is incorrect')
  expect(password).toHaveValue('')

  fireEvent.change(password, { target: { value: 'correct password' } })
  fireEvent.click(confirm)
  expect(await screen.findByText('You can sign in with Example SSO.')).toBeInTheDocument()
  expect(apiJson).toHaveBeenLastCalledWith('/api/oidc/link/confirm', expect.objectContaining({
    method: 'POST',
    body: JSON.stringify({ current_password: 'correct password', confirmation: 'first-link' }),
  }))
})
