import { createContext, useContext, useState, useEffect, useLayoutEffect, useCallback, useRef, type ReactNode } from 'react'
import { useAuth } from './AuthContext'
import { authFetch as fetch } from './utils/api'
import {
  DEFAULT_DATETIME_DISPLAY_FORMAT,
  readStoredDateTimeDisplayFormat,
  setStoredDateTimeDisplayFormat,
} from './utils/datetime'
import {
  DEFAULT_THEMES,
  THEME_STORAGE_KEY,
  cacheRegistry,
  injectCustomThemesCSS,
  loadCustomThemes,
  readCachedRegistry,
  themePreferencesFrom,
  validateThemes,
  type CustomTheme,
  type ThemePreferences,
} from './utils/themeRegistry'

interface ThemeContextValue {
  themePreferences: ThemePreferences
  setThemePreferences: (prefs: ThemePreferences) => void
  keepOriginals: boolean
  setKeepOriginals: (value: boolean) => void
  dateTimeDisplayFormat: string
  setDateTimeDisplayFormat: (value: string) => void
  customThemes: CustomTheme[]
  /** Re-fetch the registry from the backend and re-inject the CSS rules. */
  refreshThemes: () => Promise<void>
}

const ThemeContext = createContext<ThemeContextValue>({
  themePreferences: DEFAULT_THEMES,
  setThemePreferences: () => {},
  keepOriginals: true,
  setKeepOriginals: () => {},
  dateTimeDisplayFormat: DEFAULT_DATETIME_DISPLAY_FORMAT,
  setDateTimeDisplayFormat: () => {},
  customThemes: [],
  refreshThemes: async () => {},
})

const KEEP_ORIGINALS_KEY = 'transmute-keep-originals'

function readStoredThemes(): ThemePreferences {
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY)
    const settings = raw ? JSON.parse(raw) : { theme: localStorage.getItem('transmute-theme') }
    return validateThemes(themePreferencesFrom(settings), readCachedRegistry())
  } catch { return DEFAULT_THEMES }
}

function readStoredKeepOriginals(): boolean {
  try {
    const v = localStorage.getItem(KEEP_ORIGINALS_KEY)
    if (v !== null) return v === 'true'
  } catch { /* storage unavailable */ }
  return true
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const { status } = useAuth()
  // Initialise from localStorage so React state matches what the blocking
  // script already applied to the DOM — avoids a redundant re-render.
  const [themePreferences, setThemeState] = useState(readStoredThemes)
  const themeRevision = useRef(0)
  const [keepOriginals, setKeepOriginalsState] = useState(readStoredKeepOriginals)
  const [dateTimeDisplayFormat, setDateTimeDisplayFormatState] = useState(readStoredDateTimeDisplayFormat)
  // Seed from cache so the Settings page can render custom themes immediately
  // even before the network round-trip completes.
  const [customThemes, setCustomThemes] = useState<CustomTheme[]>(readCachedRegistry)

  const setThemePreferences = useCallback((prefs: ThemePreferences) => {
    themeRevision.current++
    setThemeState(prefs)
  }, [])

  useLayoutEffect(() => {
    try { localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify(themePreferences)) } catch { /* storage unavailable */ }
    const { theme, follow_system_theme, light_theme, dark_theme } = themePreferences
    if (!follow_system_theme || !window.matchMedia) {
      document.documentElement.dataset.theme = theme
      return
    }

    const scheme = window.matchMedia('(prefers-color-scheme: dark)')
    const apply = () => {
      document.documentElement.dataset.theme = scheme.matches ? dark_theme : light_theme
    }
    apply()
    scheme.addEventListener('change', apply)
    return () => scheme.removeEventListener('change', apply)
  }, [themePreferences])

  const setKeepOriginals = useCallback((value: boolean) => {
    setKeepOriginalsState(value)
    try { localStorage.setItem(KEEP_ORIGINALS_KEY, String(value)) } catch { /* storage unavailable */ }
  }, [])

  const setDateTimeDisplayFormat = useCallback((value: string) => {
    const normalized = setStoredDateTimeDisplayFormat(value)
    setDateTimeDisplayFormatState(normalized)
  }, [])

  const refreshThemes = useCallback(async () => {
    try {
      const data = await loadCustomThemes(fetch as typeof window.fetch)
      setCustomThemes(data.themes)
      setThemeState(prev => validateThemes(prev, data.themes))
    } catch {
      /* keep whatever we already have */
    }
  }, [])

  // Install the matching CSS before painting a newly selected custom theme.
  useLayoutEffect(() => {
    injectCustomThemesCSS(customThemes)
    cacheRegistry(customThemes)
  }, [customThemes])

  // Once authenticated, validate against the backend (authoritative source).
  useEffect(() => {
    if (status !== 'authenticated') return

    let cancelled = false
    const revision = themeRevision.current

    void Promise.all([
      fetch('/api/settings').then(r => (r.ok ? r.json() : null)).catch(() => null),
      loadCustomThemes(fetch as typeof window.fetch).catch(() => null),
    ]).then(([settingsData, registryData]) => {
      if (cancelled) return
      if (registryData) {
        setCustomThemes(registryData.themes)
      }
      if (settingsData) {
        // The Settings page can load and preview newer choices while the registry loads.
        if (revision === themeRevision.current) {
          setThemeState(themePreferencesFrom(settingsData))
        }
        setKeepOriginalsState(prev => {
          const next = settingsData.keep_originals ?? true
          if (prev !== next) {
            try { localStorage.setItem(KEEP_ORIGINALS_KEY, String(next)) } catch { /* storage unavailable */ }
            return next
          }
          return prev
        })
        setDateTimeDisplayFormatState(prev => {
          const next = setStoredDateTimeDisplayFormat(settingsData.datetime_display_format ?? DEFAULT_DATETIME_DISPLAY_FORMAT)
          return prev === next ? prev : next
        })
      }
    })

    return () => { cancelled = true }
  }, [status])

  return (
    <ThemeContext.Provider value={{ themePreferences, setThemePreferences, keepOriginals, setKeepOriginals, dateTimeDisplayFormat, setDateTimeDisplayFormat, customThemes, refreshThemes }}>
      {children}
    </ThemeContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useTheme() {
  return useContext(ThemeContext)
}
