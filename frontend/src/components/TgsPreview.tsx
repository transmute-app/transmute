import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { FaPause, FaPlay } from 'react-icons/fa'
import type { AnimationItem } from 'lottie-web'
import { authFetch } from '../utils/api'
import { readTgs } from '../utils/tgs'

export default function TgsPreview({ url, filename }: { url: string; filename: string }) {
  const { t } = useTranslation()
  const container = useRef<HTMLDivElement>(null)
  const player = useRef<AnimationItem | null>(null)
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [playing, setPlaying] = useState(() => !window.matchMedia('(prefers-reduced-motion: reduce)').matches)

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    let observer: ResizeObserver | undefined
    let timeout: number | undefined

    function dispose() {
      window.clearTimeout(timeout)
      observer?.disconnect()
      player.current?.destroy()
      player.current = null
    }

    function fail() {
      if (signal.aborted) return
      dispose()
      setStatus('failed')
    }

    async function load() {
      const response = await authFetch(url, { signal })
      if (signal.aborted) return
      const animationData = await readTgs(response)
      if (signal.aborted) return
      // The light canvas build omits the expression interpreter.
      const { default: lottie } = await import('lottie-web/build/player/lottie_light_canvas')
      if (signal.aborted || !container.current) return
      const animation = lottie.loadAnimation({
        container: container.current,
        animationData,
        renderer: 'canvas',
        rendererSettings: { dpr: Math.min(window.devicePixelRatio, 2) },
        loop: true,
        autoplay: false,
      })
      player.current = animation
      // Some malformed documents fail during initialization before listeners attach.
      timeout = window.setTimeout(fail, 5000)
      animation.addEventListener('error', fail)
      animation.addEventListener('data_failed', fail)
      animation.addEventListener('DOMLoaded', () => {
        if (signal.aborted || !player.current) return
        window.clearTimeout(timeout)
        setStatus('ready')
      })
      observer = new ResizeObserver(() => player.current?.resize())
      observer.observe(container.current)
    }

    load().catch(fail)
    return () => {
      controller.abort()
      dispose()
    }
  }, [url])

  useEffect(() => {
    if (status !== 'ready') return
    if (playing) player.current?.play()
    else player.current?.pause()
  }, [playing, status])

  if (status === 'failed') {
    return <p role="alert" className="text-text-muted text-sm">{t('preview.failedSticker')}</p>
  }

  const action = t(playing ? 'preview.pause' : 'preview.play')
  return (
    <div className="relative">
      <div
        ref={container}
        role="img"
        aria-label={filename}
        className="aspect-square rounded-lg overflow-hidden bg-surface-dark"
        style={{
          width: 'min(512px, 90vw - 3.25rem, 90vh - 8rem)',
          backgroundImage: 'conic-gradient(color-mix(in srgb, var(--color-text) 9%, transparent) 25%, transparent 0 50%, color-mix(in srgb, var(--color-text) 9%, transparent) 0 75%, transparent 0)',
          backgroundSize: '24px 24px',
        }}
      />
      {status === 'loading' ? (
        <div role="status" className="absolute inset-0 grid place-items-center text-text-muted text-sm">
          {t('preview.loading')}
        </div>
      ) : (
        <button
          type="button"
          aria-label={action}
          title={action}
          onClick={() => setPlaying(value => !value)}
          className="absolute bottom-3 right-3 grid h-10 w-10 place-items-center rounded-full bg-surface-light/95 text-text shadow-md hover:text-primary-light focus-visible:outline-primary"
        >
          {playing ? <FaPause /> : <FaPlay />}
        </button>
      )}
    </div>
  )
}
