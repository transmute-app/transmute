import { describe, expect, it } from 'vitest'
import { extractFilename } from './download'

function makeResponse(contentDisposition: string | null): Response {
  const headers = new Headers()
  if (contentDisposition !== null) {
    headers.set('content-disposition', contentDisposition)
  }
  return new Response(null, { headers })
}

describe('extractFilename', () => {
  it('decodes RFC 5987 filename* values with spaces and unicode characters', () => {
    expect(
      extractFilename(
        makeResponse("attachment; filename*=utf-8''My%20photo.png"),
        'fallback.png',
      ),
    ).toBe('My photo.png')

    expect(
      extractFilename(
        makeResponse("attachment; filename*=UTF-8'en'Caf%C3%A9.png"),
        'fallback.png',
      ),
    ).toBe('Café.png')
  })

  it('prefers filename* over fallback filename when both are present', () => {
    expect(
      extractFilename(
        makeResponse('attachment; filename="fallback.png"; filename*=utf-8\'\'My%20photo.png'),
        'default.png',
      ),
    ).toBe('My photo.png')
  })

  it('extracts basic quoted and unquoted filename parameters', () => {
    expect(
      extractFilename(
        makeResponse('attachment; filename="My photo.png"'),
        'fallback.png',
      ),
    ).toBe('My photo.png')

    expect(
      extractFilename(
        makeResponse('attachment; filename=simple.txt'),
        'fallback.txt',
      ),
    ).toBe('simple.txt')
  })

  it('falls back cleanly when header is absent or percent-encoding is malformed', () => {
    expect(extractFilename(makeResponse(null), 'fallback.png')).toBe('fallback.png')
    expect(
      extractFilename(
        makeResponse("attachment; filename*=utf-8''%E0%A4%A.png"),
        'fallback.png',
      ),
    ).toBe('%E0%A4%A.png')
  })
})
