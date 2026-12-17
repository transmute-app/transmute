import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { I18nextProvider } from 'react-i18next'
import { afterEach, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import Settings from './Settings'
import { ThemeProvider } from '../ThemeContext'
import { THEME_STORAGE_KEY } from '../utils/themeRegistry'

const auth = vi.hoisted(() => ({ isAdmin: false, status: 'authenticated' }))
vi.mock('../AuthContext', () => ({ useAuth: () => auth }))

afterEach(() => {
  vi.restoreAllMocks()
  delete document.documentElement.dataset.theme
})

async function renderSettings(isAdmin: boolean) {
  auth.isAdmin = isAdmin
  const fetch = vi.spyOn(window, 'fetch').mockImplementation(async (url, init) => {
    if (url === '/api/settings') {
      return Response.json({ theme: 'viriditas', keep_originals: true, auto_download: false })
    }
    if (url === '/api/settings/themes') {
      return Response.json({ themes: [{ key: 'ocean', name: 'Ocean', colors: { primary: '#3399ff', surface_dark: '#112233' } }] })
    }
    if (url === '/api/converters') {
      return Response.json({ converters: [{
        supported_input_formats: ['heic'], supported_output_formats: ['apng', 'jpeg', 'png'],
      }, {
        supported_input_formats: ['mp4'], supported_output_formats: ['mp3', 'mp4', 'webm'],
      }] })
    }
    if (init?.method === 'PUT') return Response.json(JSON.parse(String(init.body)))
    if (url === '/api/default-formats') {
      return Response.json({ defaults: [{ input_format: 'heic', output_format: 'png' }] })
    }
    return Response.json({ defaults: [], compressors: [] })
  })
  await i18n.changeLanguage('en')
  render(<I18nextProvider i18n={i18n}><ThemeProvider><Settings /></ThemeProvider></I18nextProvider>)
  await screen.findByTitle('heic -> png')
  return fetch
}

it('only shows the personal format editor to members', async () => {
  const fetch = await renderSettings(false)
  expect(screen.queryByText('Guest Default Formats')).toBeNull()
  expect(fetch.mock.calls.some(([url]) => String(url).includes('scope=guest'))).toBe(false)
})

it('lets members save a webvideo default including MP4 passthrough', async () => {
  const fetch = await renderSettings(false)
  const editor = within(screen.getByText('Default Formats').closest('section')!)
  fireEvent.click(editor.getByTitle('Select input format'))
  fireEvent.click(screen.getByRole('button', { name: 'webvideo' }))
  fireEvent.click(editor.getByTitle('Select output format'))
  expect(screen.getByRole('button', { name: 'mp3' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'mp4' }))
  fireEvent.click(editor.getByRole('button', { name: 'Add' }))
  await editor.findByTitle('webvideo -> mp4')
  expect(fetch).toHaveBeenCalledWith('/api/default-formats', expect.objectContaining({
    method: 'PUT',
    body: JSON.stringify({ input_format: 'webvideo', output_format: 'mp4' }),
  }))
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

it('previews and saves independent themes, then restores the manual choice', async () => {
  const scheme = Object.assign(new EventTarget(), { matches: false })
  vi.spyOn(window, 'matchMedia').mockReturnValue(scheme as MediaQueryList)
  const fetch = await renderSettings(false)
  const toggle = screen.getByRole('switch', { name: 'Follow system appearance' })
  const root = document.documentElement
  expect(root.dataset.theme).toBe('viriditas')
  fireEvent.click(toggle)
  expect(root.dataset.theme).toBe('albedo')

  fireEvent.click(screen.getByRole('button', { name: /Light mode/ }))
  fireEvent.click(screen.getByRole('button', { name: 'Aurora' }))
  fireEvent.click(screen.getByRole('button', { name: /Dark mode/ }))
  fireEvent.click(screen.getByRole('button', { name: /Ocean/ }))
  expect(root.dataset.theme).toBe('aurora')

  fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }))
  await screen.findByText(i18n.t('settings.saved'))
  const patch = fetch.mock.calls.find(([url, init]) => url === '/api/settings' && init?.method === 'PATCH')
  const prefs = { follow_system_theme: true, theme: 'viriditas', light_theme: 'aurora', dark_theme: 'ocean' }
  expect(JSON.parse(String(patch?.[1]?.body))).toMatchObject(prefs)

  const changeScheme = (dark: boolean) => {
    scheme.matches = dark
    act(() => { scheme.dispatchEvent(new Event('change')) })
  }
  changeScheme(true)
  expect(root.dataset.theme).toBe('ocean')
  // Tailwind 4 uses these variables directly as colors, including in color-mix().
  const colors = getComputedStyle(root)
  expect(colors.getPropertyValue('--color-primary')).toBe('rgb(51 153 255)')
  expect(colors.getPropertyValue('--color-surface-dark')).toBe('rgb(17 34 51)')
  expect(JSON.parse(localStorage.getItem(THEME_STORAGE_KEY)!)).toEqual(prefs)
  fireEvent.click(toggle)
  changeScheme(false)
  expect(root.dataset.theme).toBe('viriditas')
  fireEvent.click(toggle)
  expect(root.dataset.theme).toBe('aurora')
})

it('uses the current device mode on startup before the settings request completes', () => {
  vi.spyOn(window, 'fetch').mockImplementation(() => new Promise(() => {}))
  const scheme = window.matchMedia('(prefers-color-scheme: dark)')
  vi.spyOn(window, 'matchMedia').mockReturnValue({ ...scheme, matches: true })
  localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify({
    follow_system_theme: true, theme: 'caelum', light_theme: 'aurora', dark_theme: 'nigredo',
  }))
  render(<ThemeProvider>{null}</ThemeProvider>)
  expect(document.documentElement.dataset.theme).toBe('nigredo')
})
