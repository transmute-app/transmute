import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import Settings from './Settings'

const auth = vi.hoisted(() => ({ isAdmin: false }))
vi.mock('../AuthContext', () => ({ useAuth: () => auth }))

afterEach(() => vi.restoreAllMocks())

async function renderSettings(isAdmin: boolean) {
  auth.isAdmin = isAdmin
  const fetch = vi.spyOn(window, 'fetch').mockImplementation(async (url, init) => {
    if (url === '/api/converters') {
      return Response.json({ converters: [{
        supported_input_formats: ['heic'], supported_output_formats: ['apng', 'jpeg', 'png'],
      }] })
    }
    if (init?.method === 'PUT') return Response.json(JSON.parse(String(init.body)))
    if (url === '/api/default-formats') {
      return Response.json({ defaults: [{ input_format: 'heic', output_format: 'png' }] })
    }
    return Response.json({ defaults: [], compressors: [] })
  })
  await i18n.changeLanguage('en')
  render(<I18nextProvider i18n={i18n}><Settings /></I18nextProvider>)
  await screen.findByTitle('heic -> png')
  return fetch
}

it('only shows the personal format editor to members', async () => {
  const fetch = await renderSettings(false)
  expect(screen.queryByText('Guest Default Formats')).toBeNull()
  expect(fetch.mock.calls.some(([url]) => String(url).includes('scope=guest'))).toBe(false)
})

it('lets an admin add, change, and remove a guest mapping separately from their own', async () => {
  const fetch = await renderSettings(true)
  const guest = within(screen.getByText('Guest Default Formats').closest('section')!)
  fireEvent.click(await guest.findByTitle('Select input format'))
  fireEvent.click(screen.getByRole('button', { name: 'heic' }))
  fireEvent.click(guest.getByTitle('Select output format'))
  fireEvent.click(screen.getByRole('button', { name: 'jpeg' }))
  fireEvent.click(guest.getByRole('button', { name: 'Add' }))
  fireEvent.click(await guest.findByTitle('heic -> jpeg'))
  fireEvent.click(screen.getByRole('button', { name: 'apng' }))
  await guest.findByTitle('heic -> apng')
  fireEvent.click(guest.getByTitle(i18n.t('settings.removeDefault')))
  await waitFor(() => expect(guest.queryByTitle('heic -> apng')).toBeNull())
  expect(screen.getByTitle('heic -> png')).toBeTruthy()

  const writes = fetch.mock.calls.filter(([, init]) => ['PUT', 'DELETE'].includes(init?.method ?? ''))
  expect(writes.map(([url, init]) => [url, init?.method])).toEqual([
    ['/api/default-formats?scope=guest', 'PUT'],
    ['/api/default-formats?scope=guest', 'PUT'],
    ['/api/default-formats/heic?scope=guest', 'DELETE'],
  ])
})
