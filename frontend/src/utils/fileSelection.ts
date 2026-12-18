import { useState } from 'react'
import { authFetch } from './api'
import { downloadBlob } from './download'

export function toggleIds(selection: Set<string>, ids: string[]) {
  const next = new Set(selection)
  const deselect = ids.every(id => selection.has(id))
  for (const id of ids) {
    if (deselect) next.delete(id)
    else next.add(id)
  }
  return next
}

// Bound concurrent requests even when the selection spans hundreds of pages.
export async function deleteSelectedFiles(ids: string[], remove: (id: string) => Promise<void>) {
  const concurrency = 6
  const failed = new Set<string>()
  for (let i = 0; i < ids.length; i += concurrency) {
    const batch = ids.slice(i, i + concurrency)
    const results = await Promise.allSettled(batch.map(remove))
    results.forEach((result, index) => {
      if (result.status === 'rejected') failed.add(batch[index])
    })
  }
  return failed
}

export function useBatchDownload(reload: () => void, setError: (message: string | null) => void) {
  const [zipTarget, setZipTarget] = useState<string | null>(null)

  const download = async (ids: string[], target = 'selection') => {
    if (!ids.length) return
    setZipTarget(target)
    setError(null)
    try {
      const response = await authFetch('/api/files/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file_ids: ids }),
      })
      // Originals and outputs can expire between selection and download.
      if (response.status === 404) reload()
      if (!response.ok) throw new Error('Batch download failed')
      const filename = `transmute_batch_${new Date().toISOString().split('T')[0]}.zip`
      downloadBlob(await response.blob(), filename)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Batch download failed')
    } finally {
      setZipTarget(null)
    }
  }
  return { zipTarget, download }
}
