/**
 * Download utilities for handling blob downloads
 */

import { authFetch as fetch } from './api'

function decodeRfc5987Value(encoded: string, charset: string): string | null {
  const normalizedCharset = charset.trim().toLowerCase() || 'utf-8'
  if (normalizedCharset === 'utf-8' || normalizedCharset === 'utf8') {
    try {
      return decodeURIComponent(encoded)
    } catch {
      return null
    }
  }

  try {
    const bytes: number[] = []
    for (let i = 0; i < encoded.length; i++) {
      if (encoded[i] === '%' && i + 2 < encoded.length && /^[0-9a-fA-F]{2}$/.test(encoded.slice(i + 1, i + 3))) {
        bytes.push(parseInt(encoded.slice(i + 1, i + 3), 16))
        i += 2
      } else {
        bytes.push(encoded.charCodeAt(i))
      }
    }
    return new TextDecoder(normalizedCharset, { fatal: true }).decode(new Uint8Array(bytes))
  } catch {
    return null
  }
}

/**
 * Extract filename from content-disposition header or fallback to default.
 * Supports RFC 5987/8187 extended `filename*` parameters (e.g. `utf-8''My%20photo.png`)
 * as well as standard `filename` parameters.
 */
export function extractFilename(response: Response, fallback: string): string {
  const contentDisposition = response.headers.get('content-disposition')
  if (!contentDisposition) {
    return fallback
  }

  // 1. Prioritize RFC 5987 extended parameter: filename*=charset'language'value
  const extendedMatch = contentDisposition.match(/filename\*\s*=\s*([^;\n]+)/i)
  if (extendedMatch) {
    const rawValue = extendedMatch[1].trim().replace(/^['"]|['"]$/g, '')
    const parts = rawValue.split("'")
    const charset = parts.length >= 3 ? parts[0] : 'utf-8'
    const encodedFilename = parts.length >= 3 ? parts.slice(2).join("'") : rawValue
    const decoded = decodeRfc5987Value(encodedFilename, charset)
    if (decoded !== null) {
      return decoded
    }
  }

  // 2. Fall back to standard filename parameter
  const standardMatch = contentDisposition.match(/(?:^|;)\s*filename\s*=\s*((['"]).*?\2|[^;\n]*)/i)
  if (standardMatch) {
    return standardMatch[1].trim().replace(/^['"]|['"]$/g, '')
  }

  return fallback
}

/**
 * Download a file from fetch response
 * @param response - The fetch Response object
 * @param fallbackFilename - Fallback filename if not provided in headers
 * @returns The downloaded filename
 */
export async function downloadFromResponse(response: Response, fallbackFilename: string = 'download'): Promise<string> {
  if (!response.ok) {
    throw new Error(`Download failed: ${response.statusText}`)
  }
  
  const blob = await response.blob()
  const filename = extractFilename(response, fallbackFilename)
  
  downloadBlob(blob, filename)
  
  return filename
}

/**
 * Trigger a browser download from a blob
 */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = window.URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  window.URL.revokeObjectURL(url)
}

/**
 * Download a file using HTTP Range requests, splitting the transfer into chunks
 * @param url - The API URL to download from (e.g. `/api/files/{id}`)
 * @param filename - The filename to save as
 * @param chunkSize - Maximum bytes per range request
 */
export async function downloadChunked(
  url: string,
  filename: string,
  chunkSize: number,
): Promise<void> {
  const headResp = await fetch(url, { method: 'HEAD' })
  if (!headResp.ok) throw new Error(`Download failed: ${headResp.statusText}`)

  const contentLength = headResp.headers.get('content-length')
  const totalBytes = contentLength ? parseInt(contentLength, 10) : 0
  const dispositionFilename = extractFilename(headResp, filename)

  if (totalBytes === 0 || totalBytes <= chunkSize) {
    const resp = await fetch(url)
    await downloadFromResponse(resp, dispositionFilename)
    return
  }

  const chunks: Blob[] = []
  let downloaded = 0

  while (downloaded < totalBytes) {
    const end = Math.min(downloaded + chunkSize - 1, totalBytes - 1)
    const resp = await fetch(url, {
      headers: { Range: `bytes=${downloaded}-${end}` },
    })
    if (!resp.ok && resp.status !== 206) {
      throw new Error(`Chunk download failed: ${resp.statusText}`)
    }
    const blob = await resp.blob()
    chunks.push(blob)
    downloaded += blob.size
    if (blob.size === 0) break
  }

  const finalBlob = new Blob(chunks)
  downloadBlob(finalBlob, dispositionFilename)
}

/**
 * Download a file, automatically choosing between
 * a simple fetch and a chunked download based on chunkSize
 * @param url - The API URL to download from
 * @param filename - The filename to save as
 * @param chunkSize - Maximum bytes per request (0 = no chunking)
 */
export async function downloadFile(
  url: string,
  filename: string,
  chunkSize: number,
): Promise<void> {
  if (chunkSize > 0) {
    return downloadChunked(url, filename, chunkSize)
  }
  const resp = await fetch(url)
  await downloadFromResponse(resp, filename)
}
