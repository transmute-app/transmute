import { gzipSync } from 'node:zlib'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { readTgs } from '../utils/tgs'
import { getPreviewType, isPreviewable } from './previewUtils'
import TgsPreview from './TgsPreview'

const loadAnimation = vi.hoisted(() => vi.fn())
vi.mock('lottie-web/build/player/lottie_light_canvas', () => ({ default: { loadAnimation } }))

function sticker(extra = {}) {
  const data = { w: 512, h: 512, fr: 60, ip: 0, op: 120, layers: [{ ty: 4, shapes: [] }], ...extra }
  return new Response(Uint8Array.from(gzipSync(JSON.stringify(data))))
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  loadAnimation.mockReset()
})

describe('TGS preview', () => {
  it('recognizes sticker files separately from images and videos', () => {
    expect(isPreviewable('TGS')).toBe(true)
    expect(getPreviewType('tgs')).toBe('tgs')
    expect(getPreviewType('webm')).toBe('video')
    expect(getPreviewType('gif')).toBe('image')
  })

  it('decodes nested vector compositions', async () => {
    const data = await readTgs(sticker({
      layers: [{ ty: 0, refId: 'group' }],
      assets: [{ id: 'group', layers: [{ ty: 4 }] }],
    }))
    expect(data.layers[0].refId).toBe('group')
  })

  it.each([
    { assets: [{ p: 'photo.png' }] },
    { fonts: { list: [{ fPath: 'type.ttf' }] } },
    { segments: [{ time: 1 }] },
    { layers: [{ ty: 2 }] },
    { layers: [{ ty: 4, shapes: [{ ty: 'gr', it: [{ ty: 'rp' }] }] }] },
    { layers: [{ ty: 0, refId: 'a' }], assets: [{ id: 'a', layers: [{ ty: 0, refId: 'a' }] }] },
    { fr: 0 },
    { layers: [] },
  ])('rejects unsupported sticker data %# before rendering', async extra => {
    await expect(readTgs(sticker(extra))).rejects.toThrow()
  })

  it('limits the decompressed payload even when the gzip file is small', async () => {
    await expect(readTgs(sticker({ nm: 'a'.repeat(4 * 1024 * 1024) }))).rejects.toThrow(/limit/)
  })

  it.each([true, false])('plays, pauses and cleans up with reduced motion set to %s', async reduced => {
    vi.stubGlobal('matchMedia', () => ({ matches: reduced }))
    const disconnect = vi.fn()
    vi.stubGlobal('ResizeObserver', class {
      observe = vi.fn()
      disconnect = disconnect
    })
    const fetch = vi.fn().mockResolvedValue(sticker())
    vi.stubGlobal('fetch', fetch)
    const player = {
      addEventListener: (name: string, callback: () => void) => {
        if (name === 'DOMLoaded') queueMicrotask(callback)
      },
      play: vi.fn(), pause: vi.fn(), destroy: vi.fn(),
    }
    loadAnimation.mockReturnValue(player)
    const { unmount } = render(<TgsPreview url="/api/files/1" filename="sample.tgs" />)
    const button = await screen.findByRole('button', { name: reduced ? 'Play' : 'Pause' })
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(loadAnimation).toHaveBeenCalledWith(expect.objectContaining({ renderer: 'canvas', loop: true }))
    expect(player.play).toHaveBeenCalledTimes(reduced ? 0 : 1)
    fireEvent.click(button)
    expect(reduced ? player.play : player.pause).toHaveBeenCalledOnce()
    unmount()
    expect(player.destroy).toHaveBeenCalledOnce()
    expect(disconnect).toHaveBeenCalledOnce()
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true)
  })

  it('shows a localized error for corrupt files', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('bad gzip')))
    render(<TgsPreview url="/api/files/1" filename="bad.tgs" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not preview this TGS sticker.')
    expect(loadAnimation).not.toHaveBeenCalled()
  })

  it('ignores a late response after the preview closes', async () => {
    let resolve!: (value: Response) => void
    const pending = new Promise<Response>(done => { resolve = done })
    vi.stubGlobal('fetch', vi.fn().mockReturnValue(pending))
    const { unmount } = render(<TgsPreview url="/api/files/1" filename="slow.tgs" />)
    unmount()
    const response = sticker()
    resolve(response)
    await pending
    expect(response.bodyUsed).toBe(false)
    expect(loadAnimation).not.toHaveBeenCalled()
  })
})
