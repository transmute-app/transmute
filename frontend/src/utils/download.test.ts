import { describe, expect, it } from 'vitest'
import { extractFilename } from './download'

function makeResponse(contentDisposition?: string): Response {
  const headers = new Headers()
  if (contentDisposition !== undefined) {
    headers.set('content-disposition', contentDisposition)
  }
  return new Response(null, { headers })
}

describe('extractFilename', () => {
  it('decodes RFC 5987 filename* with spaces', () => {
    const res = makeResponse("attachment; filename*=utf-8''My%20photo.png")
    expect(extractFilename(res, 'fallback.png')).toBe('My photo.png')
  })

  it('decodes RFC 5987 filename* with international UTF-8 characters', () => {
    const res = makeResponse("attachment; filename*=UTF-8''Caf%C3%A9.png")
    expect(extractFilename(res, 'fallback.png')).toBe('Café.png')
  })

  it('supports RFC 5987 filename* with an explicit language tag', () => {
    const res = makeResponse("attachment; filename*=utf-8'en'hello%20world.pdf")
    expect(extractFilename(res, 'fallback.pdf')).toBe('hello world.pdf')
  })

  it('prioritizes filename* over standard filename when both are present', () => {
    const res = makeResponse(
      `attachment; filename="Cafe.png"; filename*=utf-8''Caf%C3%A9.png`,
    )
    expect(extractFilename(res, 'fallback.png')).toBe('Café.png')
  })

  it('extracts standard quoted and unquoted filename parameters', () => {
    expect(extractFilename(makeResponse('attachment; filename="report.pdf"'), 'fallback')).toBe(
      'report.pdf',
    )
    expect(extractFilename(makeResponse('attachment; filename=report.pdf'), 'fallback')).toBe(
      'report.pdf',
    )
  })

  it('falls back safely if percent-encoding is malformed or header is missing', () => {
    expect(extractFilename(makeResponse("attachment; filename*=utf-8''100%valid.txt"), 'fallback')).toBe(
      '100%valid.txt',
    )
    expect(extractFilename(makeResponse(), 'fallback.bin')).toBe('fallback.bin')
  })
})
